import numpy as np
import pytest

from radar_synth.analysis import dsp, measure
from radar_synth.radio.base import RadioError, TuneError
from radar_synth.radio.pluto import PLUTO, PlutoReceiver, downconvert, plan_capture

SHIFT = 300e3


@pytest.mark.parametrize("freq", [75e6, 1e9, 3.8e9, 5.8e9, 5.9999e9])
@pytest.mark.parametrize(
    ("rate", "shift"), [(1e6, 0), (2e6, 0), (2e6, SHIFT), (PLUTO.scan_rate_hz, 0)]
)
def test_plan_keeps_dc_and_image_out_of_the_usable_band(freq, rate, shift):
    plan = plan_capture(PLUTO, freq, rate, shift)
    usable = dsp.USABLE_FRACTION * rate / 2
    assert PLUTO.rf_min_hz <= plan.lo_hz <= PLUTO.rf_max_hz
    offset = abs(freq - plan.lo_hz)
    assert offset > usable
    if shift == 0:
        assert offset + rate / 2 <= plan.raw_rate / 2
    assert offset + usable <= plan.raw_rate / 2
    assert plan.raw_rate <= (16e6 if rate > 3e6 else PLUTO.max_raw_rate_hz)


def test_plan_refuses_what_the_pluto_cannot_do():
    with pytest.raises(TuneError):
        plan_capture(PLUTO, 6.1e9, 2e6, 0)
    with pytest.raises(TuneError):
        plan_capture(PLUTO, 5.8e9, 9e6, 0)


def raw_tone(freq, rate, n, amp=0.25):
    return amp * np.exp(2j * np.pi * freq * np.arange(n) / rate)


def test_downconvert_keeps_the_signal_and_rejects_dc_and_image():
    raw_rate, offset, n = 6e6, -1.5e6, 1_200_000
    wanted = raw_tone(offset + 100e3, raw_rate, n)
    unwanted = 0.25 + raw_tone(-offset - 100e3, raw_rate, n)
    rng = np.random.default_rng(0)
    noise = 1e-6 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
    out = downconvert((wanted + unwanted + noise).astype(np.complex64), raw_rate, offset, 3)
    carrier = dsp.find_carrier(out, 2e6)
    assert carrier.freq_hz == pytest.approx(100e3, abs=100)
    assert carrier.level_dbfs == pytest.approx(-12.04, abs=0.1)
    assert dsp.find_spurs(out, 2e6, min_dbc=-80) == []
    assert np.ptp(np.abs(out)) < 1e-3  # no filter transient at either end


class FakePluto:
    """Stands in for the libiio device: a tone at a fixed RF frequency."""

    def __init__(self, tone_hz=5.8e9 + 50e3, lost=0, rf_range=(70e6, 6e9), counts=500):
        self.tone_hz, self.lost, self.rf_range, self.counts = tone_hz, lost, rf_range, counts
        self.reads = 0
        self.clock_hz = 39_999_890
        self.max_bandwidth_hz = 56e6

    def configure(self, lo_hz, raw_rate, gain_db):
        self.lo, self.rate = round(lo_hz), raw_rate
        return self.lo, raw_rate, gain_db

    def read(self, count):
        self.reads += 1
        rng = np.random.default_rng(self.reads)
        tone = self.counts * np.exp(2j * np.pi * (self.tone_hz - self.lo) * np.arange(count)
                                    / self.rate)
        iq = np.stack([tone.real, tone.imag], axis=1) + rng.standard_normal((count, 2))
        iq = np.clip(iq.round(), -2048, 2047).astype(np.int16)
        return iq, self.reads <= self.lost


def test_capture_reports_absolute_frequency_and_level():
    cap = PlutoReceiver(FakePluto()).capture(5.8e9, 2e6, 0.1, 20)
    assert len(cap.iq) == 200_000
    _, track = dsp.frequency_track(cap.iq, cap.rate)
    assert cap.freq_hz + track.mean() == pytest.approx(5.8e9 + 50e3, abs=1)
    assert dsp.find_carrier(cap.iq, cap.rate).level_dbfs == pytest.approx(
        20 * np.log10(500 / 2048), abs=1
    )
    assert cap.receiver == "pluto"


def test_the_radio_settles_again_only_after_a_change():
    device = FakePluto()
    calls = []
    configure = device.configure
    device.configure = lambda *args: calls.append(args) or configure(*args)
    rx = PlutoReceiver(device)
    for gain in (20, 20, 30, 20):
        assert rx.capture(5.8e9, 2e6, 0.05, gain).gain_db == gain
    assert [args[2] for args in calls] == [20, 30, 20]


