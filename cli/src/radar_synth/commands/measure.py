"""The ``measure`` commands: judge the synth's output with a radio, or from a recording."""
# ruff: noqa: T201 - printing is how a command answers.

import argparse
import contextlib
import json
import sys
from collections.abc import Callable, Generator
from dataclasses import asdict
from pathlib import Path

from radar_synth.analysis import chirp_check, dsp, measure, recording
from radar_synth.analysis.measure import CheckReport, Verdict
from radar_synth.commands.devices import open_receiver, open_synth, require_attenuation
from radar_synth.commands.options import (
    EXIT_CODES,
    VERDICT_EXIT_CODES,
    Commands,
    add_command,
    board_options,
    count,
    describe_chirp,
    frequency,
    positive,
    receive_options,
    synth_frequency,
)
from radar_synth.radio.base import Capture, Receiver, check_tunable
from radar_synth.radio.sim import SimReceiver
from radar_synth.synth.chirp import Chirp, ChirpRequest, plan_chirp
from radar_synth.synth.serial_link import BoardError

NOISE_OFFSETS_HZ = (1e3, 1e4, 1e5)
CHIRP_SIM_MODES = ("locked", "wrong", "absent")
CHIRP_EXAMPLE = ChirpRequest(5_800_000_000, 10_000_000, 1e-3, centred=True)

type Tune = Callable[[float], None]


def add_parser(commands: Commands) -> None:
    """Add the ``measure`` commands.

    Args:
        commands: The program's subcommands.
    """
    group = commands.add_parser(
        "measure", help="judge the output with a Pluto or B200",
        description="Judge the output with a Pluto or B200. All but chirp need a "
                    "steady tone.")
    actions = group.add_subparsers(dest="action", required=True)
    receive = receive_options()
    tolerance = argparse.ArgumentParser(add_help=False)
    tolerance.add_argument("--tolerance-ppm", type=positive, metavar="PPM",
                           help="allowed error (default: synth plus radio reference limits)")
    _add_check(actions, [receive, tolerance])
    _add_steps(actions, [receive, tolerance, board_options()])
    _add_chirp(actions, [receive_options(CHIRP_SIM_MODES), board_options()])
    _add_scan(actions, receive)
    _add_capture(actions, receive)
    _add_analyze(actions)


def _add_check(actions: Commands, parents: list[argparse.ArgumentParser]) -> None:
    p = add_command(
        actions, "check", "does the synth look locked at FREQ?",
        "radar-synth measure check 5.8G --atten 40\n"
        "radar-synth measure check 5.8G --atten 40 --plot lock.png\n"
        f"radar-synth measure check 5.8G --sim unlocked\n\n{VERDICT_EXIT_CODES}", parents)
    p.add_argument("freq", type=frequency, help="the frequency the synth should produce")
    p.add_argument("--seconds", type=positive, default=2, help="how long to record (default: 2)")
    p.add_argument("--plot", type=Path, metavar="PNG", help="also draw the result to this file")
    p.add_argument("--save", type=Path, metavar="BASE", help="also keep the IQ as SigMF")
    p.add_argument("--json", action="store_true", help="print the result as JSON, for scripts")
    p.set_defaults(run=check, uses_radio=True)


def _add_steps(actions: Commands, parents: list[argparse.ArgumentParser]) -> None:
    p = add_command(
        actions, "steps", "tune the synth to each FREQ: does the output follow?\n\n"
        "This is the strongest evidence of lock. The board returns to its earlier frequency.",
        "radar-synth measure steps 5.79G 5.8G 5.81G --atten 40\n"
        f"radar-synth measure steps 5.7G 5.8G 5.87G --atten 40 --by-hand\n\n{VERDICT_EXIT_CODES}",
        parents)
    p.add_argument("freqs", type=synth_frequency, nargs="+", metavar="FREQ",
                   help="two or more, not all multiples of 100 MHz apart")
    p.add_argument("--by-hand", action="store_true",
                   help="ask you to tune, instead of tuning the board over USB")
    p.set_defaults(run=steps, uses_radio=True)


def _add_chirp(actions: Commands, parents: list[argparse.ArgumentParser]) -> None:
    p = add_command(
        actions, "chirp", "does the synth sweep as it was told to?\n\n"
        "Start the chirp first. This asks the board over USB what it is sweeping, and changes "
        "nothing there. Sweeps over about 10 MHz can fail but never pass, because their "
        "straightness is not measured.",
        "radar-synth measure chirp --atten 40\n"
        "radar-synth measure chirp --atten 40 --plot chirp.png\n"
        f"radar-synth measure chirp --sim locked\n\n{VERDICT_EXIT_CODES}", parents)
    p.add_argument("--average", type=count, default=chirp_check.DEFAULT_AVERAGE, metavar="N",
                   help="sweeps to average, as far as the radio's memory holds them "
                        f"(default: {chirp_check.DEFAULT_AVERAGE})")
    p.add_argument("--plot", type=Path, metavar="PNG", help="also draw the result to this file")
    p.add_argument("--json", action="store_true", help="print the result as JSON, for scripts")
    p.set_defaults(run=chirp, uses_radio=True)


