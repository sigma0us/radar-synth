"""Control the radar-synth board, watch its spectrum and measure its output."""

import argparse
import sys

from radar_synth.commands import measure, radio, synth, view
from radar_synth.radio.base import RadioError

EPILOG = """\
examples:
  radar-synth synth status
  radar-synth synth freq 5.8G
  radar-synth synth chirp 5.8G --bandwidth 10M --time 1ms
  radar-synth view start --atten 40
  radar-synth measure check 5.8G --atten 40

Write frequencies as 5.8G, 5800M or 5800000000, and times as 1ms or 100us.
Fit 40 dB of attenuation between the synth and the radio, and state it with --atten.
Add --help to any command for its options and examples. The guide is
docs/using-radar-synth.md in the repository."""

COULD_NOT_RUN = 2  # Exit code 1 means the synth failed, so no other problem may use it.


def build_parser() -> argparse.ArgumentParser:
    """Build the command line from each group of commands."""
    parser = argparse.ArgumentParser(prog="radar-synth", description=__doc__, epilog=EPILOG,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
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
