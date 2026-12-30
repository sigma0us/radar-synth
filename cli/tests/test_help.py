"""The help and the docs must be complete, and must show commands that work."""

import argparse
import re
import shlex
from collections.abc import Iterator
from pathlib import Path

import pytest

from radar_synth import cli

ROOT = Path(__file__).resolve().parents[2]
DOCS = [ROOT / "README.md", ROOT / "cli" / "README.md", ROOT / "docs" / "using-radar-synth.md"]
SHOWN = re.compile(r"^\s*(?:\./)?(radar-synth .+?)\s*$", re.MULTILINE)
HIDDEN = {"radar-synth view run"}  # the background process, which people do not start


def _parsers(parser: argparse.ArgumentParser) -> Iterator[argparse.ArgumentParser]:
    if parser.prog in HIDDEN:
        return
    yield parser
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                yield from _parsers(child)


def _is_group(parser: argparse.ArgumentParser) -> bool:
    return any(isinstance(a, argparse._SubParsersAction) for a in parser._actions)


PARSERS = {p.prog: p for p in _parsers(cli.build_parser())}
COMMANDS = {name: p for name, p in PARSERS.items() if not _is_group(p)}


def _check(command: str) -> None:
    """Parse a command as the tool would, without running it."""
    words = shlex.split(command, comments=True)[1:]
    try:
        cli.build_parser().parse_args(words)
    except SystemExit as exc:
        if exc.code:
            pytest.fail(f"the tool refuses: {command}")


def test_all_the_commands_are_found():
    assert len(COMMANDS) == 17


@pytest.mark.parametrize("name", PARSERS)
def test_every_command_and_option_is_explained(name):
    parser = PARSERS[name]
    assert parser.description
    unexplained = [a.dest for a in parser._actions
                   if not a.help and not isinstance(a, argparse._SubParsersAction)]
    assert unexplained == []


@pytest.mark.parametrize("name", COMMANDS)
def test_every_command_shows_examples_of_itself(name):
    examples = SHOWN.findall(COMMANDS[name].epilog or "")
    assert examples
    assert examples[0].startswith(name)
    for example in examples:
        _check(example)


@pytest.mark.parametrize("name", PARSERS)
def test_help_fits_a_terminal(name, monkeypatch):
    monkeypatch.setenv("COLUMNS", "100")
    assert max(map(len, PARSERS[name].format_help().splitlines())) <= 100


@pytest.mark.parametrize("path", DOCS, ids=lambda p: str(p.relative_to(ROOT)))
def test_commands_in_the_docs_work(path):
    commands = SHOWN.findall(path.read_text())
    assert commands
    for command in commands:
        _check(command)


@pytest.mark.parametrize("name", COMMANDS)
def test_the_guide_mentions_every_command(name):
    assert name in DOCS[-1].read_text()