def _add_scan(actions: Commands, receive: argparse.ArgumentParser) -> None:
    p = add_command(actions, "scan", "find signals between two frequencies",
                    "radar-synth measure scan 5.5G 6G --atten 40", [receive])
    p.add_argument("start", type=frequency, help="the lowest frequency to search")
    p.add_argument("stop", type=frequency, help="the highest")
    p.set_defaults(run=scan, uses_radio=True)


def _add_capture(actions: Commands, receive: argparse.ArgumentParser) -> None:
    p = add_command(
        actions, "capture", "record IQ as SigMF",
        "radar-synth measure capture 5.8G --atten 40 -o captures/run1\n"
        "radar-synth measure capture 5.8G --atten 40 --seconds 5 -o captures/run2", [receive])
    p.add_argument("freq", type=frequency, help="the frequency to record")
    p.add_argument("--rate", type=frequency, default=measure.RATE_HZ,
                   help="samples per second (default: 2M)")
    p.add_argument("--seconds", type=positive, default=1, help="how long to record (default: 1)")
    p.add_argument("-o", "--output", type=Path, required=True, metavar="BASE",
                   help="where to save, without an extension")
    p.set_defaults(run=capture, uses_radio=True)


def _add_analyze(actions: Commands) -> None:
    p = add_command(
        actions, "analyze", "measure a recording\n\n"
        "A recording never passes outright, because the retune check needs the radio.",
        "radar-synth measure analyze captures/run1\n"
        f"radar-synth measure analyze captures/run1 --plot run1.png\n\n{VERDICT_EXIT_CODES}")
    p.add_argument("recording", type=Path, help="what 'measure capture' or --save wrote")
    p.add_argument("--plot", type=Path, metavar="PNG", help="also draw the result to this file")
    p.set_defaults(run=analyze)


def check(args: argparse.Namespace) -> int:
    """Judge one frequency."""
    if args.save:
        recording.check_free(args.save)
    rx = open_receiver(args)
    if isinstance(rx, SimReceiver):
        rx.command(args.freq)
    report = measure.check(rx, args.freq, args.gain, args.seconds, args.tolerance_ppm)
    if args.save:
        recording.save(args.save, report.capture, args.freq, args.atten, bool(args.sim))
    if args.json:
        print(json.dumps(_as_json(report), indent=2))
    else:
        _print_report(report)
        _print_analysis(report)
    if args.plot:
        _write_plot(report.capture, args.freq, args.plot)
    return EXIT_CODES[report.verdict]


def steps(args: argparse.Namespace) -> int:
    """Judge whether the output follows the synth's commands."""
    rx = open_receiver(args)
    with _tuner(args, rx) as tune:
        report = measure.steps(rx, args.freqs, tune, args.gain, args.tolerance_ppm)
    for commanded, value in report.measured:
        result = "no carrier" if value is None else f"{(value - commanded) / 1e3:+.3f} kHz"
        print(f"  {commanded / 1e6:>12.6f} MHz  {result}")
    print(f"{report.verdict}: {report.detail}")
    return EXIT_CODES[report.verdict]


@contextlib.contextmanager
def _tuner(args: argparse.Namespace, rx: Receiver) -> Generator[Tune]:
    """How to tune the synth. A board tuned over USB returns to its old frequency at the end."""
    if isinstance(rx, SimReceiver) and args.sim:
        yield rx.command
        return
    if args.by_hand:
        yield _ask_to_tune
        return
    with open_synth(args.board) as synth:
        before = synth.status()
        if not before.output_a:
            raise BoardError("output A is off; turn it on with 'radar-synth synth on'")

        def tune(freq_hz: float) -> None:
            if not synth.tune(int(freq_hz)).locked:
                print(f"The synth did not lock at {freq_hz / 1e6:g} MHz, so RF is off")

        try:
            yield tune
        finally:
            if synth.tune(before.freq_hz).locked:
                synth.set_output(True)  # A step that failed to lock left it off.


def _ask_to_tune(freq_hz: float) -> None:
    input(f"Tune the synth to {freq_hz / 1e6:g} MHz, then press Return ")


def chirp(args: argparse.Namespace) -> int:
    """Judge the chirp that the board is making."""
    require_attenuation(args)
    expected = plan_chirp(CHIRP_EXAMPLE).chirp if args.sim else _running_chirp(args.board)
    rx = open_receiver(args)
    if isinstance(rx, SimReceiver) and args.sim:
        rx.command(expected)
    report = chirp_check.run(rx, expected, args.gain, args.average)
    if args.json:
        print(json.dumps({
            "verdict": report.verdict,
            "chirp": asdict(report.chirp),
            "gain_db": report.gain_db,
            "checks": [vars(check) for check in report.checks],
            "readings": report.readings,
        }, indent=2))
    else:
        _print_chirp(report)
    if args.plot and report.level:
        from radar_synth.analysis.plot import (  # noqa: PLC0415 - Matplotlib is slow to load
            save_chirp_plot,
        )

        save_chirp_plot(report, args.plot)
    elif args.plot:
        print("No plot was drawn, because no sweep was measured", file=sys.stderr)
    return EXIT_CODES[report.verdict]


