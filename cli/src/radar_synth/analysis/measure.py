"""Decide whether a synthesiser looks locked, from what a receiver can see.

The limits are engineering estimates, not calibrated values. Check them against a known-good
source before relying on a marginal result.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum

import numpy as np

from radar_synth.analysis import dsp
from radar_synth.radio.base import SPECS, Capture, Receiver

RATE_HZ = 2e6
SCAN_SPAN_HZ = 400e6
SCAN_GAIN_DB = 20
SCAN_SECONDS = 0.03
SAME_SIGNAL_HZ = 1e3
# A receiver hears harmonics of its own reference (5.8 GHz is 145 x 40 MHz). They do not move
# with its LO, but they sit exactly on the harmonic and are far weaker than a connected synth:
# about -112 dBFS at zero gain on a Pluto, against roughly -30 through 40 dB of attenuation.
OWN_CLOCK_HZ = 100
OWN_CLOCK_MAX_DBFS = -80
COPY_HZ = 1e3
COPY_MIN_REJECTION_DB = 15

MIN_SNR_DB = 20
MIN_BAND_SNR_DB = 20  # Below this, noise breaks the phase measurement.
DEAD_DBFS = -100
CLIP_DBFS = -3
AUTO_GAIN_TARGET_DBFS = -20
AUTO_GAIN_MAX_DB = 60
REGAIN_DB = 15  # below its target, the level shows that the gain should be chosen again
DRIFT_PASS_HZ, DRIFT_FAIL_HZ = 1e3, 20e3
# A free-running LMX2572 VCO is about -64 dBc/Hz at 1 kHz.
CLOSE_IN_BAND_HZ = (1e3, 3e3)
CLOSE_IN_PASS_DBC, CLOSE_IN_FAIL_DBC = -70, -64
# A healthy loop is a few degrees at most; a hunting one is tens of degrees.
JITTER_BAND_HZ = (1e3, 500e3)
JITTER_PASS_DEG, JITTER_FAIL_DEG = 5, 15
RETUNE_SHIFT_HZ = 300e3
MIN_STEP_SPAN_HZ = 100e3
SYNTH_PFD_HZ = 100e6  # the LMX2572 leaks spurs at multiples of this from its output
STEP_RESIDUAL_HZ = 3e3  # allows for the receiver crystal drifting between steps


LIMITS = {
    "level": f"below {CLIP_DBFS} dBFS, so not clipping",
    "carrier": f"{MIN_SNR_DB} dB above the noise",
    "frequency": "within the reference limits",
    "drift": f"at most {DRIFT_PASS_HZ / 1e3:g} kHz peak to peak",
    "close-in noise": f"at most {CLOSE_IN_PASS_DBC} dBc/Hz",
    "phase jitter": f"at most {JITTER_PASS_DEG} degrees rms",
    "retune": "stays put when the receiver retunes",
}


class Verdict(StrEnum):
    PASS = "PASS"
    WARN = "WARN"
    INCONCLUSIVE = "INCONCLUSIVE"
    FAIL = "FAIL"


MEANINGS = {
    Verdict.PASS: "consistent with a locked synth; confirm with a step test",
    Verdict.WARN: "marginal",
    Verdict.INCONCLUSIVE: "not enough evidence either way",
    Verdict.FAIL: "does not look locked at the commanded frequency",
}


@dataclass(frozen=True)
class Check:
    name: str
    verdict: Verdict
    detail: str


@dataclass
class CheckReport:
    commanded_hz: float
    capture: Capture
    checks: list[Check] = field(default_factory=list)
    measured_hz: float | None = None
    found_hz: float | None = None  # strongest signal elsewhere, when none was at commanded_hz
    phase_noise_valid: bool = False

    @property
    def verdict(self) -> Verdict:
        return worst(c.verdict for c in self.checks)

    def add(self, name: str, verdict: Verdict, detail: str) -> None:
        self.checks.append(Check(name, verdict, detail))


@dataclass(frozen=True)
class StepReport:
    verdict: Verdict
    detail: str
    ppm: float | None
    measured: list[tuple[float, float | None]]  # commanded, measured


@dataclass(frozen=True)
class Signal:
    freq_hz: float
    level_dbfs: float
    snr_db: float
    clipped: bool
    own_clock: bool = False  # made by the receiver
    own_copy: bool = False  # a stronger signal, mirrored or folded by the receiver
    lo_hz: float | None = None  # where the receiver was tuned, and its raw sample rate
    raw_rate: float | None = None


def worst(verdicts) -> Verdict:
    order = list(Verdict)
    return max(verdicts, key=order.index)


def graded(value: float, pass_limit: float, fail_limit: float) -> Verdict:
    if value <= pass_limit:
        return Verdict.PASS
    return Verdict.FAIL if value > fail_limit else Verdict.WARN


def peak_dbfs(cap: Capture) -> float:
    return max(cap.raw_peak_dbfs, dsp.peak_dbfs(cap.iq))


def is_own_clock(cap: Capture, freq: float, level_dbfs: float) -> bool:
    """Whether a line is a harmonic of the receiver's own reference."""
    if cap.clock_hz is None or level_dbfs - cap.gain_db > OWN_CLOCK_MAX_DBFS:
        return False
    return abs(freq - round(freq / cap.clock_hz) * cap.clock_hz) < OWN_CLOCK_HZ


