import numpy as np
import pytest

from synthscope import dsp

FS = 2e6


def tone(freq_hz, n=400_000, amp=0.1, noise=1e-4, seed=1):
    rng = np.random.default_rng(seed)
    x = amp * np.exp(2j * np.pi * freq_hz * np.arange(n) / FS)
    return x + noise * (rng.standard_normal(n) + 1j * rng.standard_normal(n))


@pytest.mark.parametrize("freq", [0.0, 123_456.7, -654_321.9, 49.9])
def test_frequency_track_recovers_a_known_tone(freq):
    _, track = dsp.frequency_track(tone(freq), FS)
    assert len(track) == 20
    assert np.allclose(track, freq, atol=0.5)


def test_frequency_track_follows_a_drifting_tone():
    n = 2_000_000
    t = np.arange(n) / FS
    x = np.exp(2j * np.pi * (1000 * t + 0.5 * 5000 * t**2))
    times, track = dsp.frequency_track(x, FS)
    assert np.allclose(track, 1000 + 5000 * times, atol=2)


def test_carrier_level_and_snr():
    carrier = dsp.find_carrier(tone(100e3, amp=0.1), FS)
    assert carrier.freq_hz == pytest.approx(100e3, abs=100)
    assert carrier.level_dbfs == pytest.approx(-20, abs=0.3)
    assert carrier.snr_db > 60


def test_noise_alone_has_low_snr():
    assert dsp.find_carrier(tone(0, amp=0), FS).snr_db < 15


def test_carrier_search_ignores_the_filter_edges():
    x = tone(0.95e6, amp=0.5) + tone(200e3, amp=0.01)
    assert dsp.find_carrier(x, FS).freq_hz == pytest.approx(200e3, abs=100)


def test_phase_noise_matches_injected_white_phase_noise():
    rng = np.random.default_rng(3)
    n = 2_000_000
    sigma = 0.01
    phase = sigma * rng.standard_normal(n)
    x = np.exp(1j * (2 * np.pi * 50e3 * np.arange(n) / FS + phase))
    offsets, level = dsp.phase_noise(x, FS)
    # White phase noise: S_phi = 2 sigma^2 / fs (one-sided), L = S_phi / 2.
    expected = 10 * np.log10(sigma**2 / FS)
    assert dsp.level_between(offsets, level, 10e3, 100e3) == pytest.approx(expected, abs=0.5)


def test_find_spurs_reports_offset_and_dbc():
    x = tone(100e3, n=2_000_000, amp=0.5, noise=1e-5) + tone(
        300e3, n=2_000_000, amp=0.5e-2, noise=0
    )
    spurs = dsp.find_spurs(x, FS)
    assert spurs[0].offset_hz == pytest.approx(200e3, abs=100)
    assert spurs[0].dbc == pytest.approx(-40, abs=0.5)


def test_a_clean_tone_has_no_spurs():
    assert dsp.find_spurs(tone(100e3, n=2_000_000, noise=1e-5), FS) == []


def test_peak_dbfs():
    assert dsp.peak_dbfs(np.array([0.5 + 0j, 0.1j])) == pytest.approx(-6.02, abs=0.01)


S3_RATE = 16e6  # One ESP32-S3 burst is only about 1 ms long.
BAND = (2.8e6, 3.2e6)


def burst_with_a_stronger_line_at_dc(freq_hz=3.1e6, noise=1e-3):
    t = np.arange(16_380) / S3_RATE
    rng = np.random.default_rng(5)
    x = 0.1 + 0.01 * np.exp(2j * np.pi * freq_hz * t)
    return x + noise * (rng.standard_normal(len(t)) + 1j * rng.standard_normal(len(t)))


def test_band_ignores_a_stronger_line_outside_it():
    x = burst_with_a_stronger_line_at_dc()
    assert abs(dsp.find_carrier(x, S3_RATE).freq_hz) < 2e3
    carrier = dsp.find_carrier(x, S3_RATE, band=BAND)
    assert carrier.freq_hz == pytest.approx(3.1e6, abs=1e3)
    assert carrier.level_dbfs == pytest.approx(-40, abs=1)


def test_band_frequency_track_works_on_one_burst():
    x = burst_with_a_stronger_line_at_dc(3_100_321)
    _, track = dsp.frequency_track(x, S3_RATE, block_s=0.001, band=BAND)
    assert track == pytest.approx([3_100_321], abs=50)


def test_empty_band_is_an_error():
    x = burst_with_a_stronger_line_at_dc()
    with pytest.raises(ValueError, match="band"):
        dsp.find_carrier(x, S3_RATE, band=(9e6, 10e6))
    with pytest.raises(ValueError, match="band"):
        dsp.frequency_track(x, S3_RATE, block_s=0.001, band=(9e6, 10e6))