def _running_chirp(board: str | None) -> Chirp:
    with open_synth(board) as synth:
        state = synth.status()
    if state.chirp is None:
        raise BoardError("no chirp is running; start one with 'radar-synth synth chirp'")
    if not state.output_a:
        raise BoardError("output A is off; turn it on with 'radar-synth synth on'")
    return state.chirp


def _print_chirp(report: chirp_check.ChirpReport) -> None:
    print(describe_chirp(report.chirp))
    for item in report.checks:
        print(f"  {item.verdict:<13}{item.name:<16}{item.detail}")
    readings = report.readings
    if dip := readings.get("dip_hz"):
        print(f"Dips {dip / 1e6:.3g} MHz below the start after each jump back")
    if pauses_us := round((readings.get("pauses_s") or 0) * 1e6):
        print(f"Pauses take {pauses_us} us of each repetition")
    if readings:
        print(f"Level varies by {readings['level_varies_db']:.1f} dB across the sweep, receiver "
              "included")
        print(f"Averaged {readings['averaged']} sweeps at {report.gain_db:g} dB gain")
    print(f"{report.verdict}: {chirp_check.MEANINGS[report.verdict]}")


def scan(args: argparse.Namespace) -> int:
    """List the signals in a range."""
    rx = open_receiver(args)
    # There is no known signal to set the gain from.
    level = measure.SCAN_GAIN_DB if args.gain is None else args.gain
    signals = measure.scan(rx, args.start, args.stop, level)
    for s in signals:
        clipped = "  (near clipping)" if s.clipped else ""
        own = "  (receiver's own clock)" if s.own_clock else ""
        copy = "  (receiver's copy of a stronger signal)" if s.own_copy else ""
        print(f"  {s.freq_hz / 1e6:>12.4f} MHz  {s.level_dbfs:6.1f} dBFS{clipped}{own}{copy}")
    if not signals:
        print("No signals found")
    return 0


def capture(args: argparse.Namespace) -> int:
    """Record IQ."""
    recording.check_free(args.output)
    rx = open_receiver(args)
    check_tunable(rx.spec, args.freq, args.rate)
    if isinstance(rx, SimReceiver):
        rx.command(args.freq)
    level = args.gain if args.gain is not None else measure.auto_gain(rx, args.freq, args.rate)
    cap = rx.capture(args.freq, args.rate, args.seconds, level)
    path = recording.save(args.output, cap, args.freq, args.atten, bool(args.sim))
    print(f"Saved {len(cap.iq)} samples to {path} (gain {cap.gain_db:g} dB, "
          f"peak {measure.peak_dbfs(cap):.1f} dBFS)")
    return 0


def analyze(args: argparse.Namespace) -> int:
    """Judge a recording, as far as one can be judged."""
    cap, commanded = recording.load_capture(args.recording)
    report = measure.assess(cap, commanded)
    if report.measured_hz is not None:
        report.add("retune", Verdict.INCONCLUSIVE, "a recording cannot rule out a receiver spur")
    _print_report(report)
    _print_analysis(report)
    if args.plot:
        _write_plot(cap, commanded, args.plot)
    return EXIT_CODES[report.verdict]


def _as_json(report: CheckReport) -> dict[str, object]:
    return {
        "verdict": report.verdict,
        "commanded_hz": report.commanded_hz,
        "measured_hz": report.measured_hz,
        "found_hz": report.found_hz,
        "gain_db": report.capture.gain_db,
        "checks": [vars(c) for c in report.checks],
    }


def _print_report(report: CheckReport) -> None:
    for item in report.checks:
        print(f"  {item.verdict:<13}{item.name:<16}{item.detail}")
    if report.measured_hz is not None:
        print(f"Measured {report.measured_hz / 1e6:.6f} MHz")
    if report.found_hz is not None:
        print(f"Strongest signal nearby: {report.found_hz / 1e6:.3f} MHz (may not be the synth)")
    print(f"{report.verdict}: {measure.MEANINGS[report.verdict]}")


def _print_analysis(report: CheckReport) -> None:
    if not report.phase_noise_valid:
        return
    cap = report.capture
    offsets, noise = dsp.phase_noise(cap.iq, cap.rate)
    print("Phase noise, synth plus receiver (upper bound on the synth):")
    for offset in NOISE_OFFSETS_HZ:
        level = dsp.level_between(offsets, noise, 0.9 * offset, 1.1 * offset)
        print(f"  {offset / 1e3:>5.0f} kHz  {level:7.1f} dBc/Hz")
    spurs = dsp.find_spurs(cap.iq, cap.rate)
    print("Spurs above -70 dBc, from synth or receiver:" if spurs else "No spurs found")
    for spur in spurs:
        print(f"  {spur.offset_hz / 1e3:+10.1f} kHz  {spur.dbc:6.1f} dBc")


def _write_plot(cap: Capture, commanded: float, path: Path) -> None:
    from radar_synth.analysis.plot import save_plot  # noqa: PLC0415 - Matplotlib is slow to load

    save_plot(cap, commanded, path)