def is_own_copy(line: Signal, signals: Sequence[Signal]) -> bool:
    """Whether a line is a copy of a stronger signal, made inside the receiver.

    The receiver mirrors signals about its LO and folds those outside its raw band back by
    the raw sample rate. A slice of a scan is clear of copies of what it contains, but not of
    what lies just outside it.
    """
    if line.lo_hz is None or line.raw_rate is None:
        return False
    offset = line.freq_hz - line.lo_hz
    sources = [
        line.lo_hz + side * offset + fold * line.raw_rate
        for side in (1, -1)
        for fold in (-1, 0, 1)
        if (side, fold) != (1, 0)  # the line itself
    ]
    return any(
        abs(other.freq_hz - source) < COPY_HZ
        and other.level_dbfs - line.level_dbfs >= COPY_MIN_REJECTION_DB
        for other in signals
        for source in sources
    )


def auto_gain(rx: Receiver, freq: float, rate: float = RATE_HZ) -> float:
    """Raise the gain from zero until the signal is well above the converter's noise."""
    for gain in range(0, AUTO_GAIN_MAX_DB, 10):
        if peak_dbfs(rx.capture(freq, rate, 0.02, gain)) >= AUTO_GAIN_TARGET_DBFS:
            return float(gain)
    return float(AUTO_GAIN_MAX_DB)


def gain_is_off(peak: float, gain: float) -> bool:
    """Whether the level has moved so far that automatic gain should be chosen again."""
    too_high = peak > CLIP_DBFS and gain > 0
    return too_high or (peak < AUTO_GAIN_TARGET_DBFS - REGAIN_DB and gain < AUTO_GAIN_MAX_DB)


def scan(
    rx: Receiver,
    start: float,
    stop: float,
    gain: float = SCAN_GAIN_DB,
    on_slice: Callable[[Capture, float], None] | None = None,
) -> list[Signal]:
    """Strongest signal in each slice of a frequency range, strongest first.

    on_slice receives each capture and the fraction of the range covered so far.
    """
    spec = rx.spec
    start, stop = max(start, spec.rf_min_hz), min(stop, spec.rf_max_hz)
    if stop <= start:
        raise ValueError(
            f"scan needs a start below its stop, within {spec.rf_min_hz / 1e6:g} to "
            f"{spec.rf_max_hz / 1e6:g} MHz"
        )
    step = spec.scan_rate_hz * dsp.USABLE_FRACTION
    centres = start + step * (np.arange(np.ceil((stop - start) / step)) + 0.5)
    found: list[Signal] = []
    for index, centre in enumerate(np.minimum(centres, spec.rf_max_hz)):
        cap = rx.capture(float(centre), spec.scan_rate_hz, SCAN_SECONDS, gain)
        if on_slice:
            on_slice(cap, (index + 1) / len(centres))
        carrier = dsp.find_carrier(cap.iq, cap.rate)
        freq = cap.freq_hz + carrier.freq_hz
        if carrier.snr_db < MIN_SNR_DB or not start <= freq <= stop:
            continue
        exact = cap.freq_hz + float(np.mean(dsp.frequency_track(cap.iq, cap.rate)[1]))
        if abs(exact - freq) > dsp.RBW_HZ:
            exact = freq  # Too weak to track; the averaged spectrum is more reliable.
        signal = Signal(
            freq,
            carrier.level_dbfs,
            carrier.snr_db,
            clipped=peak_dbfs(cap) > CLIP_DBFS,
            own_clock=is_own_clock(cap, exact, carrier.level_dbfs),
            lo_hz=cap.freq_hz + cap.lo_offset_hz,
            raw_rate=cap.raw_rate,
        )
        if found and abs(found[-1].freq_hz - freq) < SAME_SIGNAL_HZ:
            signal = max(found.pop(), signal, key=lambda s: s.level_dbfs)
        found.append(signal)
    found = [replace(s, own_copy=is_own_copy(s, found)) for s in found]
    return sorted(found, key=lambda s: -s.level_dbfs)


