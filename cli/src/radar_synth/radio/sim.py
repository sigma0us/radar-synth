"""A synthesiser and receiver in software, for tests and dry runs."""

import numpy as np
from numpy.typing import NDArray

from radar_synth.radio.base import PLUTO, Capture, ReceiverSpec, check_burst, check_tunable
from radar_synth.synth.chirp import Chirp

# How the board's loop recovers from a sawtooth's jump back: it rings, dipping about a quarter
# of the bandwidth below the start.
LOOP_DECAY_S = 1.5e-6
LOOP_RINGING_RAD_PER_S = 2.2 / LOOP_DECAY_S
PAUSE_S = 55e-6  # what the board takes to recalibrate during a wide sweep


def chirp_offset(chirp: Chirp, t: NDArray[np.float64]) -> NDArray[np.float64]:
    """Frequency above the start of a chirp, one of whose sweeps begins at t = 0."""
    if chirp.recalibrate_hz:
        return _staircase(chirp, chirp.recalibrate_hz, t)
    if chirp.triangle:
        phase = np.mod(t, 2 * chirp.time_s)
        return chirp.rate_hz_per_s * (chirp.time_s - np.abs(phase - chirp.time_s))
    phase = np.mod(t, chirp.time_s)
    ringing = np.exp(-phase / LOOP_DECAY_S) * np.cos(LOOP_RINGING_RAD_PER_S * phase)
    return chirp.rate_hz_per_s * phase + (chirp.stop_hz - chirp.start_hz) * ringing


def _staircase(chirp: Chirp, every_hz: float, t: NDArray[np.float64]) -> NDArray[np.float64]:
    """A sweep that stops to recalibrate after every so many Hz, either way."""
    bandwidth = chirp.stop_hz - chirp.start_hz
    halts = np.arange(every_hz, bandwidth, every_hz)
    travelled = np.concatenate([[0], np.repeat(halts, 2), [bandwidth]])
    paused = np.concatenate([[0], np.arange(2 * len(halts)) // 2 + np.tile([0, 1], len(halts)),
                             [len(halts)]])
    times = travelled / chirp.rate_hz_per_s + paused * PAUSE_S
    offsets = travelled
    if chirp.triangle:
        times = np.concatenate([times, times[-1] + times[1:]])
        offsets = np.concatenate([travelled, bandwidth - travelled[1:]])
    phase = np.mod(t, times[-1])
    swept: NDArray[np.float64] = np.interp(phase, times, offsets)
    if chirp.triangle:
        return swept
    ringing = np.exp(-phase / LOOP_DECAY_S) * np.cos(LOOP_RINGING_RAD_PER_S * phase)
    return swept + bandwidth * ringing


class SimReceiver:
    """A synthesiser and receiver in software.

    Modes: locked, unlocked (drifting VCO), wrong (37 MHz low), absent, and sdr-spur (a line
    made inside the receiver, which moves with its LO).
    """

    MODES = ("locked", "unlocked", "wrong", "absent", "sdr-spur")

    def __init__(
        self,
        mode: str = "locked",
        ppm: float = 12,
        level_dbfs: float = -35,
        spec: ReceiverSpec = PLUTO,
    ):
        if mode not in self.MODES:
            raise ValueError(f"unknown simulation mode {mode!r}")
        self.mode, self.ppm, self.level_dbfs = mode, ppm, level_dbfs
        self.spec = spec
        self._commanded = 5.8e9
        self._chirp: Chirp | None = None
        self._elapsed = 0.0
        self._rng = np.random.default_rng(0)

    def info(self) -> dict[str, str]:
        return {"receiver": f"simulated ({self.mode})"}

    def command(self, output: float | Chirp) -> None:
        """Produce a steady frequency, or a chirp."""
        self._chirp = output if isinstance(output, Chirp) else None
        self._commanded = output.start_hz if isinstance(output, Chirp) else output

    def burst(self, freq: float, rate: float, seconds: float, gain: float) -> Capture:
        """Record a wide band briefly, starting at a random moment."""
        check_burst(self.spec, freq, rate)
        self._elapsed += self._rng.uniform(0, 1e-2)
        return self._record(freq, rate, seconds, gain, 0)

    def capture(
        self, freq: float, rate: float, seconds: float, gain: float, lo_shift: float = 0
    ) -> Capture:
        check_tunable(self.spec, freq, rate)
        return self._record(freq, rate, seconds, gain, lo_shift)

    def _record(
        self, freq: float, rate: float, seconds: float, gain: float, lo_shift: float
    ) -> Capture:
        n = int(round(seconds * rate))
        rng = self._rng
        t = np.arange(n) / rate
        iq = 1e-4 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
        source = self._commanded * (1 + self.ppm * 1e-6) - freq
        if self.mode == "wrong":
            source -= 37e6
        elif self.mode == "sdr-spur":
            source = 100e3 + lo_shift
        if self.mode != "absent" and self._chirp:
            offset = source + chirp_offset(self._chirp, t + self._elapsed)
            tone = np.exp(2j * np.pi * np.cumsum(offset) / rate)
            iq += 10 ** ((self.level_dbfs + gain) / 20) * tone * (np.abs(offset) < rate / 2)
        elif self.mode != "absent" and abs(source) < rate / 2:
            phase = 2 * np.pi * source * t + 1e-3 * rng.standard_normal(n)
            if self.mode == "unlocked":
                phase += 2 * np.pi * 1e5 * (self._elapsed * t + t**2 / 2)
                phase += np.cumsum(rng.standard_normal(n)) * 0.02
            iq += 10 ** ((self.level_dbfs + gain) / 20) * np.exp(1j * phase)
        self._elapsed += seconds
        iq = np.clip(iq.real, -1, 1) + 1j * np.clip(iq.imag, -1, 1)
        return Capture(iq.astype(np.complex64), rate, freq, lo_shift, gain, self.spec.name)
