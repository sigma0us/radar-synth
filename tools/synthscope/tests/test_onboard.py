import numpy as np
import pytest
from fake_espsdr import GAIN_MAX, PIN_CE, PIN_REF_EN, FakeEspSdr

from synthscope import onboard
from synthscope.cli import main
from synthscope.espsdr import PINNED_REVISION, EspSdr
from synthscope.measure import Verdict
from synthscope.radio import RadioError

F0 = 2_453_000_000


def run(device):
    return onboard.run(EspSdr(device), F0, rounds=5)


def verdicts(result):
    return {check.name: check.verdict for check in result.checks}


@pytest.fixture(scope="module")
def working():
    device = FakeEspSdr(ppm=-12)
    return device, run(device)


@pytest.fixture(scope="module")
def silent():
    device = FakeEspSdr(leak_dbfs=-120)
    return device, run(device)


def powers_written(device):
    """Power codes seen in writes to R44, from the pin commands."""
    sent = []
    write = device.board.synth.write

    def record(register, value):
        if register == 44:
            sent.append(value >> 8 & 0x3F)
        write(register, value)

    device.board.synth.write = record
    return sent


def test_working_board_passes(working):
    device, result = working
    assert result.verdict is Verdict.PASS, result.checks
    assert result.ppm == pytest.approx(-12, abs=1)
    assert result.power_code == 10
    assert result.gain_index == GAIN_MAX
    assert result.revision == PINNED_REVISION
    assert device.pins[PIN_CE] == device.pins[PIN_REF_EN] == "0"
    assert not device.overlapped


def test_every_state_is_reported(working):
    text = "\n".join(onboard.format_result(working[1]))
    for expected in (
        "round 1", "round 5", "2353", "2553", "CE low", "gain index 60", "power code 10",
        "ppm", "PASS", "output power", "J4", "lock-detect", "5.8 GHz",
    ):
        assert expected in text, expected
    assert "locked" not in text.lower()


def test_silent_board_is_inconclusive(silent):
    _, result = silent
    assert verdicts(result) == {"carrier": Verdict.INCONCLUSIVE}
    assert result.power_code == 50
    assert result.ppm is None
    text = "\n".join(onboard.format_result(result))
    assert "INCONCLUSIVE" in text and "no line" in text
    assert "locked" not in text.lower()


def test_power_is_raised_only_until_there_is_a_line():
    device = FakeEspSdr(leak_dbfs=-83)
    device.db_per_power_code = 1.5
    powers = powers_written(device)
    result = run(device)
    assert result.power_code == 25
    assert 50 not in powers


@pytest.mark.parametrize("leak", [-74, -72, -70, -68, -66])
def test_a_faint_line_gets_more_power(leak):
    device = FakeEspSdr(leak_dbfs=leak)
    device.db_per_power_code = 0.6
    result = run(device)
    assert result.verdict is Verdict.PASS, result.checks


def test_an_outside_line_does_not_stop_the_power_rising():
    device = FakeEspSdr(leak_dbfs=-85)
    device.db_per_power_code = 1.5
    device.background_hz, device.background_dbfs = F0 + 200e3, -68
    result = run(device)
    assert result.verdict is Verdict.PASS, result.checks
    assert result.power_code == 50


@pytest.mark.parametrize("busy", [(1, 4, 7), (0, 2, 5, 7)])
def test_wifi_at_set_up_does_not_hide_faint_leakage(busy):
    device = FakeEspSdr(leak_dbfs=-62)
    device.wifi_in = lambda capture: capture % 9 in busy
    result = run(device)
    assert result.verdict is Verdict.PASS, result.checks
    assert result.gain_index == GAIN_MAX


def test_a_signal_in_most_bursts_does_lower_the_gain():
    device = FakeEspSdr()
    device.wifi_in = lambda capture: capture % 9 in (0, 2, 4, 6, 8)
    assert run(device).gain_index < GAIN_MAX


@pytest.mark.parametrize("clips_only_below_2400", [False, True])
def test_power_that_clips_at_the_lowest_gain_is_not_kept(clips_only_below_2400):
    device = FakeEspSdr(leak_dbfs=50)
    device.db_per_power_code = 1
    device.divider_leak_dbfs = 47  # so the first power code does not qualify
    if clips_only_below_2400:
        device.db_per_power_code = 0.1
        tones = device._tones
        device._tones = lambda: ((hz, level + 2 * (hz < 2400e6)) for hz, level in tones())
    result = run(device)
    assert result.power_code == 10
    assert device.gain == result.gain_index
    assert device.board.synth.field(44, 13, 8) == 10
    assert verdicts(result)["output switch"] is Verdict.INCONCLUSIVE  # not merely "level"


