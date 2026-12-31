"""``measure chirp`` reads the chirp from the board, and judges what the radio hears."""

import json

import pytest

from radar_synth import cli
from radar_synth.commands import measure as command
from radar_synth.radio.sim import SimReceiver
from radar_synth.synth.control import Synth
from radar_synth.synth.micropython import MicroPython

START = ["synth", "chirp", "5.8G", "--bandwidth", "10M", "--time", "1ms", "--center", "--no-view"]
MEASURE = ["measure", "chirp", "--atten", "40"]


@pytest.fixture
def radio(attached, port, monkeypatch):
    """A radio that hears whatever the simulated board was told to sweep."""
    receiver = SimReceiver("locked")
    opened = []

    def open_receiver(_args):
        opened.append(True)
        with MicroPython(port) as python:
            state = Synth(python).status()
        receiver.command(state.chirp or state.freq_hz)
        return receiver

    monkeypatch.setattr(command, "open_receiver", open_receiver)
    receiver.opened = opened
    return receiver


def test_a_good_chirp_passes_and_nothing_on_the_board_changes(radio, board, capsys):
    cli.main(START)
    before = (dict(board.synth.registers), board.synth.calibrations)
    assert cli.main(MEASURE) == 0
    assert (board.synth.registers, board.synth.calibrations) == before
    shown = capsys.readouterr().out
    assert "PASS         straightness" in shown
    assert "Dips" in shown
    assert shown.splitlines()[-1].startswith("PASS: ")


def test_the_result_as_json(radio, capsys):
    cli.main(START)
    capsys.readouterr()
    assert cli.main([*MEASURE, "--json", "--average", "4"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["verdict"] == "PASS"
    assert result["chirp"]["triangle"] is False
    assert result["readings"]["averaged"] == 4
    assert {"name", "verdict", "detail"} == set(result["checks"][0])


def test_a_different_sweep_from_the_one_reported_fails(radio, monkeypatch):
    cli.main(START)
    radio.mode = "absent"
    assert cli.main(MEASURE) == 1


@pytest.mark.parametrize("width", [["10M"], ["30M", "--wide"]])
def test_the_plot_is_drawn(radio, tmp_path, width):
    cli.main(["synth", "chirp", "5.8G", "--bandwidth", *width, "--time", "1ms", "--no-view"])
    picture = tmp_path / "chirp.png"
    cli.main([*MEASURE, "--plot", str(picture)])
    assert picture.stat().st_size > 10_000


def test_no_plot_is_drawn_without_a_sweep(tmp_path, capsys):
    picture = tmp_path / "chirp.png"
    assert cli.main(["measure", "chirp", "--sim", "absent", "--plot", str(picture)]) == 1
    assert not picture.exists()
    assert "No plot" in capsys.readouterr().err


def test_a_clipped_capture_says_why_there_is_no_plot(radio, tmp_path, capsys):
    cli.main(START)
    radio.level_dbfs = 3
    assert cli.main([*MEASURE, "--plot", str(tmp_path / "chirp.png")]) == 3
    assert "no sweep was measured" in capsys.readouterr().err


def test_a_sweep_without_pauses_does_not_mention_them(radio, capsys):
    cli.main(["synth", "chirp", "5.8G", "--bandwidth", "30M", "--time", "1ms", "--triangle",
              "--wide", "--no-view"])
    cli.main(MEASURE)
    assert "Pauses" not in capsys.readouterr().out


def test_it_needs_a_running_chirp(radio, capsys):
    assert cli.main(MEASURE) == 2
    assert "synth chirp" in capsys.readouterr().err
    assert radio.opened == []


def test_it_needs_the_output_on(radio, capsys):
    cli.main(START)
    cli.main(["synth", "off"])
    assert cli.main(MEASURE) == 2
    assert "synth on" in capsys.readouterr().err
    assert radio.opened == []


@pytest.mark.parametrize("words", [[], ["--atten", "10"]])
def test_it_needs_enough_stated_attenuation(attached, board, words, capsys):
    before = board.synth.calibrations
    assert cli.main(["measure", "chirp", *words]) == 2
    assert "--atten" in capsys.readouterr().err
    assert board.synth.calibrations == before


@pytest.mark.parametrize(("mode", "code"), [("locked", 0), ("wrong", 1), ("absent", 1)])
def test_it_can_be_tried_without_hardware(mode, code):
    assert cli.main(["measure", "chirp", "--sim", mode]) == code


@pytest.mark.parametrize("words", [["--average", "0"], ["--sim", "unlocked"]])
def test_bad_values_are_usage_errors(words):
    with pytest.raises(SystemExit) as stopped:
        cli.main([*MEASURE, *words])
    assert stopped.value.code == 2
