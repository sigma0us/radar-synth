"""The board's self-test, run by the real firmware on a simulated board with faults."""

import json

import pytest

from radar_synth import cli
from radar_synth.analysis.measure import Verdict
from radar_synth.synth import selftest
from radar_synth.synth.chirp import ChirpRequest
from radar_synth.synth.control import Synth
from radar_synth.synth.micropython import MicroPython
from radar_synth.synth.serial_link import BoardError

BOOT_HZ = 5_800_000_000
NAMES = ["registers", "reference", "lock range", "lock time", "VCO calibration", "loss of lock"]
OUTPUTS_OFF = 0b11


@pytest.fixture
def synth(port):
    with MicroPython(port) as python:
        yield Synth(python)


@pytest.fixture
def tuned_with_rf(board, monkeypatch):
    """Every VCO frequency that was tuned while an output was on."""
    seen, write = [], board.synth.write

    def watched(register, value):
        write(register, value)
        if register == 0 and value & 0x8 and board.synth.field(44, 7, 6) != OUTPUTS_OFF:
            seen.append(board.synth.vco_hz())

    monkeypatch.setattr(board.synth, "write", watched)
    return seen


def verdicts(report):
    return {check.name: check.verdict for check in report.checks}


def failed(report):
    return {name for name, verdict in verdicts(report).items() if verdict is not Verdict.PASS}


def detail(report, name):
    return next(check.detail for check in report.checks if check.name == name)


def test_a_good_board_passes_with_rf_off_and_is_put_back(synth, board, tuned_with_rf):
    report = selftest.run(synth)
    assert verdicts(report) == dict.fromkeys(NAMES, Verdict.PASS)
    assert report.verdict is Verdict.PASS
    assert report.hint is None
    assert tuned_with_rf == []
    assert board.synth.emissions == []
    assert (report.state.freq_hz, report.state.output_a, report.state.output_b) == (
        BOOT_HZ, True, False)
    assert board.synth.rf_out_hz("A") == BOOT_HZ
    assert board.backfed == set()


def test_the_points_cover_the_vco_with_the_fraction_in_use():
    points = selftest.POINTS_HZ
    assert len(points) == 65
    assert (points[0], points[-1]) == (3_200_000_000, 6_400_000_000)
    assert all(45e6 < high - low < 55e6 for low, high in zip(points, points[1:], strict=False))
    assert sum(hz % 100_000_000 == 0 for hz in points) == 2


def test_no_script_runs_for_long_even_if_nothing_locks(synth, board, monkeypatch):
    board.synth.stuck_unlocked = True
    run, times = synth._python.run, []

    def timed(code):
        start = board.clock.now_ms
        printed = run(code)
        times.append(board.clock.now_ms - start)
        return printed

    monkeypatch.setattr(synth._python, "run", timed)
    selftest.run(synth)
    assert max(times) < 3000  # the computer waits 5 s


@pytest.mark.parametrize("freq_hz", [12_500_000, 2_453_000_001, 6_400_000_000])
def test_it_returns_to_any_earlier_frequency_and_power(synth, board, freq_hz):
    synth.tune(freq_hz)
    synth.set_power(20)
    state = selftest.run(synth).state
    assert (state.freq_hz, state.power, state.output_a) == (freq_hz, 20, True)
    assert board.synth.rf_out_hz("A") == pytest.approx(freq_hz, abs=0.01)


@pytest.mark.parametrize("ports", [[], ["B"], ["A", "B"]])
def test_only_outputs_that_were_on_come_back(synth, board, ports, tuned_with_rf):
    synth.set_output(False)
    if ports:
        board.globals["pll"].set_output_port(ports)
    state = selftest.run(synth).state
    assert (state.output_a, state.output_b) == ("A" in ports, "B" in ports)
    assert tuned_with_rf == []


