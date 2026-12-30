"""A synthesiser and receiver in software, for tests and dry runs."""

import numpy as np

from radar_synth.radio.base import PLUTO, Capture, ReceiverSpec, check_tunable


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
        self._elapsed = 0.0
        self._rng = np.random.default_rng(0)

    def info(self) -> dict[str, str]:
        return {"receiver": f"simulated ({self.mode})"}

    def command(self, freq: float) -> None:
        self._commanded = freq

    def capture(
        self, freq: float, rate: float, seconds: float, gain: float, lo_shift: float = 0
    ) -> Capture:
        check_tunable(self.spec, freq, rate)
        n = int(round(seconds * rate))
        rng = self._rng
        t = np.arange(n) / rate
        iq = 1e-4 * (rng.standard_normal(n) + 1j * rng.standard_normal(n))
        source = self._commanded * (1 + self.ppm * 1e-6) - freq
        if self.mode == "wrong":
            source -= 37e6
        elif self.mode == "sdr-spur":
            source = 100e3 + lo_shift
        if self.mode != "absent" and abs(source) < rate / 2:
            phase = 2 * np.pi * source * t + 1e-3 * rng.standard_normal(n)
            if self.mode == "unlocked":
                phase += 2 * np.pi * 1e5 * (self._elapsed * t + t**2 / 2)
                phase += np.cumsum(rng.standard_normal(n)) * 0.02
            iq += 10 ** ((self.level_dbfs + gain) / 20) * np.exp(1j * phase)
        self._elapsed += seconds
        iq = np.clip(iq.real, -1, 1) + 1j * np.clip(iq.imag, -1, 1)
        return Capture(iq.astype(np.complex64), rate, freq, lo_shift, gain, self.spec.name)
