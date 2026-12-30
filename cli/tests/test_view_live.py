import numpy as np
import pytest

from radar_synth.radio.sim import SimReceiver
from radar_synth.view.live import MAX_SNAPSHOTS, Follower, NoiseAverage, Reading, read_carrier

EXPECTED = 5.8e9
RATE, SPAN = 2e6, 1.6e6


def reading(offset, own_clock=False):
    freq = EXPECTED + offset
    return Reading(freq, offset / EXPECTED * 1e6, -20, 70, 60, own_clock)


def test_follower_retunes_only_when_the_signal_nears_the_edge():
    follower = Follower(EXPECTED, tolerance_ppm=86.5)
    follower.update(reading(100e3), RATE, SPAN)
    assert follower.tuned_hz == EXPECTED + 100e3
    follower.update(reading(110e3), RATE, SPAN)
    assert follower.tuned_hz == EXPECTED + 100e3
    assert follower.display_hz == EXPECTED + 110e3


@pytest.mark.parametrize("wrong", [None, reading(600e3), reading(5e3, own_clock=True)])
def test_follower_ignores_what_cannot_be_the_synth(wrong):
    follower = Follower(EXPECTED, tolerance_ppm=86.5)
    follower.update(wrong, RATE, SPAN)
    assert follower.lost
    assert follower.display_hz == EXPECTED
    follower.update(reading(20e3), RATE, SPAN)
    follower.update(wrong, RATE, SPAN)
    assert follower.lost
    assert follower.display_hz == EXPECTED + 20e3


def test_a_wider_capture_than_the_view_needs_fewer_retunes():
    follower = Follower(EXPECTED, tolerance_ppm=86.5)
    follower.update(reading(100e3), 0.5e6, 100e3)
    assert follower.tuned_hz == EXPECTED
    assert follower.display_hz == EXPECTED + 100e3


def snapshot(rx):
    cap = rx.capture(EXPECTED, RATE, 0.03, 20)
    return cap, read_carrier(cap, EXPECTED)


def spread_db(density):
    return float(np.std(density[1000:5000]))


def test_averaging_steadies_the_curve_without_moving_it():
    rx, average = SimReceiver("locked"), NoiseAverage()
    first = average.add(*snapshot(rx))
    for _ in range(24):
        last = average.add(*snapshot(rx))
    assert last.snapshots == 25
    assert spread_db(last.density_db) == pytest.approx(spread_db(first.density_db) / 5, rel=0.25)
    assert spread_db(last.density_db) == pytest.approx(last.uncertainty_db, rel=0.25)
    # 1 mrad of white phase noise over 2 MHz is -123 dBc/Hz; the receiver adds a little.
    assert np.mean(last.density_db[1000:5000]) == pytest.approx(-122, abs=1)


def test_a_drifting_carrier_does_not_blur_the_average():
    steady, drifting = NoiseAverage(), NoiseAverage()
    still, moving = SimReceiver("locked", ppm=1), SimReceiver("locked", ppm=1)
    for _ in range(10):
        a = steady.add(*snapshot(still))
        moving.ppm += 0.03  # 174 Hz a snapshot
        b = drifting.add(*snapshot(moving))
    assert b.snapshots == 10
    assert np.mean(b.density_db) == pytest.approx(np.mean(a.density_db), abs=0.2)


def test_the_average_starts_again_after_a_jump_or_a_change_of_gain():
    rx, average = SimReceiver("locked"), NoiseAverage()
    average.add(*snapshot(rx))
    assert average.add(*snapshot(rx)).snapshots == 2
    rx.ppm += 5
    assert average.add(*snapshot(rx)).snapshots == 1
    cap = rx.capture(EXPECTED, RATE, 0.03, 10)
    assert average.add(cap, read_carrier(cap, EXPECTED)).snapshots == 1


def test_a_full_average_keeps_tracking():
    rx, average = SimReceiver("locked"), NoiseAverage()
    for _ in range(MAX_SNAPSHOTS + 3):
        result = average.add(*snapshot(rx))
    assert result.snapshots == MAX_SNAPSHOTS


@pytest.mark.parametrize("before", [0, 20])
def test_a_snapshot_taken_while_the_synth_relocks_does_not_linger(before):
    rx, average = SimReceiver("locked"), NoiseAverage()
    for _ in range(before):
        average.add(*snapshot(rx))
    cap, _ = snapshot(rx)
    cap.iq[20_000:26_000] *= 1e-3  # muted for 3 ms
    cap.iq[26_000:] *= 1j  # back in lock at a new phase
    average.add(cap, read_carrier(cap, EXPECTED))
    result = average.add(*snapshot(rx))
    assert result.snapshots == 1
    assert np.mean(result.density_db[1000:5000]) == pytest.approx(-122, abs=1)
