"""What the live view carries from one capture to the next: where the signal is, and its noise."""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from radar_synth.analysis import dsp, measure
from radar_synth.radio.base import Capture

# Fraction of the sample rate just past the usable band that the filters still pass unchanged,
# so the view may slide this far before the receiver has to retune.
SLACK = 0.02
MAX_SNAPSHOTS = 100
JUMP_HZ = 1e3  # Ordinary drift between snapshots is far less.
# Total noise power changes this much only if the synth relocked during one of the snapshots.
POWER_CHANGE = 4
# Standard deviation, in dB, of one unaveraged noise estimate.
SINGLE_ESTIMATE_DB = 10 / math.log(10)


@dataclass(frozen=True, slots=True)
class Reading:
    """The strongest line in a capture."""

    freq_hz: float
    ppm: float  # from the expected frequency
    level_dbfs: float
    snr_db: float
    band_snr_db: float
    own_clock: bool


def read_carrier(cap: Capture, expected_hz: float) -> Reading | None:
    """Measure the strongest line in a capture.

    Args:
        cap: The capture.
        expected_hz: The frequency the synth should produce.

    Returns:
        The line, or None if nothing stands clear of the noise.
    """
    carrier = dsp.find_carrier(cap.iq, cap.rate)
    if carrier.snr_db < measure.MIN_SNR_DB:
        return None
    freq = cap.freq_hz + float(np.mean(dsp.frequency_track(cap.iq, cap.rate)[1]))
    return Reading(
        freq_hz=freq,
        ppm=(freq - expected_hz) / expected_hz * 1e6,
        level_dbfs=carrier.level_dbfs,
        snr_db=carrier.snr_db,
        band_snr_db=carrier.band_snr_db,
        own_clock=measure.is_own_clock(cap, freq, carrier.level_dbfs),
    )


class Follower:
    """Keeps the view on the synth, and the receiver close enough to see all of the view."""

    def __init__(self, expected_hz: float, tolerance_ppm: float) -> None:
        """Start at the expected frequency.

        Args:
            expected_hz: The frequency the synth should produce.
            tolerance_ppm: Largest error a healthy synth can show. Lines further off are ignored.
        """
        self.expected_hz = expected_hz
        self.tuned_hz = expected_hz
        self.display_hz = expected_hz
        self.lost = True
        self._tolerance_ppm = tolerance_ppm

    def update(self, reading: Reading | None, rate: float, span_hz: float) -> None:
        """Move to a new reading, or hold position if it cannot be the synth."""
        self.lost = (
            reading is None or reading.own_clock or abs(reading.ppm) > self._tolerance_ppm
        )
        if reading is None or self.lost:
            return
        self.display_hz = reading.freq_hz
        spare = (dsp.USABLE_FRACTION * rate - span_hz) / 2 + SLACK * rate
        if abs(reading.freq_hz - self.tuned_hz) > spare:
            self.tuned_hz = reading.freq_hz


@dataclass(frozen=True, slots=True)
class PhaseNoise:
    """A phase noise curve averaged over snapshots."""

    offsets_hz: NDArray[np.float64]
    density_db: NDArray[np.float64]
    snapshots: int
    uncertainty_db: float  # one standard deviation at one offset


class NoiseAverage:
    """Averages phase noise power over snapshots, each corrected for its own frequency.

    This steadies the curve. It cannot remove the receiver's own noise.
    """

    def __init__(self) -> None:
        """Start empty."""
        self.restart()

    def restart(self) -> None:
        """Forget every snapshot."""
        self._power: NDArray[np.float64] | None = None
        self._count = 0
        self._freq_hz = 0.0
        self._conditions: tuple[float, float] | None = None

    def add(self, cap: Capture, reading: Reading) -> PhaseNoise:
        """Include a snapshot, starting again if the signal or the receiver changed.

        Args:
            cap: The snapshot, holding a clean signal.
            reading: The signal in it.

        Returns:
            The average so far. Once full, it favours the newest snapshots.
        """
        conditions = (cap.rate, cap.gain_db)
        if conditions != self._conditions or abs(reading.freq_hz - self._freq_hz) > JUMP_HZ:
            self.restart()
        offsets, density = dsp.phase_noise(cap.iq, cap.rate)
        power = 10 ** (density / 10)
        if self._power is not None:
            change = float(np.sum(power) / np.sum(self._power))
            if not 1 / POWER_CHANGE < change < POWER_CHANGE:
                self.restart()
        self._count = min(self._count + 1, MAX_SNAPSHOTS)
        if self._power is None:
            self._power = power
        else:
            self._power = self._power + (power - self._power) / self._count
        self._conditions, self._freq_hz = conditions, reading.freq_hz
        # Half-overlapped segments; with this window they are all but independent.
        segments = max(1, int(2 * len(cap.iq) * dsp.RBW_HZ / cap.rate) - 1)
        return PhaseNoise(
            offsets,
            10 * np.log10(self._power),
            self._count,
            SINGLE_ESTIMATE_DB / math.sqrt(segments * self._count),
        )