def test_a_stuck_register_is_named(synth, board):
    board.synth.stuck_low[37] = 0x0200
    synth.tune(BOOT_HZ)
    report = selftest.run(synth)
    assert "registers" in failed(report)
    assert "R37" in detail(report, "registers")


@pytest.fixture
def crystek(board, monkeypatch):
    """A board whose reference has no I2C and cannot be switched off."""
    board.si570.silent = True
    selected = board.globals["pins"].REF_CLK_SEL
    monkeypatch.setattr(board, "reference_hz", lambda: (
        100_000_000 if board.rf_powered() and selected.value() else 0))
    return board


def test_a_board_without_an_si570_is_not_failed_for_it(synth, crystek):
    report = selftest.run(synth)
    assert failed(report) == {"reference", "loss of lock"}
    assert report.verdict is Verdict.INCONCLUSIVE
    assert "Crystek" in detail(report, "reference")
    assert "cannot be switched off" in detail(report, "loss of lock")
    assert report.hint is None
    assert crystek.synth.rf_out_hz("A") == BOOT_HZ


def test_other_faults_still_fail_without_an_si570(synth, crystek):
    crystek.synth.dead_vco_hz.add(selftest.POINTS_HZ[20])
    report = selftest.run(synth)
    assert verdicts(report)["lock range"] is Verdict.FAIL
    assert report.verdict is Verdict.FAIL


def test_no_si570_and_no_lock_is_a_fault(synth, board, monkeypatch):
    board.si570.silent = True
    board.synth.stuck_muxout = 1  # which is not lock
    monkeypatch.setattr(board, "reference_hz", lambda: 0)
    synth.tune(BOOT_HZ)
    report = selftest.run(synth)
    assert verdicts(report)["reference"] is Verdict.FAIL
    assert "nothing locks" in detail(report, "reference")
    assert not report.state.output_a


def test_a_missing_clock_is_named(synth, board, monkeypatch):
    monkeypatch.setattr(board, "reference_hz", lambda: 0)
    synth.tune(BOOT_HZ)
    report = selftest.run(synth)
    assert verdicts(report) == {
        "registers": Verdict.PASS, "reference": Verdict.PASS, "lock range": Verdict.FAIL,
        "lock time": Verdict.INCONCLUSIVE, "VCO calibration": Verdict.FAIL,
        "loss of lock": Verdict.INCONCLUSIVE,
    }
    assert "TP1" in report.hint
    assert "C16" in report.hint
    assert not report.state.output_a


def test_no_lock_with_a_working_calibration_does_not_blame_the_clock(synth, board):
    board.synth.stuck_unlocked = True
    report = selftest.run(synth)
    assert verdicts(report)["lock range"] is Verdict.FAIL
    assert report.hint is None
    assert board.synth.field(44, 7, 6) == OUTPUTS_OFF


def test_a_frequency_that_does_not_lock_is_listed(synth, board):
    dead = selftest.POINTS_HZ[20]
    board.synth.dead_vco_hz.add(dead)
    report = selftest.run(synth)
    assert failed(report) == {"lock range"}
    assert "64 of 65" in detail(report, "lock range")
    assert f"{dead / 1e6:.0f}" in detail(report, "lock range")


def test_a_lock_pin_that_is_always_high_is_caught(synth, board):
    board.synth.stuck_muxout = 1
    report = selftest.run(synth)
    assert failed(report) == {"loss of lock"}
    board.synth.dead_vco_hz.add(selftest.POINTS_HZ[20])
    report = selftest.run(synth)
    assert failed(report) == {"lock range", "loss of lock"}
    assert "disagree" in detail(report, "lock range")


@pytest.mark.parametrize("dead", ["everything", "the clock", "5.8 GHz"])
def test_rf_does_not_return_on_the_word_of_a_stuck_lock_pin(synth, board, monkeypatch, dead):
    board.synth.stuck_muxout = 1
    if dead == "everything":
        board.synth.stuck_unlocked = True
    elif dead == "the clock":
        monkeypatch.setattr(board, "reference_hz", lambda: 0)
    else:
        board.synth.dead_vco_hz.add(BOOT_HZ)
    report = selftest.run(synth)
    assert board.synth.field(44, 7, 6) == OUTPUTS_OFF
    assert not report.state.locked
    assert not report.state.output_a
    assert report.verdict is Verdict.FAIL


