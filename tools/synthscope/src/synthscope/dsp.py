"""Signal measurements on complex baseband samples. No hardware access."""

from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray
from scipy import fft, ndimage, signal

RBW_HZ = 100
USABLE_FRACTION = 0.8  # The outer band is shaped by the receiver's decimation filters.
SPUR_GUARD_HZ = 5e3
SPUR_OVER_FLOOR_DB = 12


@dataclass(frozen=True)
class Carrier:
    freq_hz: float  # relative to the capture centre
    level_dbfs: float
    snr_db: float  # peak over median noise in RBW_HZ
    band_snr_db: float  # total signal over total noise in the usable band


@dataclass(frozen=True)
class Spur:
    offset_hz: float
    dbc: float


def _db(power):
    return 10 * np.log10(np.maximum(power, 1e-30))


def peak_dbfs(iq: NDArray) -> float:
    """Largest sample magnitude relative to full scale."""
    return float(20 * np.log10(max(np.abs(iq).max(), 1e-15)))


def spectrum(iq: NDArray, rate: float) -> tuple[NDArray, NDArray]:
    """Averaged spectrum over the usable band: offsets in Hz, tone power in dBFS."""
    freqs, power = signal.welch(
        iq,
        rate,
        window="blackmanharris",
        nperseg=min(len(iq), int(rate / RBW_HZ)),
        detrend=False,
        return_onesided=False,
        scaling="spectrum",
    )
    freqs, power = fft.fftshift(freqs), fft.fftshift(power)
    usable = np.abs(freqs) <= USABLE_FRACTION * rate / 2
    return freqs[usable], _db(power[usable])


def _inside(freqs: NDArray, rate: float, band: tuple[float, float] | None) -> NDArray:
    """Mask of the usable offsets, narrowed to a search band if one is given."""
    mask = np.abs(freqs) <= USABLE_FRACTION * rate / 2
    if band is not None:
        mask &= (freqs >= band[0]) & (freqs <= band[1])
        if not mask.any():
            raise ValueError(f"the search band {band} Hz holds no usable spectrum")
    return mask


def find_carrier(
    iq: NDArray, rate: float, band: tuple[float, float] | None = None
) -> Carrier:
    """Strongest line and the noise around it, within a band of offsets if one is given."""
    freqs, level = spectrum(iq, rate)
    keep = _inside(freqs, rate, band)
    freqs, level = freqs[keep], level[keep]
    peak = int(np.argmax(level))
    floor = float(np.median(level))
    total = float(_db(np.sum(10 ** (level / 10))))
    return Carrier(
        float(freqs[peak]),
        float(level[peak]),
        float(level[peak]) - floor,
        total - floor - float(_db(len(level))),
    )


def frequency_track(
    iq: NDArray, rate: float, block_s: float = 0.01, band: tuple[float, float] | None = None
) -> tuple[NDArray, NDArray]:
    """Carrier frequency in each block: block centre times in s, offsets in Hz.

    Each block's FFT peak is refined from the phase advance between its two halves, which
    is unambiguous because the peak is within half a bin of the true frequency. A band
    limits where the peak may be.
    """
    size = int(round(block_s * rate)) // 2 * 2
    count = len(iq) // size
    if count == 0:
        raise ValueError(f"need at least {block_s} s of samples")
    freqs = fft.fftfreq(size, 1 / rate)
    unusable = ~_inside(freqs, rate, band)
    window = signal.get_window("hann", size)
    half_window = signal.get_window("hann", size // 2)
    t = np.arange(size) / rate
    track = np.empty(count)
    for i in range(count):
        block = iq[i * size : (i + 1) * size]
        magnitude = np.abs(fft.fft(block * window))
        magnitude[unusable] = 0
        coarse = freqs[np.argmax(magnitude)]
        mixed = (block * np.exp(-2j * np.pi * coarse * t)).reshape(2, -1) @ half_window
        advance = np.angle(mixed[1] * np.conj(mixed[0]))
        track[i] = coarse + advance / (np.pi * size / rate)
    return (np.arange(count) + 0.5) * size / rate, track


def phase_noise(iq: NDArray, rate: float) -> tuple[NDArray, NDArray]:
    """Single-sideband phase noise: offsets in Hz, L(f) in dBc/Hz.

    Includes the receiver's own LO noise, so it is an upper bound on the source.
    """
    _, track = frequency_track(iq, rate)
    t = np.arange(len(iq)) / rate
    phase = np.unwrap(np.angle(iq * np.exp(-2j * np.pi * track.mean() * t)))
    offsets, density = signal.welch(
        phase,
        rate,
        window="blackmanharris",
        nperseg=min(len(iq), int(rate / RBW_HZ)),
        detrend="linear",
    )
    usable = (offsets >= 5 * RBW_HZ) & (offsets <= USABLE_FRACTION * rate / 2)
    return offsets[usable], _db(density[usable] / 2)


def level_between(offsets: NDArray, level_db: NDArray, low: float, high: float) -> float:
    """Mean power density between two offsets, in dB."""
    band = (offsets >= low) & (offsets <= high)
    return float(_db(np.mean(10 ** (level_db[band] / 10))))


def phase_jitter_deg(offsets: NDArray, level_db: NDArray, low: float, high: float) -> float:
    """RMS phase deviation from noise and modulation between two offsets."""
    band = (offsets >= low) & (offsets <= high)
    variance = 2 * np.trapezoid(10 ** (level_db[band] / 10), offsets[band])
    return float(np.degrees(np.sqrt(variance)))


def find_spurs(iq: NDArray, rate: float, min_dbc: float = -70, limit: int = 10) -> list[Spur]:
    """Discrete lines standing above the local noise floor, strongest first."""
    freqs, level = spectrum(iq, rate)
    carrier = int(np.argmax(level))
    floor = ndimage.median_filter(level, size=201, mode="nearest")
    dbc = level - level[carrier]
    peaks, _ = signal.find_peaks(level, distance=10)
    keep = [
        p
        for p in peaks
        if abs(freqs[p] - freqs[carrier]) > SPUR_GUARD_HZ
        and dbc[p] >= min_dbc
        and level[p] - floor[p] >= SPUR_OVER_FLOOR_DB
    ]
    keep.sort(key=lambda p: -dbc[p])
    return [Spur(float(freqs[p] - freqs[carrier]), float(dbc[p])) for p in keep[:limit]]
