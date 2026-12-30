"""Command line for controlling the radar-synth board and checking it with an SDR."""

import argparse
import json
import math
import shlex
import subprocess
import sys
from pathlib import Path

from synthscope import dsp, measure, recording, synth_command
from synthscope.measure import CheckReport, Verdict
from synthscope.radio import SPECS, RadioError, Receiver, check_tunable
from synthscope.sim import SimReceiver

RECOMMENDED_ATTEN_DB = 40
EXIT_CODES = {Verdict.PASS: 0, Verdict.FAIL: 1, Verdict.WARN: 3, Verdict.INCONCLUSIVE: 3}
USAGE_ERROR = 2
DEFAULT_FREQ_HZ = 5.8e9  # what the firmware tunes at power-on
DEFAULT_PORT = 8765


def frequency(text: str) -> float:
    scale = {"k": 1e3, "M": 1e6, "G": 1e9}.get(text[-1:], 1)
    try:
        value = float(text[:-1] if scale != 1 else text) * scale
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a frequency such as 5.8G") from None
    return round(value, 3)


def gain(text: str) -> float | None:
    if text == "auto":
        return None
    try:
        value = float(text)
    except ValueError:
        value = -1
    highest = max(spec.max_gain_db for spec in SPECS.values())
    if not 0 <= value <= highest:
        raise argparse.ArgumentTypeError(f"gain is 'auto' or 0 to {highest:g} dB")
    return value


def positive(text: str) -> float:
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError("must be a finite number above zero")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="synthscope", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    device = argparse.ArgumentParser(add_help=False)
    device.add_argument("--radio", choices=SPECS, default="pluto")
    device.add_argument("--sim", choices=SimReceiver.MODES, help="simulate, with no radio")
    device.add_argument("--uri", help="Pluto address (default: the one on USB)")
    device.add_argument("--serial", help="B200 serial number, if several are attached")
    device.add_argument("--ref", choices=("internal", "external"),
                        help="B200 10 MHz reference source (default: internal)")

    rf = argparse.ArgumentParser(add_help=False, parents=[device])
    rf.add_argument("--atten", type=positive, metavar="DB",
                    help="attenuation fitted between synth and radio, in dB; "
                         f"{RECOMMENDED_ATTEN_DB} recommended")
    rf.add_argument("--gain", type=gain, default="auto", help="receive gain in dB (default: auto)")

    commands.add_parser("info", parents=[device], help="show the radio and its sensors")

    p = commands.add_parser("check", parents=[rf], help="does the synth look locked at FREQ?")
    p.add_argument("freq", type=frequency)
    p.add_argument("--seconds", type=positive, default=2)
    p.add_argument("--tolerance-ppm", type=positive,
                   help="allowed frequency error (default: synth plus radio reference limits)")
    p.add_argument("--plot", type=Path, metavar="PNG")
    p.add_argument("--save", type=Path, metavar="BASE", help="also keep the IQ as SigMF")
    p.add_argument("--json", action="store_true")

    p = commands.add_parser("steps", parents=[rf], help="does the synth follow commanded steps?")
    p.add_argument("freqs", type=frequency, nargs="+")
    p.add_argument("--tolerance-ppm", type=positive,
                   help="allowed frequency error (default: synth plus radio reference limits)")
    p.add_argument("--tune-cmd", metavar="CMD",
                   help="command that tunes the synth, with {hz} for the frequency; "
                        "without it you are asked to tune by hand")

    p = commands.add_parser("scan", parents=[rf], help="find signals between two frequencies")
    p.add_argument("start", type=frequency)
    p.add_argument("stop", type=frequency)

    p = commands.add_parser("capture", parents=[rf], help="record IQ as SigMF")
    p.add_argument("freq", type=frequency)
    p.add_argument("--rate", type=frequency, default=measure.RATE_HZ)
    p.add_argument("--seconds", type=positive, default=1)
    p.add_argument("-o", "--output", type=Path, required=True, metavar="BASE")

    p = commands.add_parser(
        "selftest",
        help="test the Pluto and cabling with its own transmitter",
        description="Transmits at low power from the Pluto's TX port. Disconnect the synth and "
                    "cable TX to RX through 20 to 30 dB of attenuation first.",
    )
    p.add_argument("freq", type=frequency, nargs="?", default=5.8e9)
    p.add_argument("--uri", default="usb:", help="Pluto address (default: the one on USB)")

    p = commands.add_parser("analyze", help="measure a recording")
    p.add_argument("recording", type=Path)
    p.add_argument("--plot", type=Path, metavar="PNG")
    add_serve_parser(commands, rf)
    synth_command.add_parser(commands)
    return parser