def test_slow_locking_is_marginal(synth, board):
    board.synth.lock_time_ms = 60
    report = selftest.run(synth)
    assert verdicts(report)["lock time"] is Verdict.WARN
    assert failed(report) == {"lock time"}


@pytest.mark.parametrize("band", [0, 183])
def test_a_band_at_the_end_of_its_range_is_marginal(synth, board, band):
    board.synth.stuck_band = band
    report = selftest.run(synth)
    assert verdicts(report)["VCO calibration"] is Verdict.WARN
    assert report.verdict is Verdict.WARN


def test_a_core_that_never_changes_fails(synth, board, monkeypatch):
    monkeypatch.setattr(board.synth, "vco_core", lambda: 3)
    assert verdicts(selftest.run(synth))["VCO calibration"] is Verdict.FAIL


@pytest.mark.parametrize("fault", ["output_a", "bus_high", "bus_dead"])
def test_nothing_is_tuned_unless_the_outputs_are_known_to_be_off(synth, board, fault):
    if fault == "output_a":
        board.synth.stuck_low[44] = 1 << 6
    elif fault == "bus_dead":
        board.synth.corrupt_reads = True
    else:  # Reads as if both outputs were off.
        board.synth.read = lambda _register: 0xFFFF
    vco_hz = board.synth.vco_hz()
    report = selftest.run(synth)
    assert verdicts(report) == {"outputs off": Verdict.FAIL}
    assert report.state is None
    assert board.synth.vco_hz() == vco_hz


def test_an_external_reference_is_left_alone(synth, board, monkeypatch):
    monkeypatch.setattr(board, "reference_hz", lambda: 100_000_000)
    board.globals["pins"].REF_CLK_SEL.value(0)
    report = selftest.run(synth)
    assert verdicts(report)["loss of lock"] is Verdict.INCONCLUSIVE
    assert "J3" in detail(report, "loss of lock")
    assert board.globals["pins"].REF_CLK_SEL.value() == 0


def test_the_si570_does_not_matter_with_an_external_reference(synth, board, monkeypatch):
    monkeypatch.setattr(board, "reference_hz", lambda: 100_000_000)
    board.globals["pins"].REF_CLK_SEL.value(0)
    board.si570.silent = True
    assert selftest.run(synth).verdict is Verdict.INCONCLUSIVE


def test_a_missing_external_reference_points_to_its_connector(synth, board):
    board.globals["pins"].REF_CLK_SEL.value(0)
    synth.tune(BOOT_HZ)
    hint = selftest.run(synth).hint
    assert "J3" in hint
    assert "TP1" not in hint


def test_failing_to_return_is_a_failure(synth, board, monkeypatch):
    synth.tune(5_812_345_678)
    board.synth.dead_vco_hz.add(5_812_345_678)
    report = selftest.run(synth)
    assert failed(report) == {"return"}
    assert not report.state.output_a


def test_it_refuses_while_a_chirp_runs(synth, board):
    synth.chirp(ChirpRequest(BOOT_HZ, 10_000_000, 1e-3))
    before = dict(board.synth.registers)
    with pytest.raises(BoardError, match="synth freq"):
        selftest.run(synth)
    assert board.synth.registers == before


def test_it_refuses_without_power(synth, board):
    board.globals["rf_off"]()
    with pytest.raises(BoardError, match="off"):
        selftest.run(synth)
    assert board.backfed == set()


SCRIPTS = 13  # power, outputs off, registers, reference, seven of points, loss, return


