"""The ``synth`` commands: control the board's LMX2572 over USB."""
# ruff: noqa: T201 - printing is how a command answers.

import argparse
import contextlib
import json
import sys
from collections.abc import Generator
from dataclasses import asdict

from radar_synth.commands.devices import open_synth
from radar_synth.commands.options import (
    EXIT_CODES,
    LOCK_EXIT_CODES,
    VERDICT_EXIT_CODES,
    Commands,
    add_command,
    bandwidth,
    board_options,
    describe_chirp,
    duration,
    sweep_rate,
    synth_frequency,
)
from radar_synth.synth import selftest
from radar_synth.synth.chirp import ChirpRequest
from radar_synth.synth.control import LAST_REGISTER, MAX_POWER, State, Synth
from radar_synth.synth.sim import SimBoard
from radar_synth.view import daemon
from radar_synth.view.schema import ChirpSettings, SynthChirped, SynthTuned

NOT_LOCKED = 1  # the same exit code as a failed measurement


def power_code(text: str) -> int:
    """Read an output power code."""
    if not text.isdecimal() or int(text) > MAX_POWER:
        raise argparse.ArgumentTypeError(f"the power code is 0 to {MAX_POWER}")
    return int(text)


def register_range(text: str) -> range:
    """Read one register number, or a range such as 36-46."""
    first, dash, last = text.partition("-")
    if first.isdecimal() and (last.isdecimal() if dash else True):
        start, stop = int(first), int(last or first)
        if start <= stop <= LAST_REGISTER:
            return range(start, stop + 1)
    raise argparse.ArgumentTypeError(f"give a register or range within 0-{LAST_REGISTER}")


def _add_no_view(p: argparse.ArgumentParser) -> None:
    p.add_argument("--no-view", action="store_true",
                   help="leave a running live view where it is, instead of moving it")


def _add_freq(actions: Commands, board: argparse.ArgumentParser) -> None:
    p = add_command(
        actions, "freq", "tune to a steady tone, with RF off until locked\n\n"
        "This also ends a chirp. A live view running on this computer moves to the new frequency.",
        "radar-synth synth freq 5.8G\nradar-synth synth freq 5790.5M --no-view\n\n"
        f"{LOCK_EXIT_CODES}", [board])
    p.add_argument("freq", type=synth_frequency, help="12.5M to 6.4G, in whole Hz")
    _add_no_view(p)


def _add_chirp(actions: Commands, board: argparse.ArgumentParser) -> None:
    p = add_command(
        actions, "chirp", "sweep repeatedly, until synth freq or synth off\n\n"
        "One sweep takes 100 us to 1.31 ms. The chip climbs in whole steps, so the time may move "
        "to fit the bandwidth; the command prints what the chip really does. A live view running "
        "on this computer switches to Chirp mode.\n\n"
        "With --wide, sweeps far beyond 10 MHz pause to recalibrate the oscillator, for at least "
        "50 us each time, so they take longer than --time says.",
        "radar-synth synth chirp 5.8G --bandwidth 10M --rate 10M/ms\n"
        "radar-synth synth chirp 5.8G --bandwidth 10M --time 1.31ms --center\n"
        "radar-synth synth chirp 5.8G --bandwidth 1M --time 100us --triangle\n"
        "radar-synth synth chirp 5.8G --bandwidth 200M --time 1ms --triangle --wide\n"
        f"radar-synth synth freq 5.8G    # back to a steady tone\n\n{LOCK_EXIT_CODES}", [board])
    p.add_argument("freq", type=synth_frequency,
                   help="where the sweep starts, or its middle with --center")
    p.add_argument("--bandwidth", type=bandwidth, required=True, metavar="HZ",
                   help="up to 10M from 3.2 GHz up, or 200M with --wide; half that from "
                        "1.6 GHz, and so on")
    pace = p.add_mutually_exclusive_group(required=True)
    pace.add_argument("--rate", type=sweep_rate, help="how fast to sweep, such as 10M/ms")
    pace.add_argument("--time", type=duration,
                      help="or how long one sweep takes, such as 1ms or 100us")
    p.add_argument("--center", "--centre", dest="centred", action="store_true",
                   help="FREQ is the middle of the sweep, not the start")
    p.add_argument("--triangle", action="store_true",
                   help="sweep up then down, instead of jumping back to the start")
    p.add_argument("--wide", action="store_true",
                   help="allow up to 200M, which may pause on the way to recalibrate")
    _add_no_view(p)


