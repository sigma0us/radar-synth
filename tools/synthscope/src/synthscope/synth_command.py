"""The ``synth`` commands: control the board's LMX2572 over USB."""

import argparse
import contextlib
import json
import sys
from collections.abc import Generator
from dataclasses import asdict
from decimal import Decimal, InvalidOperation

from serial.tools import list_ports

from synthscope.micropython import MicroPython
from synthscope.radio import RadioError
from synthscope.serial_link import SerialLink
from synthscope.synth import LAST_REGISTER, MAX_OUTPUT_HZ, MAX_POWER, MIN_OUTPUT_HZ, State, Synth
from synthscope.synth_sim import SimBoard

MICROPYTHON_USB_ID = (0x303A, 0x4001)  # MicroPython on an ESP32-S3
SCALES = {"k": 1_000, "M": 1_000_000, "G": 1_000_000_000}
NOT_LOCKED = 1  # the same exit code as a failed check


def synth_frequency(text: str) -> int:
    """Read a frequency such as 5.8G as a whole number of Hz, without rounding."""
    scale = SCALES.get(text[-1:], 1)
    try:
        value = Decimal(text[:-1] if scale != 1 else text) * scale
        hz = int(value)
    except (InvalidOperation, ValueError, OverflowError):
        raise argparse.ArgumentTypeError(f"{text!r} is not a frequency such as 5.8G") from None
    if hz != value:
        raise argparse.ArgumentTypeError("the frequency must be a whole number of Hz")
    if not MIN_OUTPUT_HZ <= hz <= MAX_OUTPUT_HZ:
        raise argparse.ArgumentTypeError("the synth covers 12.5 MHz to 6.4 GHz")
    return hz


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


def add_parser(commands: "argparse._SubParsersAction[argparse.ArgumentParser]") -> None:
    """Add the ``synth`` commands.

    Args:
        commands: The program's subcommands.
    """
    board = argparse.ArgumentParser(add_help=False)
    board.add_argument("--port", help="the board's serial port (default: the only one attached)")
    board.add_argument("--sim", action="store_true",
                       help="use a simulated board, which forgets everything between commands")
    board.add_argument("--json", action="store_true")

    synth = commands.add_parser("synth", help="control the board's LMX2572 over USB")
    actions = synth.add_subparsers(dest="synth_action", required=True)
    actions.add_parser("status", parents=[board], help="show lock, frequency, power and outputs")
    p = actions.add_parser("freq", parents=[board], help="tune, with RF off until locked")
    p.add_argument("freq", type=synth_frequency, help="12.5M to 6.4G")
    p = actions.add_parser("power", parents=[board], help="set output A's power code")
    p.add_argument("power", type=power_code,
                   help=f"0 to {MAX_POWER}; not dBm, and it has little effect above 35")
    actions.add_parser("on", parents=[board], help="turn output A on, if locked")
    actions.add_parser("off", parents=[board], help="turn output A off")
    p = actions.add_parser("registers", parents=[board],
                           help="read registers from the chip; this interrupts lock briefly")
    p.add_argument("registers", type=register_range, nargs="?",
                   default=range(LAST_REGISTER + 1), help="such as 44 or 36-46 (default: all)")


def find_port() -> str:
    """Find the only MicroPython board on USB.

    Returns:
        Its serial port.

    Raises:
        RadioError: If there is none, or more than one.
    """
    found = [p.device for p in list_ports.comports() if (p.vid, p.pid) == MICROPYTHON_USB_ID]
    if len(found) == 1:
        return found[0]
    problem = f"several boards are attached ({', '.join(found)})" if found else "no board found"
    raise RadioError(f"{problem}; choose its serial port with --port")


@contextlib.contextmanager
def _open(args: argparse.Namespace) -> Generator[Synth]:
    if args.sim:
        yield Synth(SimBoard())
        return
    with MicroPython(SerialLink(args.port or find_port())) as python:
        yield Synth(python)


def _apply(synth: Synth, args: argparse.Namespace) -> State:
    match args.synth_action:
        case "freq":
            return synth.tune(args.freq)
        case "power":
            return synth.set_power(args.power)
        case "on" | "off":
            return synth.set_output(args.synth_action == "on")
        case _:
            return synth.status()


def _describe(state: State) -> str:
    lock = "locked" if state.locked else "NOT locked"
    text = (f"{state.freq_hz / 1e6:.6f} MHz, {lock}, power code {state.power}, "
            f"output A {'on' if state.output_a else 'off'}")
    return f"{text}, output B on" if state.output_b else text


def run(args: argparse.Namespace) -> int:
    """Carry out a ``synth`` command.

    Args:
        args: The parsed command line.

    Returns:
        The exit code: 0 if the PLL is locked afterwards, otherwise 1.
    """
    values: dict[int, int] = {}
    with _open(args) as synth:
        if args.synth_action == "registers":
            print("Reading registers interrupts lock and RF briefly", file=sys.stderr)
            values, state = synth.registers(args.registers)
        else:
            state = _apply(synth, args)
    if args.json:
        extra = {"registers": values} if values else {}
        print(json.dumps(asdict(state) | extra, indent=2))
    else:
        for number, value in values.items():
            print(f"R{number} 0x{value:04X}")
        print(_describe(state))
    return 0 if state.locked else NOT_LOCKED
