"""Control the radar-synth board, watch its spectrum and measure its output."""

import argparse
import sys

from radar_synth.commands import measure, radio, synth, view
from radar_synth.radio.base import RadioError

COULD_NOT_RUN = 2  # Exit code 1 means the synth failed, so no other problem may use it.


def build_parser() -> argparse.ArgumentParser:
    """Build the command line from each group of commands."""
    parser = argparse.ArgumentParser(prog="radar-synth", description=__doc__)
    commands = parser.add_subparsers(dest="group", required=True)
    for group in (synth, view, measure, radio):
        group.add_parser(commands)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run a command.

    Args:
        argv: The words after the program's name (default: the real ones).

    Returns:
        The exit code.
    """
    args = build_parser().parse_args(argv)
    try:
        return int(args.run(args))
    except (RuntimeError, ValueError, OSError, EOFError) as exc:
        in_use = isinstance(exc, RadioError) and "uses_radio" in args and view.is_running()
        hint = ". The live view may be using it; stop it with 'radar-synth view stop'"
        message = f"{exc or type(exc).__name__}{hint if in_use else ''}"
        print(f"radar-synth: {message}", file=sys.stderr)  # noqa: T201
        return COULD_NOT_RUN