def silent_board():
    return FakeEspSdr(leak_dbfs=-120)


def wifi_alone():
    device = FakeEspSdr(leak_dbfs=-120)
    device.wifi_in = lambda capture: capture % 9 in (0, 2, 5, 7)
    return device


def outside_line_alone():
    device = FakeEspSdr(leak_dbfs=-120)
    device.background_hz, device.background_dbfs = F0 + 150e3, -45
    return device


def dead_output_with_divider_leakage():
    device = FakeEspSdr(leak_dbfs=-120)
    device.divider_leak_dbfs = -45
    return device


@pytest.mark.parametrize("seed", range(3))
@pytest.mark.parametrize(
    "make", [silent_board, wifi_alone, outside_line_alone, dead_output_with_divider_leakage]
)
def test_nothing_from_output_a_is_inconclusive(make, seed):
    device = make()
    device._rng = np.random.default_rng(seed)
    result = run(device)
    assert result.verdict is Verdict.INCONCLUSIVE, result.checks
    assert result.power_code == 50


def test_wifi_bursts_do_not_change_a_pass():
    device = FakeEspSdr()
    device.wifi_in = lambda capture: capture % 9 in (1, 4, 7)
    assert run(device).verdict is Verdict.PASS


def test_wifi_alone_is_inconclusive():
    device = FakeEspSdr(leak_dbfs=-120)
    device.wifi_in = lambda capture: capture % 9 in (1, 4, 7)
    assert run(device).verdict is Verdict.INCONCLUSIVE


def test_steady_outside_line_is_inconclusive():
    device = FakeEspSdr()
    device.db_per_power_code = 0
    device.leak_dbfs = -35
    device.background_hz = F0 + 10e3
    assert run(device).verdict is Verdict.INCONCLUSIVE


def test_divider_leakage_is_inconclusive():
    device = FakeEspSdr()
    device.divider_leak_dbfs = -33
    device.db_per_power_code = 0
    result = verdicts(run(device))
    assert result.pop("output switch") is Verdict.INCONCLUSIVE
    assert set(result.values()) == {Verdict.PASS}


@pytest.mark.parametrize("ppm", [100, -100])
def test_wrong_frequency_fails(ppm):
    assert verdicts(run(FakeEspSdr(ppm=ppm)))["frequency"] is Verdict.FAIL


def test_synthesizer_that_ignores_commands_fails():
    device = FakeEspSdr()
    device.stuck_hz = F0
    assert verdicts(run(device))["frequency"] is Verdict.FAIL


def test_receiver_spur_fails():
    device = FakeEspSdr(leak_dbfs=-30)
    device.stuck_hz = 1e9  # nothing from the synthesizer in view
    device.receiver_spur_hz = 3e6
    assert verdicts(run(device))["receiver moved"] is Verdict.FAIL


def test_gain_is_fixed_after_selection():
    device = FakeEspSdr(leak_dbfs=10)
    result = run(device)
    gains = [line for line in device.log if line.startswith("GAIN MANUAL")]
    assert len(gains) > 1 and gains[-1] == f"GAIN MANUAL {result.gain_index}"
    states = 2 * 5 + 9  # on and off in each round, then the other checks
    after = device.log[len(device.log) - device.log[::-1].index(gains[-1]) :]
    # Set-up readings only choose the settings: every judged state is read afresh.
    assert sum(line.startswith("CAP20") for line in after) == 9 * states


def test_strong_leakage_steps_the_gain_down():
    result = run(FakeEspSdr(leak_dbfs=10))
    assert result.verdict is Verdict.PASS
    assert 40 <= result.gain_index < GAIN_MAX


def test_leakage_too_strong_for_any_gain_is_inconclusive():
    result = run(FakeEspSdr(leak_dbfs=80))
    assert verdicts(result) == {"level": Verdict.INCONCLUSIVE}
    assert result.gain_index == 0


