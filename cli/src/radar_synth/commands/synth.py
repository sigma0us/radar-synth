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
    Commands,
    bandwidth,
    board_options,
    duration,
    sweep_rate,
    synth_frequency,
)
from radar_synth.synth.chirp import Chirp, ChirpRequest
from radar_synth.synth.control import LAST_REGISTER, MAX_POWER, State, Synth
from radar_synth.synth.sim import SimBoard
from radar_synth.view import daemon
from radar_synth.view.schema import SynthTuned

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


def _add_chirp(p: argparse.ArgumentParser) -> None:
    p.add_argument("freq", type=synth_frequency, help="where the sweep starts")
    p.add_argument("--bandwidth", type=bandwidth, required=True, metavar="HZ",
                   help="up to 10M from 3.2 GHz up, half that from 1.6 GHz, and so on")
    pace = p.add_mutually_exclusive_group(required=True)
    pace.add_argument("--rate", type=sweep_rate, help="how fast to sweep, such as 10M/ms")
    pace.add_argument("--time", type=duration, help="or how long one sweep takes, such as 1ms")
    p.add_argument("--center", "--centre", dest="centred", action="store_true",
                   help="FREQ is the middle of the sweep, not the start")
    p.add_argument("--triangle", action="store_true",
                   help="sweep up then down, instead of jumping back to the start")


def add_parser(commands: Commands) -> None:
    """Add the ``synth`` commands.

    Args:
        commands: The program's subcommands.
    """
    board = argparse.ArgumentParser(add_help=False, parents=[board_options()])
    board.add_argument("--sim", action="store_true",
                       help="use a simulated board, which forgets everything between commands")
    board.add_argument("--json", action="store_true")

    board.set_defaults(run=run)

    group = commands.add_parser("synth", help="control the board's LMX2572 over USB")
    actions = group.add_subparsers(dest="action", required=True)
    actions.add_parser("status", parents=[board], help="show lock, frequency, power and outputs")
    p = actions.add_parser("freq", parents=[board], help="tune, with RF off until locked")
    p.add_argument("freq", type=synth_frequency, help="12.5M to 6.4G")
    chirp = actions.add_parser("chirp", parents=[board],
                               help="sweep repeatedly, until synth freq or synth off")
    _add_chirp(chirp)
    for moves in (p, chirp):
        moves.add_argument("--no-view", action="store_true",
                           help="leave a running live view where it is, instead of moving it")
    p = actions.add_parser("power", parents=[board], help="set output A's power code")
    p.add_argument("power", type=power_code,
                   help=f"0 to {MAX_POWER}; not dBm, and it has little effect above 35")
    actions.add_parser("on", parents=[board], help="turn output A on, if locked")
    actions.add_parser("off", parents=[board], help="turn output A off")
    p = actions.add_parser("registers", parents=[board],
                           help="read registers from the chip; this interrupts lock briefly")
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
                args.freq, args.bandwidth, time_s, args.centred, args.triangle))
        case "power":
            return synth.set_power(args.power)
        case "on" | "off":
            return synth.set_output(args.action == "on")
        case _:
            return synth.status()


def _describe_chirp(chirp: Chirp) -> str:
    shape = "triangle, each way" if chirp.triangle else "sawtooth,"
    return (f"Chirp {chirp.start_hz / 1e6:.6f} to {chirp.stop_hz / 1e6:.6f} MHz, {shape} "
            f"{chirp.time_s * 1e6:.2f} us, {chirp.rate_hz_per_s / 1e9:.3f} MHz/ms")


def _describe(state: State) -> str:
    lock = "locked" if state.locked else "NOT locked"
    signal = _describe_chirp(state.chirp) if state.chirp else f"{state.freq_hz / 1e6:.6f} MHz"
    text = (f"{signal}, {lock}, power code {state.power}, "
            f"output A {'on' if state.output_a else 'off'}")
    return f"{text}, output B on" if state.output_b else text


def _move_view(state: State) -> None:
    """Centre a running live view on the synth. Trouble there does not fail the command."""
    chirp = state.chirp
    # A chirp's middle is not a whole number of Hz, so give the page a tidy one.
    freq_hz = round((chirp.start_hz + chirp.stop_hz) / 2, -3) if chirp else state.freq_hz
    try:
        moved = daemon.send(SynthTuned(action="synth_tuned", freq_hz=freq_hz))
    except RuntimeError as exc:
        print(f"Live view not moved: {exc}", file=sys.stderr)
        return
    if moved:
        print(f"Live view moved to {freq_hz / 1e6:.6f} MHz", file=sys.stderr)


def run(args: argparse.Namespace) -> int:
    """Carry out a ``synth`` command.

    Args:
        args: The parsed command line.

    Returns:
        The exit code: 0 if the PLL is locked afterwards, otherwise 1.
    """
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
