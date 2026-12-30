"""The step test drives the synth itself, and puts it back afterwards."""

import pytest

from radar_synth import cli
from radar_synth.commands import measure as command
from radar_synth.radio.sim import SimReceiver

BOOT_HZ = 5_800_000_000
STEPS = ["measure", "steps", "5.79G", "5.8G", "5.81G", "--atten", "40"]


class Listener(SimReceiver):
    """Hears whatever the simulated board radiates."""

    def __init__(self, board):
        super().__init__("locked")
        self.board = board
        self.heard = []

    def capture(self, freq, *args, **kwargs):
        radiated = self.board.synth.rf_out_hz("A")
        self.mode = "locked" if radiated else "absent"
        self.command(radiated or 0)
        self.heard.append(radiated)
        return super().capture(freq, *args, **kwargs)


@pytest.fixture
def listener(attached, board, monkeypatch):
    receiver = Listener(board)
    monkeypatch.setattr(command, "open_receiver", lambda _args: receiver)
    return receiver


def test_steps_tune_the_board_and_restore_it(listener, board, capsys):
    board.globals["pll"].set_freq(5_750_000_000)
    assert cli.main(STEPS) == 0
    assert {5_790_000_000, BOOT_HZ, 5_810_000_000} <= set(listener.heard)
    assert board.synth.rf_out_hz("A") == 5_750_000_000
    assert "PASS" in capsys.readouterr().out


@pytest.mark.parametrize("error", [RuntimeError("unplugged"), KeyboardInterrupt()])
def test_steps_restore_the_board_after_an_error(listener, board, monkeypatch, error):
    def broken(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(listener, "capture", broken)
    if isinstance(error, RuntimeError):
        assert cli.main(STEPS) == 2
    else:
        with pytest.raises(KeyboardInterrupt):
            cli.main(STEPS)
    assert board.synth.rf_out_hz("A") == BOOT_HZ


def test_steps_fail_if_the_synth_does_not_lock(listener, board, capsys):
    board.synth.stuck_unlocked = True
    assert cli.main(STEPS) == 1
    assert "did not lock" in capsys.readouterr().out


def test_steps_need_the_output_on(listener, board, capsys):
    board.globals["pll"].set_bit(44, 6, True)
    assert cli.main(STEPS) == 2
    assert "synth on" in capsys.readouterr().err
    assert listener.heard == []


def test_steps_by_hand_leave_the_board_alone(listener, board, monkeypatch):
    asked = []
    monkeypatch.setattr("builtins.input", asked.append)
    cli.main([*STEPS, "--by-hand"])
    assert len(asked) == 3
    assert set(listener.heard) == {BOOT_HZ}


@pytest.mark.parametrize("group", ["synth", "view", "measure", "radio"])
def test_every_group_explains_itself(group, capsys):
    with pytest.raises(SystemExit) as stopped:
        cli.main([group, "--help"])
    assert stopped.value.code == 0
    assert group in capsys.readouterr().out