def add_serve_parser(commands, rf: argparse.ArgumentParser) -> None:
    serve = commands.add_parser("serve", help="live spectrum analyzer in a web browser")
    actions = serve.add_subparsers(dest="serve_action", required=True,
                                   metavar="{start,stop,status}")
    p = actions.add_parser("start", parents=[rf], help="start the server in the background")
    p.add_argument("freq", type=frequency, nargs="?", default=DEFAULT_FREQ_HZ,
                   help="frequency the synth should produce (default: 5.8G)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT)
    p.add_argument("--external", action="store_true",
                   help="let other computers on the local network watch; there is no login")
    actions.add_parser("stop", help="stop the server and release the radio")
    actions.add_parser("status", help="show whether the server is running")
    p = actions.add_parser("run")  # used by start; left out of the help
    p.add_argument("options")


def require_attenuation(args) -> None:
    spec = SPECS[args.radio]
    if args.sim or "atten" not in args:
        return
    if args.atten is None or args.atten < spec.min_atten_db:
        raise ValueError(
            f"state the fitted attenuation with --atten; at least {spec.min_atten_db} dB is needed "
            f"to protect the {spec.title} (damage limit {spec.max_input_dbm:+g} dBm), and "
            f"{RECOMMENDED_ATTEN_DB} dB is recommended"
        )


def open_receiver(args) -> Receiver:
    spec = SPECS[args.radio]
    if args.sim:
        return SimReceiver(args.sim, spec=spec)
    require_attenuation(args)
    if args.radio == "pluto":
        if args.serial or args.ref:
            raise ValueError("--serial and --ref apply only to --radio b200")
        from synthscope.pluto import LibiioDevice, PlutoReceiver

        return PlutoReceiver(LibiioDevice(args.uri or "usb:"))
    if args.uri:
        raise ValueError("--uri applies only to --radio pluto")
    from synthscope.b200 import B200Receiver

    return B200Receiver(args.ref or "internal", args.serial)


def print_report(report: CheckReport) -> None:
    for item in report.checks:
        print(f"  {item.verdict:<13}{item.name:<16}{item.detail}")
    if report.measured_hz is not None:
        print(f"Measured {report.measured_hz / 1e6:.6f} MHz")
    if report.found_hz is not None:
        print(f"Strongest signal nearby: {report.found_hz / 1e6:.3f} MHz (may not be the synth)")
    print(f"{report.verdict}: {measure.MEANINGS[report.verdict]}")


def print_analysis(report: CheckReport) -> None:
    if not report.phase_noise_valid:
        return
    cap = report.capture
    offsets, noise = dsp.phase_noise(cap.iq, cap.rate)
    print("Phase noise, synth plus receiver (upper bound on the synth):")
    for low in (1e3, 1e4, 1e5):
        level = dsp.level_between(offsets, noise, 0.9 * low, 1.1 * low)
        print(f"  {low / 1e3:>5.0f} kHz  {level:7.1f} dBc/Hz")
    spurs = dsp.find_spurs(cap.iq, cap.rate)
    print("Spurs above -70 dBc, from synth or receiver:" if spurs else "No spurs found")
    for spur in spurs:
        print(f"  {spur.offset_hz / 1e3:+10.1f} kHz  {spur.dbc:6.1f} dBc")


def write_plot(cap, commanded: float, path: Path) -> None:
    from synthscope.plot import save_plot  # Matplotlib is slow to import.

    save_plot(cap, commanded, path)


def cmd_info(args) -> int:
    rx = open_receiver(args)
    details = {"receiver": f"simulated ({args.sim})"} if args.sim else rx.info()
    for name, value in details.items():
        print(f"{name}: {value}")
    return 0


def cmd_check(args) -> int:
    if args.save:
        recording.check_free(args.save)
    rx = open_receiver(args)
    if args.sim:
        rx.command(args.freq)
    report = measure.check(rx, args.freq, args.gain, args.seconds, args.tolerance_ppm)
    if args.save:
        recording.save(args.save, report.capture, args.freq, args.atten, bool(args.sim))
    if args.json:
        print(json.dumps({
            "verdict": report.verdict,
            "commanded_hz": report.commanded_hz,
            "measured_hz": report.measured_hz,
            "found_hz": report.found_hz,
            "gain_db": report.capture.gain_db,
            "checks": [vars(c) for c in report.checks],
        }, indent=2))
    else:
        print_report(report)
        print_analysis(report)
    if args.plot:
        write_plot(report.capture, args.freq, args.plot)
    return EXIT_CODES[report.verdict]


def cmd_steps(args) -> int:
    rx = open_receiver(args)

    def tune(hz: float) -> None:
        if args.sim:
            rx.command(hz)
        elif args.tune_cmd:
            command = [part.replace("{hz}", f"{hz:.0f}") for part in shlex.split(args.tune_cmd)]
            subprocess.run(command, check=True)
        else:
            input(f"Tune the synth to {hz / 1e6:g} MHz, then press Return ")

    report = measure.steps(rx, args.freqs, tune, args.gain, args.tolerance_ppm)
    for commanded, value in report.measured:
        result = "no carrier" if value is None else f"{(value - commanded) / 1e3:+.3f} kHz"
        print(f"  {commanded / 1e6:>12.6f} MHz  {result}")
    print(f"{report.verdict}: {report.detail}")
    return EXIT_CODES[report.verdict]


def cmd_scan(args) -> int:
    rx = open_receiver(args)
    level = args.gain
    if level is None:
        level = measure.SCAN_GAIN_DB  # There is no known signal to set the gain from.
    signals = measure.scan(rx, args.start, args.stop, level)
    for s in signals:
        clipped = "  (near clipping)" if s.clipped else ""
        own = "  (receiver's own clock)" if s.own_clock else ""
        copy = "  (receiver's copy of a stronger signal)" if s.own_copy else ""
        print(f"  {s.freq_hz / 1e6:>12.4f} MHz  {s.level_dbfs:6.1f} dBFS{clipped}{own}{copy}")
    if not signals:
        print("No signals found")
    return 0


def cmd_capture(args) -> int:
    recording.check_free(args.output)
    rx = open_receiver(args)
    check_tunable(rx.spec, args.freq, args.rate)
    if args.sim:
        rx.command(args.freq)
    level = args.gain if args.gain is not None else measure.auto_gain(rx, args.freq, args.rate)
    cap = rx.capture(args.freq, args.rate, args.seconds, level)
    path = recording.save(args.output, cap, args.freq, args.atten, bool(args.sim))
    print(f"Saved {len(cap.iq)} samples to {path} (gain {cap.gain_db:g} dB, "
          f"peak {measure.peak_dbfs(cap):.1f} dBFS)")
    return 0


def cmd_selftest(args) -> int:
    from synthscope import selftest
    from synthscope.pluto import LibiioDevice, PlutoReceiver

    device = LibiioDevice(args.uri)
    rx = PlutoReceiver(device)
    rx.capture(args.freq, measure.RATE_HZ, 0.02, 0)  # Sets the rate the test tones depend on.
    with device.transmitter() as tx:
        results = selftest.run(rx, tx, args.freq)
    for r in results:
        print(f"  {'ok' if r.ok else 'WRONG':<7}{r.name:<17}{r.detail}")
    ok = all(r.ok for r in results)
    print("Self-test passed" if ok else "Self-test FAILED: do not trust synth results yet")
    return 0 if ok else 1


def cmd_analyze(args) -> int:
    cap, commanded = recording.load_capture(args.recording)
    report = measure.assess(cap, commanded)
    if report.measured_hz is not None:
        report.add("retune", Verdict.INCONCLUSIVE, "a recording cannot rule out a receiver spur")
    print_report(report)
    print_analysis(report)
    if args.plot:
        write_plot(cap, commanded, args.plot)
    return EXIT_CODES[report.verdict]


def cmd_serve(args) -> int:
    from synthscope.web import command  # The web libraries are slow to import.

    if args.serve_action == "start":
        require_attenuation(args)
        return command.start(args)
    if args.serve_action == "run":
        return command.run(args.options, open_receiver)
    return command.stop() if args.serve_action == "stop" else command.status()


def cmd_synth(args) -> int:
    return synth_command.run(args)


def server_hint(args) -> str:
    """Why the radio may be unavailable, if the web server is running."""
    from synthscope.web import daemon  # The web libraries are slow to import.

    if args.command in ("serve", "synth") or not daemon.running():
        return ""
    return ". The web server may be using it; release it with 'synthscope serve stop'"


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return globals()[f"cmd_{args.command}"](args)
    except (RuntimeError, ValueError, OSError, EOFError, subprocess.CalledProcessError) as exc:
        if isinstance(exc, RadioError):
            exc = RadioError(f"{exc}{server_hint(args)}")
        # Exit code 1 means the synth failed, so no other problem may use it.
        print(f"synthscope: {exc or type(exc).__name__}", file=sys.stderr)
        return USAGE_ERROR
