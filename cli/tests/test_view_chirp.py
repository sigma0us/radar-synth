"""Chirp mode in the live view: one whole sweep in every message."""

import base64
import json

import numpy as np
import pytest
from pydantic import ValidationError

from radar_synth.analysis import chirp_capture
from radar_synth.radio.base import B200, PLUTO
from radar_synth.radio.sim import SimReceiver
from radar_synth.synth.chirp import Chirp
from radar_synth.view import chirps
from radar_synth.view.engine import Engine
from radar_synth.view.schema import ChirpSettings, ViewSettings, parse_command

CHIRP = {"start_hz": 5.7e9, "bandwidth_hz": 10e6, "time_s": 100e-6, "triangle": False}
CHIRPED = {"action": "synth_chirped", "chirp": CHIRP}


def command(fields):
    return parse_command(json.dumps(fields))


def view(gain=None, **changes):
    chirp = ChirpSettings(**(CHIRP | changes))
    return ViewSettings(centre_hz=5.7e9, mode="chirp", chirp=chirp, gain_db=gain)


def chirping(settings, mode="locked", **options):
    rx = SimReceiver(mode, **options)
    rx.command(settings.chirp.expected())
    return rx


def levels(picture):
    raw = np.frombuffer(base64.b64decode(picture["levels"]), np.uint8)
    db = picture["low_db"] + picture["db_per_count"] * raw
    return db.reshape(picture["rows"], picture["columns"])


@pytest.mark.parametrize(
    ("bandwidth", "rate"), [(0.5e6, 2e6), (1e6, 4e6), (3e6, 8e6), (10e6, 20e6)]
)
def test_the_capture_is_wide_enough_for_the_sweep_and_what_lies_beside_it(bandwidth, rate):
    chirp = ChirpSettings(**CHIRP | {"bandwidth_hz": bandwidth}).expected()
    assert chirp_capture.rate_for(PLUTO, chirp) == rate


def test_a_sweep_too_wide_for_the_radio_is_refused_with_its_limit():
    with pytest.raises(ValueError, match="USRP B200 can show sweeps up to 3.8 MHz"):
        chirp_capture.rate_for(B200, ChirpSettings(**CHIRP).expected())