def add_parser(commands: Commands) -> None:
    """Add the ``synth`` commands.

    Args:
        commands: The program's subcommands.
    """
    board = argparse.ArgumentParser(add_help=False, parents=[board_options()])
    board.add_argument("--sim", action="store_true",
                       help="use a simulated board, which forgets everything between commands")
    board.add_argument("--json", action="store_true", help="print the result as JSON, for scripts")
    board.set_defaults(run=run)

    group = commands.add_parser(
        "synth", help="control the board's LMX2572 over USB",
        description="Control the board's LMX2572 over USB. Settings last until the board restarts.")
    actions = group.add_subparsers(dest="action", required=True)
    add_command(actions, "status", "show lock, frequency, power and outputs",
                f"radar-synth synth status\nradar-synth synth status --json\n\n{LOCK_EXIT_CODES}",
                [board])
    _add_freq(actions, board)
    _add_chirp(actions, board)
    p = add_command(actions, "power", "set output A's power code",
                    f"radar-synth synth power 20\n\n{LOCK_EXIT_CODES}", [board])
    p.add_argument("power", type=power_code,
                   help=f"0 to {MAX_POWER}; not dBm, and it has little effect above 35")
    add_command(actions, "on", "turn output A on, if locked",
                f"radar-synth synth on\n\n{LOCK_EXIT_CODES}", [board])
    add_command(actions, "off", "turn output A off",
                f"radar-synth synth off\n\n{LOCK_EXIT_CODES}", [board])
    add_command(
        actions, "selftest", "test the board over USB, with RF off\n\n"
        "It checks the registers, the reference, that the PLL locks from 3.2 to 6.4 GHz, and that "
        "losing lock shows. Both outputs are off until it returns to the earlier frequency; then "
        "J4 transmits again if it did before. It does not need the radio.",
        f"radar-synth synth selftest\nradar-synth synth selftest --json\n\n{VERDICT_EXIT_CODES}",
        [board])
    p = add_command(
        actions, "registers", "read registers from the chip; this interrupts lock briefly\n\n"
        "A running chirp is not interrupted.",
        "radar-synth synth registers\nradar-synth synth registers 44\n"
        f"radar-synth synth registers 36-46\n\n{LOCK_EXIT_CODES}", [board])
    p.add_argument("registers", type=register_range, nargs="?",
                   default=range(LAST_REGISTER + 1), help="such as 44 or 36-46 (default: all)")


@contextlib.contextmanager
def _open(args: argparse.Namespace) -> Generator[Synth]:
    if args.sim:
        yield Synth(SimBoard())
        return
    with open_synth(args.board) as synth:
        yield synth


def _apply(synth: Synth, args: argparse.Namespace) -> State:
    match args.action:
        case "freq":
            return synth.tune(args.freq)
        case "chirp":
            time_s = args.time or args.bandwidth / args.rate
            return synth.chirp(ChirpRequest(
                args.freq, args.bandwidth, time_s, args.centred, args.triangle, args.wide))
        case "power":
            return synth.set_power(args.power)
        case "on" | "off":
            return synth.set_output(args.action == "on")
        case _:
            return synth.status()


def _describe(state: State) -> str:
    lock = "locked" if state.locked else "NOT locked"
    signal = describe_chirp(state.chirp) if state.chirp else f"{state.freq_hz / 1e6:.6f} MHz"
    text = (f"{signal}, {lock}, power code {state.power}, "
            f"output A {'on' if state.output_a else 'off'}")
    return f"{text}, output B on" if state.output_b else text


def _move_view(state: State) -> None:
    """Show the synth's output in a running live view. Trouble there does not fail the command."""
    chirp = state.chirp
    try:
        if chirp:
            expected = ChirpSettings(
                start_hz=chirp.start_hz, bandwidth_hz=chirp.stop_hz - chirp.start_hz,
                time_s=chirp.time_s, triangle=chirp.triangle)
            moved = daemon.send(SynthChirped(action="synth_chirped", chirp=expected))
        else:
            moved = daemon.send(SynthTuned(action="synth_tuned", freq_hz=state.freq_hz))
    except (RuntimeError, ValueError) as exc:
        print(f"Live view not moved: {exc}", file=sys.stderr)
        return
    if moved:
        shown = "the chirp" if chirp else f"{state.freq_hz / 1e6:.6f} MHz"
        print(f"Live view moved to {shown}", file=sys.stderr)


def _selftest(args: argparse.Namespace) -> int:
    with _open(args) as synth:
        try:
            report = selftest.run(synth)
        except KeyboardInterrupt:
            print(f"\nInterrupted. {selftest.RF_UNKNOWN}", file=sys.stderr)
            raise
    if args.json:
        print(json.dumps({
            "verdict": report.verdict,
            "checks": [vars(check) for check in report.checks],
            "hint": report.hint,
            "points": [asdict(point) for point in report.points],
            "state": asdict(report.state) if report.state else None,
        }, indent=2))
        return EXIT_CODES[report.verdict]
    for check in report.checks:
        print(f"  {check.verdict:<13}{check.name:<16}{check.detail}")
    if report.hint:
        print(report.hint)
    print(selftest.NOT_TESTED)
    ending = f"back at {_describe(report.state)}" if report.state else "stopped without tuning"
    print(f"{report.verdict}: {ending}")
    return EXIT_CODES[report.verdict]


def run(args: argparse.Namespace) -> int:
    """Carry out a ``synth`` command.

    Args:
        args: The parsed command line.

    Returns:
        The exit code: 0 if the PLL is locked afterwards, otherwise 1. ``selftest`` returns those
        of a verdict.
    """
    if args.action == "selftest":
        return _selftest(args)
    values: dict[int, int] = {}
    with _open(args) as synth:
        if args.action == "registers":
            values, state = synth.registers(args.registers)
            if not state.chirp:
                print("Reading registers interrupted lock and RF briefly", file=sys.stderr)
        else:
            state = _apply(synth, args)
    if args.json:
        extra = {"registers": values} if values else {}
        print(json.dumps(asdict(state) | extra, indent=2))
    else:
        for number, value in values.items():
            print(f"R{number} 0x{value:04X}")
        print(_describe(state))
    if args.action in ("freq", "chirp") and not (args.sim or args.no_view):
        _move_view(state)
    return 0 if state.locked else NOT_LOCKED