def test_gain_allows_for_the_strongest_of_the_three_frequencies():
    device = FakeEspSdr(leak_dbfs=-5)
    tones = device._tones
    device._tones = lambda: ((hz, level + 5 * (hz < 2400e6)) for hz, level in tones())
    result = run(device)
    assert result.verdict is Verdict.PASS, result.checks
    assert result.gain_index < GAIN_MAX


def test_outside_line_at_another_frequency_does_not_fail_a_working_board():
    device = FakeEspSdr(leak_dbfs=-40)
    device.db_per_power_code = 0
    device.background_hz = 2553.3e6
    assert verdicts(run(device))["frequency"] is Verdict.INCONCLUSIVE


def test_gain_stays_within_the_limit_at_every_frequency():
    device = FakeEspSdr()
    respond = device._reply

    def lower_limit_at_the_top(line):
        reply = respond(line)
        if line == "LIMITS?" and device.mhz > 2500:
            reply = reply.replace(b"[0, 60, 1]", b"[0, 48, 1]")
        return reply

    device._reply = lower_limit_at_the_top
    assert run(device).gain_index == 48


def test_reboot_mid_run_is_an_error():
    device = FakeEspSdr()
    device.reboot_after_captures = 40
    with pytest.raises(RadioError, match="restarted"):
        run(device)
    assert device.pins[PIN_CE] == "0"


def test_states_are_interleaved():
    device = FakeEspSdr()
    states = []
    capture = device._capture

    def record():
        states.append(device.board.synth.rf_out_hz("A") is not None)
        return capture()

    device._capture = record
    run(device)
    changes = [states[0]] + [b for a, b in zip(states, states[1:], strict=False) if a != b]
    # Once for set-up, five rounds, then on for the frequency checks and off with CE low.
    assert changes == [True, False] * 7


# --- command line --------------------------------------------------------------------------


@pytest.fixture
def plugged_in(monkeypatch):
    """Connect the command line to a simulated device, and record each port it opens."""
    opened = []

    def plug_in(device):
        def open_port(port):
            opened.append(port)
            return device

        monkeypatch.setattr("synthscope.serial_link.SerialLink", open_port)
        return opened

    return plug_in


def test_command_passes(plugged_in, capsys):
    device = FakeEspSdr()
    opened = plugged_in(device)
    assert main(["onboard", "--port", "/dev/example"]) == 0
    assert opened == ["/dev/example"]
    assert device.closed
    out = capsys.readouterr().out
    assert "PASS" in out and "does not show" in out
    assert "locked" not in out.lower()


def test_command_failure_exits_1(plugged_in):
    plugged_in(FakeEspSdr(ppm=100))
    assert main(["onboard", "--port", "x"]) == 1


def test_command_inconclusive_exits_3(plugged_in):
    plugged_in(FakeEspSdr(leak_dbfs=-120))
    assert main(["onboard", "--port", "x"]) == 3


def test_command_on_another_device_exits_2(plugged_in, capsys):
    device = FakeEspSdr()
    device.micropython = True
    plugged_in(device)
    assert main(["onboard", "--port", "x"]) == 2
    assert "MicroPython" in capsys.readouterr().err
    assert device.closed


def test_unplugging_exits_2_and_says_to_remove_power(plugged_in, capsys):
    device = FakeEspSdr()
    device.lose_after = 9_000
    plugged_in(device)
    assert main(["onboard", "--port", "x"]) == 2
    assert "remove power" in capsys.readouterr().err


@pytest.mark.parametrize(
    "args", [["onboard"], ["onboard", "--port", "x", "--atten", "40"]], ids=["no port", "atten"]
)
def test_bad_arguments_are_refused(args, plugged_in):
    opened = plugged_in(FakeEspSdr())
    with pytest.raises(SystemExit) as caught:
        main(args)
    assert caught.value.code == 2
    assert opened == []


@pytest.mark.parametrize("freq", ["2440M", "2500M", "5.8G", "2453.5M", "2380M", "2555M", "2399M"])
def test_bad_frequency_never_opens_the_port(freq, plugged_in, capsys):
    opened = plugged_in(FakeEspSdr())
    assert main(["onboard", "--port", "x", "--freq", freq]) == 2
    assert opened == []
    assert "MHz" in capsys.readouterr().err


def test_too_few_rounds_never_opens_the_port(plugged_in, capsys):
    opened = plugged_in(FakeEspSdr())
    assert main(["onboard", "--port", "x", "--rounds", "4"]) == 2
    assert opened == []
    assert "5" in capsys.readouterr().err