def assess(cap: Capture, commanded: float, tolerance_ppm: float | None = None) -> CheckReport:
    """Checks that need only one capture, so they also work on a recording."""
    if tolerance_ppm is None:
        tolerance_ppm = SPECS[cap.receiver].tolerance_ppm
    report = CheckReport(commanded, capture=cap)
    peak = peak_dbfs(cap)
    if peak < DEAD_DBFS:
        report.add("level", Verdict.INCONCLUSIVE, "the receiver returned no signal or noise")
        return report
    if peak > CLIP_DBFS:
        report.add(
            "level", Verdict.INCONCLUSIVE, f"{peak:.1f} dBFS is clipping; add attenuation"
        )
        return report
    carrier = dsp.find_carrier(cap.iq, cap.rate)
    if carrier.snr_db < MIN_SNR_DB:
        report.add("carrier", Verdict.FAIL, f"none within {0.4 * cap.rate / 1e3:.0f} kHz")
        return report
    _, track = dsp.frequency_track(cap.iq, cap.rate)
    measured = cap.freq_hz + float(np.mean(track))
    if is_own_clock(cap, measured, carrier.level_dbfs):
        report.add("carrier", Verdict.FAIL, "only a harmonic of the receiver's own clock")
        return report
    report.add(
        "carrier",
        Verdict.PASS,
        f"{carrier.level_dbfs:.1f} dBFS, {carrier.snr_db:.0f} dB above noise",
    )
    report.measured_hz = measured
    error = report.measured_hz - commanded
    ppm = error / commanded * 1e6
    report.add(
        "frequency",
        Verdict.PASS if abs(ppm) <= tolerance_ppm else Verdict.FAIL,
        f"{error / 1e3:+.3f} kHz ({ppm:+.2f} ppm, limit {tolerance_ppm:g})",
    )
    drift = float(np.ptp(track))
    report.add(
        "drift",
        graded(drift, DRIFT_PASS_HZ, DRIFT_FAIL_HZ),
        f"{drift:.1f} Hz peak to peak over {len(cap.iq) / cap.rate:.1f} s",
    )
    if carrier.band_snr_db < MIN_BAND_SNR_DB:
        for name in ("close-in noise", "phase jitter"):
            report.add(name, Verdict.INCONCLUSIVE, "signal too weak to judge")
        return report
    report.phase_noise_valid = True
    offsets, density = dsp.phase_noise(cap.iq, cap.rate)
    noise = dsp.level_between(offsets, density, *CLOSE_IN_BAND_HZ)
    report.add(
        "close-in noise",
        graded(noise, CLOSE_IN_PASS_DBC, CLOSE_IN_FAIL_DBC),
        f"{noise:.0f} dBc/Hz at 1 to 3 kHz, receiver included",
    )
    jitter = dsp.phase_jitter_deg(offsets, density, *JITTER_BAND_HZ)
    report.add(
        "phase jitter",
        graded(jitter, JITTER_PASS_DEG, JITTER_FAIL_DEG),
        f"{jitter:.2f} degrees rms from 1 to 500 kHz, receiver included",
    )
    return report


