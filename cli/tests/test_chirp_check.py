"""Verdicts on a chirp, from a simulated synth that can be made to misbehave."""

from dataclasses import replace

import numpy as np
import pytest

from radar_synth.analysis import chirp_check
from radar_synth.analysis.measure import Verdict
from radar_synth.radio import sim
from radar_synth.radio.base import B200, RadioError
from radar_synth.radio.sim import SimReceiver
from radar_synth.synth.chirp import Chirp, ChirpRequest, plan_chirp

START = 5_800_000_000
FAST, SLOW = 100e-6, 1.12e-3
IDEAL = sim.chirp_offset


def chirp(bandwidth=10_000_000, time_s=SLOW, triangle=False, start=START):
    wide = bandwidth > 10_000_000
    return plan_chirp(ChirpRequest(start, bandwidth, time_s, False, triangle, wide)).chirp


def judge(asked, made=None, mode="locked", average=16, **options):
    """Judge what the synth makes against what it was asked for."""
    rx = SimReceiver(mode, **options)
    rx.command(made or asked)
    return chirp_check.run(rx, asked, average=average)


def verdicts(report):
    return {check.name: check.verdict for check in report.checks}


def failed(report):
    return {name for name, verdict in verdicts(report).items() if verdict is not Verdict.PASS}


def bend(monkeypatch, change):
    """Add a frequency error, as a share of the bandwidth, that depends on the place in a leg."""
    def bent(made, t):
        place = np.mod(t, made.time_s) / made.time_s
        return IDEAL(made, t) + change(place, made) * (made.stop_hz - made.start_hz)
    monkeypatch.setattr(sim, "chirp_offset", bent)


@pytest.mark.parametrize("bandwidth", [1_000_000, 5_000_000, 10_000_000])
@pytest.mark.parametrize("time_s", [FAST, SLOW])
@pytest.mark.parametrize("triangle", [False, True])
def test_a_good_chirp_passes(bandwidth, time_s, triangle):
    report = judge(chirp(bandwidth, time_s, triangle))
    names = ["level", "start", "sweep time", "rate", "straightness"]
    assert list(verdicts(report)) == [*names, "settling"]
    assert failed(report) == set()
    assert report.verdict is Verdict.PASS


def test_the_readings_describe_the_sweep():
    report = judge(chirp())
    readings = report.readings
    assert readings["period_s"] == pytest.approx(report.chirp.time_s, rel=1e-4)
    assert readings["dip_hz"] == pytest.approx(2.4e6, rel=0.2)
    assert readings["level_varies_db"] < 1
    assert readings["averaged"] == 16
    assert len(report.error[0]) == len(report.error[1]) > 100
    assert len(report.level[0]) == len(report.level[1]) > 100


@pytest.mark.parametrize("time_s", [FAST, SLOW])
@pytest.mark.parametrize("triangle", [False, True])
@pytest.mark.parametrize(("size", "worst"), [(0.01, Verdict.WARN), (0.03, Verdict.FAIL)])
def test_a_bent_sweep_does_not_pass(monkeypatch, time_s, triangle, size, worst):
    bend(monkeypatch, lambda place, _made: size * 4 * place * (1 - place))
    report = judge(chirp(time_s=time_s, triangle=triangle))
    found = verdicts(report)
    assert max(found["straightness"], found["rate"], key=list(Verdict).index) is worst


@pytest.mark.parametrize("triangle", [False, True])
def test_a_short_glitch_in_every_sweep_does_not_pass(monkeypatch, triangle):
    bend(monkeypatch, lambda place, _made: 0.01 * np.exp(-(((place - 0.6) / 0.02) ** 2)))
    assert failed(judge(chirp(triangle=triangle))) == {"straightness"}


@pytest.mark.parametrize("place_of_fault", [0.1, 0.2, 0.28])
@pytest.mark.parametrize("triangle", [False, True])
def test_a_fault_before_the_fitted_part_does_not_pass(monkeypatch, triangle, place_of_fault):
    bend(monkeypatch, lambda place, _made:
         0.2 * np.exp(-(((place - place_of_fault) / 0.02) ** 2)))
    assert verdicts(judge(chirp(triangle=triangle)))["settling"] is Verdict.FAIL


