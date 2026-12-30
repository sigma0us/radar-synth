import pytest

from synthscope import measure
from synthscope.b200 import B200, lo_offset_for
from synthscope.measure import Verdict
from synthscope.radio import TuneError
from synthscope.sim import SimReceiver

F0 = 5.8e9


def results(report):
    return {c.name: c.verdict for c in report.checks}


def test_locked_synth_passes():
    report = measure.check(SimReceiver("locked"), F0)
    assert report.verdict is Verdict.PASS, report.checks


def test_drifting_vco_fails():
    report = measure.check(SimReceiver("unlocked"), F0)
    assert report.verdict is Verdict.FAIL
    assert results(report)["drift"] is Verdict.FAIL


def test_no_signal_fails_on_presence():
    report = measure.check(SimReceiver("absent"), F0, scan_span=40e6)
    assert report.verdict is Verdict.FAIL
    assert results(report) == {"carrier": Verdict.FAIL}
    assert report.found_hz is None


def test_carrier_at_the_wrong_frequency_is_located():
    report = measure.check(SimReceiver("wrong"), F0, scan_span=120e6)
    assert report.verdict is Verdict.FAIL
    assert report.found_hz == pytest.approx(F0 - 37e6, rel=1e-4)


def test_receiver_spur_is_not_accepted_as_the_synth():
    report = measure.check(SimReceiver("sdr-spur"), F0)
    assert results(report)["retune"] is Verdict.FAIL


def test_clipping_is_inconclusive_not_a_pass():
    report = measure.check(SimReceiver("locked", level_dbfs=6), F0, gain=0)
    assert report.verdict is Verdict.INCONCLUSIVE


def test_auto_gain_lands_in_range():
    gain = measure.auto_gain(SimReceiver("locked", level_dbfs=-45), F0)
    assert -20 <= -45 + gain <= -10


def test_steps_follow_with_one_common_ppm_error():
    rx = SimReceiver("locked", ppm=-31)
    report = measure.steps(rx, [5.79e9, 5.8e9, 5.81e9], rx.command)
    assert report.verdict is Verdict.PASS
    assert report.ppm == pytest.approx(-31, abs=0.05)


def test_steps_fail_when_the_synth_ignores_commands():
    rx = SimReceiver("locked")
    report = measure.steps(rx, [5.7997e9, 5.8e9, 5.8003e9], lambda hz: None)
    assert report.verdict is Verdict.FAIL


def test_steps_need_two_distinct_frequencies():
    with pytest.raises(ValueError):
        measure.steps(SimReceiver("locked"), [5.8e9, 5.8e9], lambda hz: None)


@pytest.mark.parametrize("freq", [75e6, 1e9, 5.8e9, 5.999e9])
def test_lo_stays_in_tuning_range_and_out_of_band(freq):
    offset = lo_offset_for(B200, freq, 2e6)
    assert 70e6 <= freq + offset <= 6e9
    assert abs(offset) > 1e6


@pytest.mark.parametrize("freq", [10e6, 6.4e9])
def test_out_of_range_frequency_is_refused(freq):
    with pytest.raises(TuneError):
        lo_offset_for(B200, freq, 2e6)


def test_fit_ppm_recovers_a_common_error():
    commanded = (2353e6, 2453e6, 2553e6)
    ppm, residual = measure.fit_ppm([(hz, hz * (1 + 12e-6)) for hz in commanded])
    assert ppm == pytest.approx(12, abs=1e-3)
    assert residual < 1


def test_fit_ppm_reports_the_worst_residual():
    _, residual = measure.fit_ppm([(2353e6, 2353e6), (2453e6, 2453e6 + 9e3), (2553e6, 2553e6)])
    assert 5e3 < residual < 9e3
