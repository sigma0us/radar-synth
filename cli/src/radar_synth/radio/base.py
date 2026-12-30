"""What every receiver has in common: limits, captures and errors."""

import math
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

SETTLE_S = 0.05
CAPTURE_ATTEMPTS = 3
SYNTH_REFERENCE_PPM = 61.5  # Si570 option A, total stability


@dataclass(frozen=True)
class ReceiverSpec:
    name: str
    title: str
    rf_min_hz: float
    rf_max_hz: float
    max_rate_hz: float  # of the samples handed to the analysis
    max_raw_rate_hz: float  # sustained over USB
    scan_rate_hz: float
    max_gain_db: float
    max_input_dbm: float  # damage limit
    min_atten_db: float  # keeps the synth's +9.3 dBm maximum near or below -15 dBm
    reference_ppm: float
    max_burst_rate_hz: float  # of a capture short enough to fit the receiver's memory
    max_burst_samples: int

    @property
    def tolerance_ppm(self) -> float:
        return SYNTH_REFERENCE_PPM + self.reference_ppm


B200 = ReceiverSpec(
    name="b200",
    title="USRP B200",
    rf_min_hz=70e6,
    rf_max_hz=6e9,
    max_rate_hz=8e6,
    max_raw_rate_hz=8e6,
    scan_rate_hz=8e6,
    max_gain_db=76,
    max_input_dbm=-15,
    min_atten_db=25,
    reference_ppm=2,
    max_burst_rate_hz=8e6,
    max_burst_samples=1 << 19,
)
PLUTO = ReceiverSpec(
    name="pluto",
    title="ADALM-PLUTO",
    rf_min_hz=70e6,
    rf_max_hz=6e9,
    max_rate_hz=8e6,
    max_raw_rate_hz=6e6,
    scan_rate_hz=8e6,
    max_gain_db=71,
    max_input_dbm=2.5,
    min_atten_db=25,
    reference_ppm=25,
    max_burst_rate_hz=20e6,
    max_burst_samples=(1 << 19) - 64,  # half of one block, less the filter's run-in
)
SPECS = {spec.name: spec for spec in (PLUTO, B200)}


class RadioError(RuntimeError):
    """The receiver is missing or could not deliver a clean capture."""


class TuneError(ValueError):
    """The requested frequency or rate is outside what the receiver supports."""


@dataclass(frozen=True)
class Capture:
    iq: NDArray[np.complex64]
    rate: float
    freq_hz: float  # RF frequency at the capture centre
    lo_offset_hz: float
    gain_db: float
    receiver: str
    raw_peak_dbfs: float = -math.inf  # before any filtering in software
    clock_hz: float | None = None  # receiver reference, whose harmonics it can hear itself
    raw_rate: float | None = None  # before decimation in software


class Receiver(Protocol):
    spec: ReceiverSpec

    def capture(
        self, freq: float, rate: float, seconds: float, gain: float, lo_shift: float = 0
    ) -> Capture:
        """Record at freq. lo_shift moves the receiver's own LO, not the capture."""
        ...

    def burst(self, freq: float, rate: float, seconds: float, gain: float) -> Capture:
        """Record at least this long without a gap, over as much as max_burst_rate_hz."""
        ...

    def info(self) -> dict[str, str]:
        """What the receiver reports about itself."""
        ...


def check_tunable(spec: ReceiverSpec, freq: float, rate: float) -> None:
    _check(spec, freq, rate, spec.max_rate_hz)


def check_burst(spec: ReceiverSpec, freq: float, rate: float) -> None:
    """Refuse a burst the receiver cannot make."""
    _check(spec, freq, rate, spec.max_burst_rate_hz)


def _check(spec: ReceiverSpec, freq: float, rate: float, max_rate: float) -> None:
    if not spec.rf_min_hz <= freq <= spec.rf_max_hz:
        raise TuneError(
            f"{freq / 1e6:.3f} MHz is outside this {spec.title}'s range, "
            f"{spec.rf_min_hz / 1e6:g} to {spec.rf_max_hz / 1e6:g} MHz"
        )
    if not 0 < rate <= max_rate:
        raise TuneError(f"the {spec.title} rate must be at most {max_rate / 1e6:g} MS/s")