def check(
    rx: Receiver,
    freq: float,
    gain: float | None = None,
    seconds: float = 2,
    tolerance_ppm: float | None = None,
    scan_span: float = SCAN_SPAN_HZ,
) -> CheckReport:
    if gain is None:
        gain = auto_gain(rx, freq)
    report = assess(rx.capture(freq, RATE_HZ, seconds, gain), freq, tolerance_ppm)
    if report.measured_hz is None:
        if report.verdict is Verdict.FAIL:
            elsewhere = scan(rx, freq - scan_span / 2, freq + scan_span / 2)
            report.found_hz = next(
                (s.freq_hz for s in elsewhere if not s.own_clock and not s.own_copy), None
            )
        return report
    moved = rx.capture(freq, RATE_HZ, 0.1, gain, RETUNE_SHIFT_HZ)
    carrier = dsp.find_carrier(moved.iq, moved.rate)
    change = moved.freq_hz + carrier.freq_hz - report.measured_hz
    if carrier.snr_db >= MIN_SNR_DB and abs(change) < RETUNE_SHIFT_HZ / 2:
        report.add("retune", Verdict.PASS, "stays put when the receiver LO moves")
    else:
        report.add(
            "retune", Verdict.FAIL, "moves with the receiver LO: a receiver spur or a wandering VCO"
        )
    return report


def check_steps(freqs: Sequence[float]) -> None:
    """Refuse steps at which a synth that never moved could still be heard.

    It leaks spurs at multiples of its phase detector frequency from the output, so the steps
    must differ by something else.
    """
    span = f"{MIN_STEP_SPAN_HZ / 1e3:g} kHz"
    if max(freqs) - min(freqs) < MIN_STEP_SPAN_HZ:
        raise ValueError(f"steps must be at least {span} apart overall")
    apart = [math.remainder(freq - freqs[0], SYNTH_PFD_HZ) for freq in freqs]
    if max(apart) - min(apart) < MIN_STEP_SPAN_HZ:
        raise ValueError(
            f"these steps are all multiples of {SYNTH_PFD_HZ / 1e6:g} MHz apart, where a stuck "
            f"synth's own spurs would pass; move one by {span} or more, such as 5.7G 5.8G 5.87G"
        )


def steps(
    rx: Receiver,
    freqs: Sequence[float],
    tune: Callable[[float], None],
    gain: float | None = None,
    tolerance_ppm: float | None = None,
) -> StepReport:
    """Command several frequencies and test that one ppm error explains every result.

    The receiver LO is placed differently at alternate steps, so a spur that follows the
    receiver cannot pass for a synthesiser that follows its commands.
    """
    check_steps(freqs)
    if tolerance_ppm is None:
        tolerance_ppm = rx.spec.tolerance_ppm
    measured: list[tuple[float, float | None]] = []
    clipped = False
    for index, freq in enumerate(freqs):
        tune(freq)
        step_gain = auto_gain(rx, freq) if gain is None else gain
        cap = rx.capture(freq, RATE_HZ, 0.2, step_gain, RETUNE_SHIFT_HZ * (index % 2))
        clipped |= peak_dbfs(cap) > CLIP_DBFS
        value = None
        carrier = dsp.find_carrier(cap.iq, cap.rate)
        if carrier.snr_db >= MIN_SNR_DB:
            value = cap.freq_hz + float(np.mean(dsp.frequency_track(cap.iq, cap.rate)[1]))
            if is_own_clock(cap, value, carrier.level_dbfs):
                value = None
        measured.append((freq, value))
    if clipped:
        return StepReport(Verdict.INCONCLUSIVE, "clipping; add attenuation", None, measured)
    if any(value is None for _, value in measured):
        return StepReport(Verdict.FAIL, "no carrier at every commanded step", None, measured)
    commanded, actual = np.array(measured, dtype=float).T
    error = actual - commanded
    scale = float(error @ commanded / (commanded @ commanded))
    residual = float(np.abs(error - scale * commanded).max())
    followed = residual <= STEP_RESIDUAL_HZ and abs(scale * 1e6) <= tolerance_ppm
    return StepReport(
        Verdict.PASS if followed else Verdict.FAIL,
        f"common error {scale * 1e6:+.2f} ppm, worst residual {residual:.1f} Hz",
        scale * 1e6,
        measured,
    )