@pytest.mark.parametrize("leg", [0, 1])
def test_a_triangle_that_waits_at_a_turn_fails(monkeypatch, leg):
    def waits(made, t):
        phase = np.mod(t, 2 * made.time_s)
        hold = (phase // made.time_s == leg) & (np.mod(phase, made.time_s) < 0.34 * made.time_s)
        return np.where(hold, leg * (made.stop_hz - made.start_hz), IDEAL(made, t))
    monkeypatch.setattr(sim, "chirp_offset", waits)
    assert judge(chirp(triangle=True)).verdict is Verdict.FAIL


@pytest.mark.parametrize(("decay_s", "verdict"), [(11e-6, Verdict.WARN), (17e-6, Verdict.FAIL)])
def test_slow_settling_is_caught(monkeypatch, decay_s, verdict):
    bend(monkeypatch, lambda place, made: 0.15 * np.exp(-place * made.time_s / decay_s))
    report = judge(chirp())
    assert failed(report) == {"settling"}
    assert verdicts(report)["settling"] is verdict


@pytest.mark.parametrize(("error", "verdict"), [(0.01, Verdict.WARN), (-0.03, Verdict.FAIL)])
def test_a_wrong_rate_is_caught(error, verdict):
    asked = chirp()
    stop = asked.start_hz + (asked.stop_hz - asked.start_hz) * (1 + error)
    report = judge(asked, replace(asked, stop_hz=stop))
    assert failed(report) == {"rate"}
    assert verdicts(report)["rate"] is verdict


@pytest.mark.parametrize(("ppm", "ok"), [(-80, True), (95, False)])
def test_the_start_must_be_within_the_reference_limits(ppm, ok):
    assert (failed(judge(chirp(), ppm=ppm)) == set()) == ok


@pytest.mark.parametrize("triangle", [False, True])
@pytest.mark.parametrize("error", [0.005, 0.012, 0.02, -0.02, 0.05, 0.3])
def test_a_wrong_sweep_time_is_the_synths_fault(triangle, error):
    asked = chirp(triangle=triangle)
    report = judge(asked, replace(asked, time_s=asked.time_s * (1 + error)))
    assert verdicts(report)["sweep time"] is Verdict.FAIL
    assert report.verdict is Verdict.FAIL


class Lossy(SimReceiver):
    """Loses samples in some captures."""

    def __init__(self, bad, at=0.1, lost_s=50e-6):
        super().__init__()
        self.bad, self.bursts, self.at, self.lost_s = bad, 0, at, lost_s

    def burst(self, *args):
        cap = super().burst(*args)
        self.bursts += 1
        if self.bursts > self.bad:
            return cap
        first = round(len(cap.iq) * self.at)
        lost = slice(first, first + round(self.lost_s * cap.rate))
        return replace(cap, iq=np.delete(cap.iq, lost))


@pytest.mark.parametrize("triangle", [False, True])
@pytest.mark.parametrize("average", [1, 16, 64])
@pytest.mark.parametrize("at", [0.1, 0.5, 0.8])
@pytest.mark.parametrize("lost_s", [40e-6, 100e-6])
def test_lost_samples_are_not_the_synths_fault(triangle, average, at, lost_s):
    rx = Lossy(99, at, lost_s)
    rx.command(chirp(triangle=triangle))
    with pytest.raises(RadioError, match="unevenly"):
        chirp_check.run(rx, chirp(triangle=triangle), gain=20, average=average)
    assert rx.bursts == 3


@pytest.mark.parametrize("at", [0.1, 0.5])
def test_a_spoilt_capture_is_taken_again(at):
    rx = Lossy(2, at, 40e-6)
    rx.command(chirp())
    assert chirp_check.run(rx, chirp(), gain=20, average=16).verdict is Verdict.PASS


def test_a_steady_tone_fails():
    rx = SimReceiver()
    rx.command(START + 5e6)
    report = chirp_check.run(rx, chirp())
    assert report.verdict is Verdict.FAIL
    assert "steady" in report.checks[-1].detail


@pytest.mark.parametrize("bandwidth", [10_000_000, 30_000_000])
@pytest.mark.parametrize("mode", ["absent", "wrong"])
def test_a_missing_chirp_fails(mode, bandwidth):
    report = judge(chirp(bandwidth), mode=mode)
    assert verdicts(report) == {"level": Verdict.PASS, "sweep": Verdict.FAIL}
    assert report.error is None


@pytest.mark.parametrize("bandwidth", [10_000_000, 30_000_000])
def test_a_clipped_capture_is_not_judged(bandwidth):
    report = judge(chirp(bandwidth), level_dbfs=3)
    assert verdicts(report) == {"level": Verdict.INCONCLUSIVE}
    assert "attenuation" in report.checks[0].detail


# --- sweeps joined from several captures -------------------------------------------------------


@pytest.mark.parametrize("triangle", [False, True])
def test_a_wide_sweep_is_never_passed_outright(triangle):
    report = judge(chirp(30_000_000, triangle=triangle))
    assert verdicts(report) == {
        "level": Verdict.PASS, "reach": Verdict.PASS, "sweep time": Verdict.PASS,
        "rate": Verdict.PASS, "line": Verdict.INCONCLUSIVE,
    }
    assert report.verdict is Verdict.INCONCLUSIVE
    assert report.error is None
    assert len(report.level[0]) == len(report.level[1]) > 0


def test_a_sweep_with_pauses_has_no_verdict_on_its_time():
    report = judge(chirp(100_000_000, triangle=True, start=5_790_000_000))
    assert "sweep time" not in verdicts(report)
    assert report.readings["pauses_s"] > 50e-6


def test_a_wide_sweep_that_stops_short_fails():
    asked = chirp(30_000_000, triangle=True)
    class Stuck(SimReceiver):
        def burst(self, freq, *args):
            self.mode = "locked" if freq < asked.start_hz + 21e6 else "absent"
            return super().burst(freq, *args)

    rx = Stuck()
    rx.command(asked)
    report = chirp_check.run(rx, asked)
    assert verdicts(report)["reach"] is Verdict.FAIL
    assert report.verdict is Verdict.FAIL


def test_automatic_gain_comes_down_for_a_stronger_slice():
    asked = chirp(30_000_000)

    class Sloping(SimReceiver):
        def burst(self, freq, *args):
            self.level_dbfs = -33 if freq < asked.start_hz + 15e6 else -22
            return super().burst(freq, *args)

    rx = Sloping()
    rx.command(asked)
    report = chirp_check.run(rx, asked)
    assert failed(report) == {"line"}
    clipped = chirp_check.run(rx, asked, gain=20)
    assert verdicts(clipped) == {"level": Verdict.INCONCLUSIVE}


@pytest.mark.parametrize(
    ("start", "bandwidth", "time_s"),
    [(3_700_000_000, 65_000_000, 100e-6), (5_700_000_000, 80_000_000, 100e-6),
     (5_700_000_000, 100_000_000, 120e-6), (5_700_000_000, 150_000_000, 150e-6),
     (4_000_000_000, 200_000_000, 200e-6)],
)
def test_a_sweep_too_fast_to_join_is_not_blamed_on_the_synth(start, bandwidth, time_s):
    report = judge(chirp(bandwidth, time_s, start=start))
    assert report.verdict is Verdict.INCONCLUSIVE


# --- signals too weak for the gain -------------------------------------------------------------


@pytest.mark.parametrize(
    ("bandwidth", "time_s", "level", "average"),
    [(1_000_000, 100e-6, -55, 1), (1_000_000, 1e-3, -60, 64), (100_000, 100e-6, -45, 64),
     (30_000_000, 1e-3, -80, 16)],
)
def test_a_good_chirp_too_weak_for_the_chosen_gain_does_not_fail(bandwidth, time_s, level, average):
    rx = SimReceiver(level_dbfs=level)
    asked = chirp(bandwidth, time_s)
    rx.command(asked)
    report = chirp_check.run(rx, asked, gain=0, average=average)
    assert report.verdict is Verdict.INCONCLUSIVE
    assert "--gain" in report.checks[0].detail
    assert Verdict.FAIL not in verdicts(chirp_check.run(rx, asked, average=average)).values()


# --- what cannot be judged at all --------------------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "spec", "words"),
    [
        (chirp(1_000_000, start=5_999_500_000), sim.PLUTO, "6000 MHz"),
        (Chirp(5.8e9, 5.8e9 + 20e3, 100e-6, False), sim.PLUTO, "narrow"),
        (chirp(10_000_000), B200, "3.8 MHz"),
        (Chirp(5e7, 5.01e7, 1e-3, False), sim.PLUTO, "range"),
    ],
)
def test_a_chirp_beyond_the_radio_is_refused(asked, spec, words):
    with pytest.raises(ValueError, match=words):
        chirp_check.run(SimReceiver(spec=spec), asked)


def test_a_sweep_that_ends_at_the_radios_limit_is_accepted():
    assert judge(chirp(10_000_000, 1e-3, start=5_990_000_000)).verdict is Verdict.PASS


@pytest.mark.parametrize("time_s", [100e-6, 300e-6])
@pytest.mark.parametrize("triangle", [False, True])
def test_the_narrowest_chirp_can_still_pass(time_s, triangle):
    assert failed(judge(chirp(100_000, time_s, triangle), average=64)) == set()