def run_until(port, monkeypatch, scripts):
    """Run the self-test on a board that stops answering after so many scripts."""
    execute, count = port._execute, 0

    def limited():
        nonlocal count
        count += 1
        execute()
        port.silent = count >= scripts
        if port.silent:
            port.outgoing.clear()

    monkeypatch.setattr(port, "_execute", limited)
    monkeypatch.setattr("radar_synth.synth.micropython.RUN_TIMEOUT_S", 0.05)
    monkeypatch.setattr("radar_synth.synth.micropython.PROMPT_TIMEOUT_S", 0.05)
    with MicroPython(port) as python:
        return selftest.run(Synth(python))


@pytest.mark.parametrize("scripts", range(3, SCRIPTS))
def test_rf_stays_off_if_the_board_stops_answering(port, board, monkeypatch, scripts):
    with pytest.raises(BoardError, match="outputs were left off"):
        run_until(port, monkeypatch, scripts)
    assert board.synth.field(44, 7, 6) == OUTPUTS_OFF


@pytest.mark.parametrize("scripts", [2, SCRIPTS])
def test_it_does_not_guess_about_rf_when_it_cannot_know(port, monkeypatch, scripts):
    with pytest.raises(BoardError, match="RF may be on.*synth status"):
        run_until(port, monkeypatch, scripts)


def test_the_reference_comes_back_after_an_error(synth, board, monkeypatch):
    driver = board.globals["pll"]
    is_locked = driver.is_locked

    def broken():
        if not board.globals["pins"].REF_CLK_EN.value():
            raise OSError("SPI")
        return is_locked()

    monkeypatch.setattr(driver, "is_locked", broken)
    with pytest.raises(BoardError, match="outputs were left off"):
        selftest.run(synth)
    assert board.reference_hz() == 100_000_000


# --- command line ------------------------------------------------------------------------------


def test_the_command_prints_each_check(attached, board, capsys):
    assert cli.main(["synth", "selftest"]) == 0
    shown = capsys.readouterr().out
    assert all(name in shown for name in NAMES)
    assert "Not tested: output power" in shown
    assert shown.splitlines()[-1].startswith("PASS: back at 5800.000000 MHz")


def test_the_command_as_json(attached, capsys):
    assert cli.main(["synth", "selftest", "--json"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["verdict"] == "PASS"
    assert len(result["points"]) == 65
    assert result["points"][0]["freq_hz"] == 3_200_000_000
    assert result["state"]["output_a"] is True


@pytest.mark.parametrize(
    ("change", "code"),
    [("stuck_unlocked", 1), ("lock_time_ms", 3), ("corrupt_reads", 1)],
)
def test_exit_codes(attached, board, change, code):
    setattr(board.synth, change, 60 if change == "lock_time_ms" else True)
    assert cli.main(["synth", "selftest"]) == code


def test_the_exit_code_without_an_si570(attached, crystek, capsys):
    assert cli.main(["synth", "selftest"]) == 3
    assert capsys.readouterr().out.splitlines()[-1].startswith("INCONCLUSIVE: back at 5800")


def test_it_could_not_run_while_chirping(attached, capsys):
    cli.main(["synth", "chirp", "5.8G", "--bandwidth", "10M", "--time", "1ms", "--no-view"])
    assert cli.main(["synth", "selftest"]) == 2
    assert "synth freq" in capsys.readouterr().err


def test_ctrl_c_says_to_check_rf(attached, monkeypatch, capsys):
    def interrupted(_synth):
        raise KeyboardInterrupt

    monkeypatch.setattr(selftest, "run", interrupted)
    with pytest.raises(KeyboardInterrupt):
        cli.main(["synth", "selftest"])
    shown = capsys.readouterr().err
    assert "RF may be on" in shown
    assert "synth status" in shown


def test_it_can_be_tried_without_a_board(capsys):
    assert cli.main(["synth", "selftest", "--sim"]) == 0
    assert "65 of 65" in capsys.readouterr().out
