import json
import time

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from radar_synth.analysis import dsp, measure
from radar_synth.radio.base import RadioError
from radar_synth.radio.sim import SimReceiver
from radar_synth.view import frames
from radar_synth.view.engine import Engine
from radar_synth.view.live import read_carrier
from radar_synth.view.schema import ViewSettings, parse_command

FREQ = 5.8e9


class Recorder:
    """Stands in for the hub."""

    def __init__(self):
        self.messages = []
        self.has_viewers = True

    def publish(self, kind, payload):
        json.dumps(payload, allow_nan=False)  # every message must be valid JSON
        self.messages.append((kind, payload))

    def last(self, kind):
        return next((p for k, p in reversed(self.messages) if k == kind), None)

    def wait(self, kind, wanted=lambda p: True, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            found = self.last(kind)
            if found is not None and wanted(found):
                return found
            time.sleep(0.01)
        raise AssertionError(f"no {kind} message; last was {self.last(kind)}")


@pytest.fixture
def running():
    engines = []

    def start(rx=None, **options):
        rx = rx or SimReceiver("locked")
        hub = Recorder()
        tune = rx.command if isinstance(rx, SimReceiver) else None
        engine = Engine(lambda: rx, hub, ViewSettings(centre_hz=FREQ), tune=tune, **options)
        engine.start()
        engines.append(engine)
        return engine, hub

    yield start
    for engine in engines:
        engine.stop()


def command(**fields):
    return parse_command(json.dumps(fields))


def capture(mode="locked", rate=2e6, **options):
    rx = SimReceiver(mode, **options)
    return rx.capture(FREQ, rate, 0.05, 20)


def live_frame(cap, settings):
    reading = read_carrier(cap, settings.centre_hz)
    return frames.live_frame(cap, settings, reading, settings.centre_hz)


@given(st.integers(1, 5000), st.integers(1, 2000))
def test_reducing_a_trace_never_hides_its_peak(count, limit):
    level = np.random.default_rng(count).normal(size=count)
    start, step, reduced = frames.reduce_peaks(np.arange(count, dtype=float), level, limit)
    assert len(reduced) <= limit
    assert reduced.max() == level.max()
    peak_at = start + step * int(np.argmax(reduced))
    assert abs(peak_at - np.argmax(level)) <= step / 2


@pytest.mark.parametrize("span", [100e3, 400e3, 1.6e6, 3.2e6, 6.4e6])
def test_live_frame_measures_the_carrier(span):
    settings = ViewSettings(centre_hz=FREQ, span_hz=span)
    frame = live_frame(capture(rate=frames.rate_for(span), ppm=5), settings)
    assert frame["carrier"]["ppm"] == pytest.approx(5, abs=0.01)
    assert frame["carrier"]["level_dbfs"] == pytest.approx(-15, abs=0.5)
    trace = frame["trace"]
    assert abs(trace["start_hz"]) <= span / 2
    assert abs(trace["start_hz"] + trace["step_hz"] * (len(trace["db"]) - 2)) <= span / 2
    assert max(trace["db"]) == pytest.approx(-15, abs=1)


def test_live_frame_without_a_signal_has_no_carrier_or_phase_noise():
    frame = live_frame(capture("absent"), ViewSettings(centre_hz=FREQ))
    assert frame["carrier"] is None
    assert frame["phase_noise"] is None
    assert frame["spurs"] == []


def test_resolution_bandwidth_is_what_it_says():
    rng = np.random.default_rng(0)
    noise = rng.standard_normal(400_000) + 1j * rng.standard_normal(400_000)
    for rbw in (200, 1000, 5000):
        _, level = dsp.spectrum(noise, 2e6, rbw / dsp.WINDOW_ENBW_BINS)
        assert np.mean(10 ** (level / 10)) == pytest.approx(2 * rbw / 2e6, rel=0.05)


@pytest.mark.parametrize(
    "fields",
    [
        {"action": "explode"},
        {"action": "configure", "settings": {"centre_hz": 7e9}},
        {"action": "configure", "settings": {"centre_hz": FREQ, "span_hz": 123}},
        {"action": "configure", "settings": {"centre_hz": FREQ, "gain_db": 90}},
        {"action": "sweep", "start_hz": 5.9e9, "stop_hz": 5.8e9},
        {"action": "sweep", "start_hz": 70e6, "stop_hz": 6e9},
        {"action": "steps", "freqs_hz": [FREQ]},
        {"action": "steps", "freqs_hz": [FREQ, FREQ + 10]},
    ],
)
def test_bad_commands_are_refused(fields):
    with pytest.raises(ValidationError):
        command(**fields)


def test_engine_streams_and_follows_settings(running):
    engine, hub = running()
    hub.wait("frame", lambda f: f["carrier"] is not None)
    engine.submit(command(action="configure", settings={"centre_hz": 5.9e9, "span_hz": 400e3}))
    frame = hub.wait("frame", lambda f: f["centre_hz"] == 5.9e9)
    assert frame["span_hz"] == 400e3
    assert hub.last("state")["settings"]["centre_hz"] == 5.9e9


def test_engine_rests_when_nobody_is_watching(running):
    _, hub = running()
    hub.wait("frame")
    hub.has_viewers = False
    time.sleep(0.4)
    count = len(hub.messages)
    time.sleep(0.4)
    assert len(hub.messages) == count


@pytest.mark.parametrize(("mode", "verdict"), [("locked", "PASS"), ("unlocked", "FAIL")])
def test_check_gives_the_command_line_verdict(running, mode, verdict):
    engine, hub = running(SimReceiver(mode))
    engine.submit(command(action="check"))
    result = hub.wait("check", lambda c: c["status"] == "done")
    assert result["verdict"] == verdict
    names = [c["name"] for c in result["checks"]]
    assert {"carrier", "frequency", "drift", "close-in noise", "phase jitter"} <= set(names)
    assert all(c["limit"] for c in result["checks"])


def test_sweep_finds_the_synth(running):
    engine, hub = running()
    engine.submit(command(action="sweep", start_hz=5.75e9, stop_hz=5.85e9))
    result = hub.wait("sweep", lambda s: s["status"] == "done")
    assert result["signals"][0]["freq_hz"] == pytest.approx(FREQ, abs=100e3)
    assert result["signals"][0]["dbc"] == 0
    freqs = result["trace"]["freq_hz"]
    assert freqs == sorted(freqs)
    assert freqs[0] >= 5.75e9
    assert freqs[-1] <= 5.85e9


def test_steps_wait_for_the_user_then_pass(running):
    rx = SimReceiver("locked")
    engine, hub = running(rx)
    engine._tune = None  # behave as with a real board, which the user tunes by hand
    freqs = [5.79e9, 5.8e9, 5.81e9]
    engine.submit(command(action="steps", freqs_hz=freqs))
    for index, freq in enumerate(freqs):
        hub.wait("steps", lambda s, i=index: s["status"] == "waiting" and s["index"] == i)
        rx.command(freq)
        engine.submit(command(action="next_step"))
    result = hub.wait("steps", lambda s: s["status"] == "done")
    assert result["verdict"] == "PASS"
    assert len(result["measured"]) == 3


def test_a_waiting_job_can_be_cancelled_and_others_are_refused_meanwhile(running):
    engine, hub = running()
    engine._tune = None
    engine.submit(command(action="steps", freqs_hz=[5.79e9, 5.81e9]))
    hub.wait("steps", lambda s: s["status"] == "waiting")
    with pytest.raises(ValueError, match="running"):
        engine.submit(command(action="check"))
    engine.submit(command(action="cancel"))
    hub.wait("steps", lambda s: s["status"] == "cancelled")
    hub.wait("state", lambda s: s["busy"] is None)


def test_the_simulated_synth_returns_to_the_centre_after_steps(running):
    engine, hub = running()
    engine.submit(command(action="steps", freqs_hz=[5.6e9, 5.61e9]))
    hub.wait("steps", lambda s: s["status"] == "done")
    hub.messages.clear()
    assert hub.wait("frame")["carrier"] is not None


class Flaky(SimReceiver):
    def __init__(self, error):
        super().__init__("locked")
        self.error, self.failures = error, 1

    def capture(self, *args, **kwargs):
        if self.failures:
            self.failures -= 1
            raise self.error
        return super().capture(*args, **kwargs)


@pytest.mark.parametrize("error", [OSError("unplugged"), RadioError("lost samples")])
def test_engine_reports_a_radio_fault_and_recovers(running, error):
    _, hub = running(Flaky(error), retry_s=0.05)
    hub.wait("frame")
    assert any(k == "state" and p["error"] for k, p in hub.messages)
    assert hub.wait("state", lambda s: s["error"] is None)


def test_auto_gain_avoids_clipping(running):
    _, hub = running(SimReceiver("locked", level_dbfs=-5))
    frame = hub.wait("frame")
    assert not frame["clipped"]
    assert frame["gain_db"] == 0


def test_stopping_does_not_wait_for_the_user(running):
    engine, hub = running()
    engine._tune = None
    engine.submit(command(action="steps", freqs_hz=[5.79e9, 5.81e9]))
    hub.wait("steps", lambda s: s["status"] == "waiting")
    began = time.monotonic()
    engine.stop()
    assert time.monotonic() - began < 2


def test_every_check_has_a_stated_limit():
    report = measure.check(SimReceiver("locked"), FREQ)
    assert {c.name for c in report.checks} <= set(measure.LIMITS)


def test_only_true_multiples_of_the_reference_are_labelled():
    """The Pluto's 150th clock harmonic falls 32 kHz from the synth's second reference spur."""
    lines = [(5_800_015_500, -20), (5_900_016_000, -86), (5_999_983_500, -87)]
    signals = [measure.Signal(f, level, 30, clipped=False) for f, level in lines]
    labels = [s["reference_spur"] for s in frames.sweep_signals(signals)]
    assert labels == [False, True, False]


def peak_position(frame):
    trace = frame["trace"]
    return trace["start_hz"] + trace["step_hz"] * int(np.argmax(trace["db"]))


@pytest.mark.parametrize("span", [100e3, 1.6e6])
def test_following_centres_the_signal_and_keeps_its_true_error(running, span):
    rx = SimReceiver("locked", ppm=60)  # 348 kHz off: outside the 100 kHz view and its capture
    engine, hub = running(rx)
    settings = {"centre_hz": FREQ, "span_hz": span, "follow": True}
    engine.submit(command(action="configure", settings=settings))
    frame = hub.wait("frame", lambda f: f["following"] == "on")
    assert abs(peak_position(frame)) <= frame["trace"]["step_hz"]
    assert frame["carrier"]["ppm"] == pytest.approx(60, abs=0.01)
    assert frame["carrier"]["offset_hz"] == pytest.approx(348e3, abs=5)
    assert frame["centre_hz"] == FREQ
    rx.ppm = -70
    frame = hub.wait("frame", lambda f: f["carrier"] and f["carrier"]["ppm"] < -69)
    assert abs(peak_position(frame)) <= frame["trace"]["step_hz"]


def test_following_holds_its_place_when_the_signal_goes(running):
    rx = SimReceiver("locked", ppm=20)
    engine, hub = running(rx)
    engine.submit(command(action="configure", settings={"centre_hz": FREQ, "follow": True}))
    shown = hub.wait("frame", lambda f: f["following"] == "on")["display_hz"]
    rx.mode = "absent"
    assert hub.wait("frame", lambda f: f["following"] == "lost")["display_hz"] == shown
    rx.mode = "locked"
    hub.wait("frame", lambda f: f["following"] == "on")


def test_the_lock_check_still_judges_the_expected_frequency(running):
    engine, hub = running(SimReceiver("locked", ppm=60))
    engine.submit(command(action="configure", settings={"centre_hz": FREQ, "follow": True}))
    hub.wait("frame", lambda f: f["following"] == "on")
    engine.submit(command(action="check"))
    result = hub.wait("check", lambda c: c["status"] == "done")
    assert result["commanded_hz"] == FREQ
    assert result["measured_hz"] - FREQ == pytest.approx(348e3, abs=5)


def test_phase_noise_builds_up_and_restarts(running):
    engine, hub = running()
    frame = hub.wait("frame", lambda f: f["phase_noise"] and f["phase_noise"]["snapshots"] >= 5)
    assert frame["phase_noise"]["uncertainty_db"] < 1
    engine.submit(command(action="restart_noise"))
    hub.messages.clear()
    assert hub.wait("frame", lambda f: f["phase_noise"])["phase_noise"]["snapshots"] <= 2


def test_the_page_refuses_steps_that_a_stuck_synth_could_pass():
    with pytest.raises(ValidationError, match="100 MHz"):
        parse_command('{"action": "steps", "freqs_hz": [5.7e9, 5.8e9, 5.9e9]}')


def test_the_view_does_not_move_during_a_measurement():
    engine = Engine(lambda: SimReceiver("locked"), Recorder(), ViewSettings(centre_hz=5.8e9))
    engine.submit(parse_command('{"action": "check"}'))
    with pytest.raises(ValueError, match="measurement is running"):
        engine.submit(parse_command('{"action": "synth_tuned", "freq_hz": 5.7e9}'))