def test_raw_clipping_is_carried_through():
    cap = PlutoReceiver(FakePluto(counts=2047)).capture(5.8e9, 2e6, 0.05, 20)
    assert cap.raw_peak_dbfs > -0.1


def test_lost_samples_are_retried_then_refused():
    assert len(PlutoReceiver(FakePluto(lost=2)).capture(5.8e9, 2e6, 0.05, 20).iq) == 100_000
    with pytest.raises(RadioError, match="lost"):
        PlutoReceiver(FakePluto(lost=99)).capture(5.8e9, 2e6, 0.05, 20)


def test_a_stock_pluto_says_it_cannot_reach_5g8():
    rx = PlutoReceiver(FakePluto(rf_range=(325e6, 3.8e9)))
    with pytest.raises(TuneError, match="3800"):
        rx.capture(5.8e9, 2e6, 0.05, 20)


OWN_HARMONIC_HZ = 145 * 39_999_890


def test_the_pluto_clock_harmonic_is_not_taken_for_the_synth():
    """Seen on the real device with nothing connected: 5799.984048 MHz at -82 dBFS."""
    rx = PlutoReceiver(FakePluto(tone_hz=OWN_HARMONIC_HZ, counts=0.3))
    report = measure.assess(rx.capture(5.8e9, 2e6, 1, 30), 5.8e9)
    assert report.verdict is measure.Verdict.FAIL
    assert "own clock" in report.checks[0].detail


def test_a_strong_signal_on_that_harmonic_is_still_the_synth():
    rx = PlutoReceiver(FakePluto(tone_hz=OWN_HARMONIC_HZ, counts=300))
    report = measure.assess(rx.capture(5.8e9, 2e6, 1, 20), 5.8e9)
    assert report.verdict is measure.Verdict.PASS, report.checks


def test_a_long_wide_capture_is_refused_rather_than_losing_samples():
    with pytest.raises(TuneError, match="at most"):
        PlutoReceiver(FakePluto()).capture(5.8e9, 8e6, 1, 20)


class ShortBlocks(FakePluto):
    """Reports lost samples whenever it is read, as a Pluto does between blocks at high rates."""

    def read(self, count):
        self.count = count
        return super().read(count)[0], True


def test_a_burst_is_wide_and_ignores_losses_between_blocks():
    device = ShortBlocks(tone_hz=5.8e9 + 7e6)
    cap = PlutoReceiver(device).burst(5.8e9, 20e6, 1e-3, 20)
    assert device.rate == 40e6
    assert cap.rate == 20e6
    assert len(cap.iq) >= 20_000
    assert device.reads == 1
    _, track = dsp.frequency_track(cap.iq, cap.rate, 1e-3)
    assert cap.freq_hz + track.mean() == pytest.approx(5.8e9 + 7e6, abs=100)
    assert dsp.find_carrier(cap.iq, cap.rate).level_dbfs == pytest.approx(
        20 * np.log10(500 / 2048), abs=1
    )


def test_a_burst_must_fit_one_block():
    rx = PlutoReceiver(FakePluto())
    with pytest.raises(TuneError, match="at most"):
        rx.burst(5.8e9, 20e6, 0.05, 20)
    with pytest.raises(TuneError, match="20 MS/s"):
        rx.burst(5.8e9, 30e6, 1e-3, 20)


def test_a_short_burst_still_fills_a_block_the_radio_can_deliver():
    device = ShortBlocks()
    PlutoReceiver(device).burst(5.8e9, 20e6, 10e-6, 20)
    assert device.count >= 16384


def test_an_unmodified_pluto_offers_narrower_bursts():
    device = FakePluto()
    device.max_bandwidth_hz = 20e6
    assert PlutoReceiver(device).spec.max_burst_rate_hz == 10e6


@pytest.mark.parametrize("freq", [75e6, 5.995e9])
def test_a_burst_at_the_edge_of_the_range_keeps_the_receiver_in_it(freq):
    device = ShortBlocks(tone_hz=freq + 3e6)
    cap = PlutoReceiver(device).burst(freq, 20e6, 1e-3, 20)
    assert 70e6 <= device.lo <= 6e9
    assert abs(device.lo - freq) == 10e6
    assert dsp.find_carrier(cap.iq, cap.rate).freq_hz == pytest.approx(3e6, abs=2e3)