@pytest.mark.parametrize("triangle", [False, True])
def test_a_frame_holds_one_whole_sweep(triangle):
    settings = view(triangle=triangle)
    frame, gain = chirps.capture_frame(chirping(settings), settings, None)
    assert json.dumps(frame, allow_nan=False)
    assert frame["found"] is True
    assert frame["gain_db"] == gain > 0
    assert not frame["clipped"]
    picture = frame["map"]
    assert picture["duration_s"] == pytest.approx(200e-6 if triangle else 100e-6)
    level = levels(picture)
    assert level.max() == pytest.approx(frame["peak_db"], abs=0.5)
    strongest = picture["start_hz"] + picture["step_hz"] * level[picture["rows"] * 4 // 10].argmax()
    share = 0.8 if triangle else 0.4
    assert strongest == pytest.approx(5.7e9 + share * 10e6, abs=0.3e6)
    readings = frame["readings"]
    assert readings["rate_hz_per_s"] == pytest.approx(1e11, rel=0.01)
    assert readings["period_s"] == pytest.approx(picture["duration_s"], rel=1e-3)
    assert (readings["dip_hz"] is None) == triangle


def test_a_steady_synth_in_chirp_mode_is_explained():
    settings = view()
    rx = SimReceiver("locked")
    rx.command(5.705e9)
    frame, _ = chirps.capture_frame(rx, settings, None)
    assert frame["found"] is False
    assert "steady" in frame["message"]


def test_no_signal_in_chirp_mode_is_explained():
    settings = view()
    frame, _ = chirps.capture_frame(chirping(settings, "absent"), settings, None)
    assert frame["found"] is False
    assert "RF is on" in frame["message"]


def test_gain_is_chosen_again_when_the_level_changes():
    settings = view()
    loud = chirping(settings, level_dbfs=-5)
    frame, gain = chirps.capture_frame(loud, settings, 40.0)
    assert frame["clipped"]
    assert gain is None
    frame, gain = chirps.capture_frame(loud, settings, None)
    assert not frame["clipped"]
    quiet = chirping(settings, level_dbfs=-60)
    assert chirps.capture_frame(quiet, settings, 0.0)[1] is None


def test_a_chosen_gain_is_kept():
    settings = view(gain=10.0)
    frame, _ = chirps.capture_frame(chirping(settings), settings, None)
    assert frame["gain_db"] == 10


@pytest.mark.parametrize(
    "bad",
    [
        {"start_hz": 5.995e9},  # stops above the receiver's range
        {"start_hz": 1e6},
        {"bandwidth_hz": 0},
        {"bandwidth_hz": 202e6},
        {"time_s": 1e-6},
        {"time_s": 1},
    ],
)
def test_impossible_chirps_are_refused(bad):
    with pytest.raises(ValidationError):
        ChirpSettings(**(CHIRP | bad))


def test_chirp_mode_needs_a_chirp():
    with pytest.raises(ValidationError, match="chirp"):
        ViewSettings(centre_hz=5.8e9, mode="chirp")


def test_a_chirp_describes_what_to_expect():
    assert ChirpSettings(**CHIRP).expected() == Chirp(5.7e9, 5.71e9, 100e-6, triangle=False)


class Hub:
    has_viewers = True

    def __init__(self):
        self.messages = []

    def publish(self, kind, payload):
        self.messages.append((kind, payload))

    def last(self, kind):
        return next(p for k, p in reversed(self.messages) if k == kind)


@pytest.fixture
def engine():
    rx = SimReceiver("locked")
    return Engine(lambda: rx, Hub(), ViewSettings(centre_hz=5.8e9, span_hz=400e3), tune=rx.command)


def test_the_view_follows_the_synth_between_modes(engine):
    engine.submit(command(CHIRPED))
    settings = engine._hub.last("state")["settings"]
    assert settings["mode"] == "chirp"
    assert settings["chirp"] == CHIRP
    assert settings["centre_hz"] == 5.705e9
    engine._run_once()
    frame = engine._hub.last("chirp")
    assert frame["found"] is True
    assert frame["chirp"] == CHIRP

    engine.submit(command({"action": "synth_tuned", "freq_hz": 5.75e9}))
    settings = engine._hub.last("state")["settings"]
    assert settings["mode"] == "cw"
    assert settings["span_hz"] == 400e3
    assert settings["chirp"] == CHIRP  # remembered for next time
    engine._hub.messages.clear()
    engine._run_once()
    assert [kind for kind, _ in engine._hub.messages] == ["frame"]
    assert engine._hub.last("frame")["carrier"]["freq_hz"] == pytest.approx(5.75e9, rel=2e-5)


@pytest.mark.parametrize(
    "job", [{"action": "check"}, {"action": "steps", "freqs_hz": [5.7e9, 5.71e9]}]
)
def test_measurements_of_a_steady_tone_wait_for_cw_mode(engine, job):
    engine.submit(command(CHIRPED))
    with pytest.raises(ValueError, match="Switch to CW"):
        engine.submit(command(job))


def test_a_chirp_the_radio_cannot_show_is_refused():
    engine = Engine(lambda: SimReceiver("locked", spec=B200), Hub(), ViewSettings(centre_hz=5.8e9))
    with pytest.raises(ValueError, match="B200"):
        engine.submit(command(CHIRPED))


def test_averaging_and_detail_reach_the_frame():
    settings = view().model_copy(update={"sweeps": 16, "detail": 4})
    frame, _ = chirps.capture_frame(chirping(settings), settings, 20.0)
    assert frame["found"] is True
    assert (frame["sweeps"], frame["detail"], frame["averaged"]) == (16, 4, 16)
    assert frame["readings"]["averaged_s"] == pytest.approx(0.25e-6)


def test_the_first_capture_is_averaged_too():
    settings = view().model_copy(update={"sweeps": 16})
    assert chirps.capture_frame(chirping(settings), settings, None)[0]["averaged"] == 16


@pytest.mark.parametrize("spec", [PLUTO, B200])
@pytest.mark.parametrize(("bandwidth", "time_s"), [(1e6, 100e-6), (1e6, 4e-3), (3e6, 1.3e-3)])
@pytest.mark.parametrize("sweeps_wanted", [1, 64])
def test_a_capture_never_exceeds_the_radios_memory(spec, bandwidth, time_s, sweeps_wanted):
    settings = ChirpSettings(start_hz=5.7e9, bandwidth_hz=bandwidth, time_s=time_s, triangle=True)
    chirp = settings.expected()
    count = chirp_capture.sweeps_that_fit(spec, chirp, sweeps_wanted)
    assert 1 <= count <= sweeps_wanted
    samples = chirp_capture.seconds_for(chirp, count) * chirp_capture.rate_for(spec, chirp)
    assert samples <= spec.max_burst_samples


def test_slow_sweeps_are_averaged_as_far_as_memory_allows():
    settings = view(time_s=1.3e-3).model_copy(update={"sweeps": 64})
    frame, _ = chirps.capture_frame(chirping(settings), settings, 20.0)
    assert frame["sweeps"] == 64
    assert 10 < frame["averaged"] < 64


@pytest.mark.parametrize("bad", [{"sweeps": 0}, {"sweeps": 5}, {"detail": 3}])
def test_only_offered_choices_are_accepted(bad):
    with pytest.raises(ValidationError):
        ViewSettings(centre_hz=5.8e9, **bad)


def test_the_choices_outlast_a_new_chirp(engine):
    engine.submit(command({"action": "configure", "settings": {
        "centre_hz": 5.8e9, "sweeps": 16, "detail": 2}}))
    engine.submit(command(CHIRPED))
    settings = engine._hub.last("state")["settings"]
    assert (settings["sweeps"], settings["detail"]) == (16, 2)


# --- sweeps too wide for one capture ---------------------------------------------------------

WIDE = {"start_hz": 5.79e9, "bandwidth_hz": 200e6, "time_s": 1.25e-3, "triangle": True}


def test_a_wide_sweep_is_joined_from_slices():
    settings = view(**WIDE)
    seen = []
    frame, gain = chirps.capture_frame(
        chirping(settings), settings, None, lambda *step: seen.append(step))
    assert json.dumps(frame, allow_nan=False)
    assert frame["found"] is True
    assert frame["note"] is None
    assert gain == frame["gain_db"] > 0
    assert seen == [(n, 21) for n in range(22)]
    assert frame["slices"] == 21
    picture = frame["map"]
    assert picture["duration_s"] == frame["readings"]["period_s"]
    assert picture["duration_s"] == pytest.approx(2.83e-3, rel=0.01)
    assert frame["readings"]["pauses_s"] == pytest.approx(330e-6, abs=5e-6)
    assert levels(picture).max() == pytest.approx(frame["peak_db"], abs=0.5)
    assert picture["start_hz"] < 5.79e9
    assert picture["start_hz"] + picture["columns"] * picture["step_hz"] > 5.99e9


def test_a_sweep_that_one_capture_holds_is_not_sliced():
    settings = view()
    seen = []
    frame, _ = chirps.capture_frame(
        chirping(settings), settings, 20.0, lambda *step: seen.append(step))
    assert frame["found"]
    assert not seen


def test_a_missing_wide_sweep_is_explained():
    settings = view(**WIDE)
    frame, _ = chirps.capture_frame(chirping(settings, "absent"), settings, 20.0)
    assert frame["found"] is False
    assert "RF is on" in frame["message"]


def test_a_wide_sweep_that_clips_lowers_the_gain():
    settings = view(**WIDE)
    frame, gain = chirps.capture_frame(chirping(settings, level_dbfs=-5), settings, 40.0)
    assert frame["clipped"]
    assert gain == 30


@pytest.mark.parametrize("level_dbfs", [-65, -50, -45, -41, -36, -30])
def test_a_wide_sweep_uses_the_receivers_range_without_clipping(level_dbfs):
    settings = view(**WIDE | {"bandwidth_hz": 30e6})
    frame, gain = chirps.capture_frame(
        chirping(settings, level_dbfs=level_dbfs), settings, None)
    assert not frame["clipped"]
    assert gain == frame["gain_db"]
    assert frame["peak_dbfs"] > -18 or gain == 60


def test_wide_captures_stay_within_the_radios_memory():
    settings = view(**WIDE | {"time_s": 4e-3}).model_copy(update={"sweeps": 64})
    rx = chirping(settings)
    lengths = []
    record = rx.burst

    def burst(*args):
        cap = record(*args)
        lengths.append(len(cap.iq))
        return cap

    rx.burst = burst
    frame, _ = chirps.capture_frame(rx, settings, 20.0)
    assert frame["found"] is True
    assert frame["averaged"] >= 1
    assert max(lengths) <= PLUTO.max_burst_samples


def test_a_new_view_does_not_wait_for_the_rest_of_the_slices(engine):
    engine.submit(command({"action": "synth_chirped", "chirp": WIDE}))
    hub = engine._hub
    publish = hub.publish

    def change_mind(kind, payload):
        publish(kind, payload)
        if kind == "chirp_progress" and payload["done"] == 3:
            engine.submit(command({"action": "synth_tuned", "freq_hz": 5.75e9}))

    hub.publish = change_mind
    engine._run_once()
    kinds = [kind for kind, _ in hub.messages]
    assert "chirp" not in kinds
    assert hub.last("chirp_progress")["done"] == 3
    assert hub.last("state")["error"] is None


def test_a_new_view_does_not_inherit_the_gain_of_the_capture_it_interrupted(engine):
    rx = engine._receiver
    capture = rx.capture

    def switch_meanwhile(*args):
        if engine._settings.mode == "cw":
            engine.submit(command({"action": "synth_chirped", "chirp": WIDE}))
        return capture(*args)

    rx.capture = switch_meanwhile
    engine._run_once()
    assert engine._settings.mode == "chirp"
    assert engine._auto_gain is None
