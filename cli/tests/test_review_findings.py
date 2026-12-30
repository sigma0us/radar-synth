"""Ways the tool once gave, or could give, a wrong verdict."""

import numpy as np
import pytest

from radar_synth import cli
from radar_synth.analysis import measure
from radar_synth.analysis.measure import Verdict
from radar_synth.radio.base import Capture
from radar_synth.radio.sim import SimReceiver

F0 = 5.8e9
RATE = 2e6
STEPS = [5.79e9, 5.8e9, 5.81e9]


def capture(iq):
    return Capture(np.asarray(iq, np.complex64), RATE, F0, 0.0, 0.0, "pluto")


def verdicts(report):
    return {c.name: c.verdict for c in report.checks}


def test_steps_reject_a_spur_that_follows_the_receiver_lo():
    report = measure.steps(SimReceiver("sdr-spur"), STEPS, lambda hz: None)
    assert report.verdict is Verdict.FAIL


def test_steps_too_close_to_expose_a_stuck_synth_are_refused():
    with pytest.raises(ValueError, match="apart"):
        measure.steps(SimReceiver("locked"), [5.8e9, 5.8e9 + 1e3], lambda hz: None)


def test_clipped_steps_are_inconclusive():
    rx = SimReceiver("locked", level_dbfs=6)
    assert measure.steps(rx, STEPS, rx.command, gain=0).verdict is Verdict.INCONCLUSIVE


def test_a_hunting_loop_fails():
    t = np.arange(int(2 * RATE)) / RATE
    noise = np.random.default_rng(0).standard_normal((2, len(t)))
    iq = 0.2 * np.exp(1j * np.sin(2 * np.pi * 20e3 * t)) + 1e-4 * (noise[0] + 1j * noise[1])
    assert verdicts(measure.assess(capture(iq), F0))["phase jitter"] is Verdict.FAIL


def test_a_signal_too_weak_for_phase_noise_is_inconclusive():
    n = int(2 * RATE)
    noise = np.random.default_rng(0).standard_normal((2, n))
    iq = 0.01 * np.exp(2j * np.pi * 1e5 * np.arange(n) / RATE) + 4e-3 * (noise[0] + 1j * noise[1])
    result = verdicts(measure.assess(capture(iq), F0))
    assert result["carrier"] is Verdict.PASS
    assert result["close-in noise"] is Verdict.INCONCLUSIVE


def test_dead_receiver_is_inconclusive():
    report = measure.assess(capture(np.zeros(int(RATE))), F0)
    assert report.verdict is Verdict.INCONCLUSIVE


def test_a_clip_before_filtering_is_reported():
    iq = 0.01 * np.ones(int(RATE))
    cap = Capture(iq.astype(np.complex64), RATE, F0, 0.0, 0.0, "pluto", raw_peak_dbfs=0.0)
    assert measure.assess(cap, F0).verdict is Verdict.INCONCLUSIVE


def test_a_recording_alone_cannot_pass(tmp_path):
    base = str(tmp_path / "c")
    cli.main(["measure", "capture", "5.8G", "--sim", "sdr-spur", "--seconds", "0.5", "-o", base])
    assert cli.main(["measure", "analyze", base]) == 3


@pytest.mark.parametrize("error", [RuntimeError("unplugged"), EOFError()])
def test_driver_and_prompt_errors_are_not_reported_as_a_failed_synth(monkeypatch, error):
    def broken(*args, **kwargs):
        raise error

    monkeypatch.setattr(SimReceiver, "capture", broken)
    assert cli.main(["measure", "check", "5.8G", "--sim", "locked"]) == 2


@pytest.mark.parametrize("text", ["nan", "inf"])
def test_non_finite_attenuation_is_refused(text):
    with pytest.raises(SystemExit):
        cli.main(["measure", "check", "5.8G", "--atten", text])


def test_scan_reports_only_the_requested_range_and_once():
    rx = SimReceiver("locked", ppm=0)
    assert measure.scan(rx, 5.790e9, 5.798e9, 20) == []
    for start in np.linspace(5.79e9, 5.7999e9, 12):
        assert len(measure.scan(rx, start, 5.803e9, 20)) == 1


@pytest.mark.parametrize("steps", [[5.7e9, 5.8e9, 5.9e9], [5.75e9, 5.85e9 + 20e3]])
def test_steps_that_reference_spurs_could_satisfy_are_refused(steps):
    """A synth stuck on one step passed on the real board: its spurs lie on the others."""
    with pytest.raises(ValueError, match="100 MHz"):
        measure.steps(SimReceiver("locked"), steps, lambda hz: None)


def test_one_step_off_the_reference_grid_is_enough():
    rx = SimReceiver("locked")
    assert measure.steps(rx, [5.7e9, 5.8e9, 5.87e9], rx.command).verdict is Verdict.PASS
