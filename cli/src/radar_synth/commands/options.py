"""Values and options that several commands share."""

import argparse
import math
import textwrap
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation

from radar_synth.analysis.measure import Verdict
from radar_synth.commands.devices import RECOMMENDED_ATTEN_DB
from radar_synth.radio.base import SPECS
from radar_synth.radio.sim import SimReceiver
from radar_synth.synth.chirp import MAX_OUTPUT_HZ, MIN_OUTPUT_HZ, Chirp

SECONDS = {"ms": Decimal("1e-3"), "us": Decimal("1e-6"), "s": Decimal(1)}
SCALES = {"k": 1_000, "M": 1_000_000, "G": 1_000_000_000}

HELP_WIDTH = 80

LOCK_EXIT_CODES = "Exit codes: 0 locked, 1 not locked, 2 could not run."
VERDICT_EXIT_CODES = "Exit codes: 0 pass, 1 fail, 2 could not run, 3 marginal or inconclusive."
EXIT_CODES = {Verdict.PASS: 0, Verdict.FAIL: 1, Verdict.WARN: 3, Verdict.INCONCLUSIVE: 3}

type Commands = argparse._SubParsersAction[argparse.ArgumentParser]


def add_command(
    commands: Commands,
    name: str,
    about: str,
    examples: str,
    parents: Sequence[argparse.ArgumentParser] = (),
) -> argparse.ArgumentParser:
    """Add a command whose help says what it does and shows how to use it.

    Args:
        commands: The group to add it to.
        name: The word that selects it.
        about: A short line for the list of commands. More sentences may follow after a blank
            line; only the command's own help shows them.
        examples: Whole commands, one to a line. Other text, such as exit codes, may follow
            after a blank line.
        parents: Parsers whose options it shares.

    Returns:
        The command's parser.
    """
    short, _, more = about.partition("\n\n")
    sentence = f"{short[0].upper()}{short[1:]}"
    whole = f"{sentence.rstrip('.?')}{'?' if short.endswith('?') else '.'} {more}".strip()
    commands_shown, _, after = examples.partition("\n\n")
    epilog = f"examples:\n{textwrap.indent(commands_shown, '  ')}"
    return commands.add_parser(
        name, parents=parents, help=short, description=textwrap.fill(whole, HELP_WIDTH),
        epilog=f"{epilog}\n\n{after}" if after else epilog,
        formatter_class=argparse.RawDescriptionHelpFormatter)


def _in_hz(text: str) -> Decimal:
    scale = SCALES.get(text[-1:], 1)
    try:
        value = Decimal(text[:-1] if scale != 1 else text) * scale
    except InvalidOperation:
        value = Decimal("nan")
    if not value.is_finite():
        raise argparse.ArgumentTypeError(f"{text!r} is not a frequency such as 5.8G")
    return value


def frequency(text: str) -> float:
    """Read a frequency such as 5.8G, in Hz."""
    return round(float(_in_hz(text)), 3)


def synth_frequency(text: str) -> int:
    """Read a frequency that the synth can produce, as a whole number of Hz."""
    value = _in_hz(text)
    if value != int(value):
        raise argparse.ArgumentTypeError("the frequency must be a whole number of Hz")
    if not MIN_OUTPUT_HZ <= value <= MAX_OUTPUT_HZ:
        raise argparse.ArgumentTypeError("the synth covers 12.5 MHz to 6.4 GHz")
    return int(value)


def bandwidth(text: str) -> int:
    """Read a bandwidth above zero, as a whole number of Hz."""
    value = _in_hz(text)
    if value != int(value) or value <= 0:
        raise argparse.ArgumentTypeError("the bandwidth must be a whole number of Hz above zero")
    return int(value)


def duration(text: str) -> float:
    """Read a time such as 1ms or 500us, in seconds."""
    for unit, seconds in SECONDS.items():
        if text.endswith(unit):
            # Dividing is exact where multiplying by 1e-6 is not, and 100us is a limit.
            return positive(text.removesuffix(unit)) / float(1 / seconds)
    raise argparse.ArgumentTypeError(f"{text!r} is not a time such as 1ms or 500us")


def sweep_rate(text: str) -> float:
    """Read a rate such as 10M/ms, in Hz per second."""
    change, _, unit = text.partition("/")
    rate = _in_hz(change) if unit in SECONDS else Decimal(0)
    if rate <= 0:
        raise argparse.ArgumentTypeError(f"{text!r} is not a rate such as 10M/ms")
    return float(rate / SECONDS[unit])


def count(text: str) -> int:
    """Read a whole number above zero."""
    if not text.isdecimal() or not int(text):
        raise argparse.ArgumentTypeError("must be a whole number above zero")
    return int(text)


def describe_chirp(chirp: Chirp) -> str:
    """Say in one line what the chip sweeps."""
    shape = "triangle, each way" if chirp.triangle else "sawtooth,"
    pauses = (f", recalibrating every {chirp.recalibrate_hz / 1e6:.4g} MHz"
              if chirp.recalibrate_hz else "")
    return (f"Chirp {chirp.start_hz / 1e6:.6f} to {chirp.stop_hz / 1e6:.6f} MHz, {shape} "
            f"{chirp.time_s * 1e6:.2f} us, {chirp.rate_hz_per_s / 1e9:.3f} MHz/ms{pauses}")


def positive(text: str) -> float:
    """Read a finite number above zero."""
    value = float(text)
    if not (math.isfinite(value) and value > 0):
        raise argparse.ArgumentTypeError("must be a finite number above zero")
    return value


def gain(text: str) -> float | None:
    """Read a receive gain in dB, or None for auto."""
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


def board_options() -> argparse.ArgumentParser:
    """Options that choose the board."""
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--board", metavar="PORT",
                         help="the board's serial port (default: the only one attached)")
    return options


def radio_options(sim_modes: Sequence[str] = SimReceiver.MODES) -> argparse.ArgumentParser:
    """Options that choose the radio.

    Args:
        sim_modes: The conditions of the synth that can be simulated.

    Returns:
        A parser to use as a parent.
    """
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--radio", choices=SPECS, default="pluto",
                         help="which radio to use (default: pluto)")
    options.add_argument("--sim", choices=sim_modes,
                         help="simulate a synth in this condition, with no hardware")
    options.add_argument("--uri", help="Pluto address (default: the one on USB)")
    options.add_argument("--serial", help="B200 serial number, if several are attached")
    options.add_argument("--ref", choices=("internal", "external"),
                         help="B200 10 MHz reference source (default: internal)")
    return options


def receive_options(sim_modes: Sequence[str] = SimReceiver.MODES) -> argparse.ArgumentParser:
    """Options for receiving from the synth with a radio.

    Args:
        sim_modes: The conditions of the synth that can be simulated.

    Returns:
        A parser to use as a parent.
    """
    options = argparse.ArgumentParser(add_help=False, parents=[radio_options(sim_modes)])
    options.add_argument("--atten", type=positive, metavar="DB",
                         help="attenuation fitted between synth and radio, in dB; "
                              f"{RECOMMENDED_ATTEN_DB} recommended")
    options.add_argument("--gain", type=gain, default="auto",
                         help="receive gain in dB, or auto (default: auto)")
    return options
