import numpy as np
import pytest

from radar_synth.analysis import measure
from radar_synth.analysis.measure import Verdict
from radar_synth.radio.b200 import B200, lo_offset_for
from radar_synth.radio.base import Capture, TuneError
from radar_synth.radio.sim import SimReceiver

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


# Seen on a real Pluto with the synth at 5800.0155 MHz: a mirror image, a copy folded by the
# 16 MS/s sample rate, and the mirror image of a folded copy.
@pytest.mark.parametrize(
    ("start", "copy"), [(5.6e9, 5_798_384_500), (5.77e9, 5_784_015_500), (5.77e9, 5_802_384_500)]
)
def test_scan_recognises_the_receivers_copies_of_the_synth(start, copy):
    carrier = 5.8e9 + 15.5e3

    class CopyingReceiver(SimReceiver):
        def capture(self, freq, rate, seconds, gain, lo_shift=0):
            t = np.arange(int(seconds * rate)) / rate
            rng = np.random.default_rng(0)
            iq = 1e-5 * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))
            for line, amplitude in ((carrier, 0.1), (copy, 0.0035)):
                if abs(line - freq) < 0.4 * rate:
                    iq = iq + amplitude * np.exp(2j * np.pi * (line - freq) * t)
            return Capture(
                iq.astype(np.complex64), rate, freq, 4e6, gain, "pluto", raw_rate=16e6
            )

    found = measure.scan(CopyingReceiver(), start, start + 60e6 if start > 5.7e9 else 6e9)
    assert {round(s.freq_hz, -3): s.own_copy for s in found} == {
        round(carrier, -3): False,
        round(copy, -3): True,
    }


def test_a_real_spur_is_not_mistaken_for_a_copy():
    synth = measure.Signal(5.8e9, -20, 80, False, lo_hz=5.8024e9, raw_rate=16e6)
    spur = measure.Signal(5.79e9, -50, 50, False, lo_hz=5.7992e9, raw_rate=16e6)
    assert not measure.is_own_copy(spur, [synth, spur])
