"""Judges a repeating chirp: does the synth sweep as it was told to?"""

from dataclasses import dataclass, field, replace

import numpy as np

from radar_synth.analysis import chirp_capture, measure, stitch, sweeps
from radar_synth.analysis.measure import Check, Verdict, graded, worst
from radar_synth.analysis.sweeps import Floats
from radar_synth.radio.base import Capture, RadioError, Receiver, ReceiverSpec
from radar_synth.synth.chirp import Chirp

ATTEMPTS = 3
DEFAULT_AVERAGE = 64
ROUNDING = 0.01  # of the bandwidth, by which the synth's steps may miss what was asked for
MIN_BANDWIDTH_HZ = 100e3 * (1 - ROUNDING)

# Pass limits, then fail limits. Marginal lies between.
TIMING_S = 100e-9  # added to the reference limits; the board was within 10 ns
TIMING_FAIL_FACTOR = 10
RATE_LIMITS = (0.005, 0.02)  # the board was within 0.1%
STRAIGHTNESS_LIMITS = (0.001, 0.005)  # of the bandwidth, rms; the board was within 0.04%
SETTLING_LIMITS_S = (30e-6, 50e-6)  # the board took 15 to 25 us
WRONG_PERIOD = 0.005  # further out than this, and too far for ``sweeps.find``
SAME_PERIOD = 0.003  # what two captures of one chirp may differ by

# A faster sawtooth may pass the first join before it settles. In simulation, good ones were lost
# from 650 MHz/ms up; a real board may settle more slowly.
MAX_JOINED_HZ_PER_S = 500e9

MEANINGS = {
    Verdict.PASS: "the synth sweeps as it was told to",
    Verdict.WARN: "marginal",
    Verdict.INCONCLUSIVE: "nothing wrong was found, but not everything could be checked",
    Verdict.FAIL: "the synth does not sweep as it was told to",
}

type Trace = tuple[Floats, Floats]


@dataclass(frozen=True, slots=True)
class ChirpReport:
    """What was found, and what it means."""

    chirp: Chirp
    gain_db: float
    checks: list[Check]
    peak_dbfs: float
    readings: dict[str, float | None] = field(default_factory=dict)
    error: Trace | None = field(default=None, repr=False)  # s into the sweep, and Hz off the line
    level: Trace | None = field(default=None, repr=False)  # Hz, and dBFS

    @property
    def verdict(self) -> Verdict:
        """The worst of the checks."""
        return worst(check.verdict for check in self.checks)


def _bandwidth(chirp: Chirp) -> float:
    return chirp.stop_hz - chirp.start_hz


def _refuse(spec: ReceiverSpec, chirp: Chirp) -> None:
    if _bandwidth(chirp) < MIN_BANDWIDTH_HZ:
        raise ValueError(f"a sweep of {_bandwidth(chirp) / 1e3:.3g} kHz is too narrow to judge; "
                         "it needs 100 kHz")
    chirp_capture.check(spec, chirp)
    if chirp.stop_hz - ROUNDING * _bandwidth(chirp) > spec.rf_max_hz:
        raise ValueError(f"the sweep must end at {spec.rf_max_hz / 1e6:g} MHz or below, the top of "
                         f"this {spec.title}'s range")


def _level(peak_dbfs: float) -> Check:
    if peak_dbfs < measure.DEAD_DBFS:
        return Check("level", Verdict.INCONCLUSIVE, "the receiver returned no signal or noise")
    if peak_dbfs > measure.CLIP_DBFS:
        return Check("level", Verdict.INCONCLUSIVE, f"{peak_dbfs:.1f} dBFS is clipping; add "
                     "attenuation, or lower --gain")
    return Check("level", Verdict.PASS, f"peak {peak_dbfs:.1f} dBFS, so not clipping")


def _start(spec: ReceiverSpec, chirp: Chirp, start_hz: float) -> Check:
    error = start_hz - chirp.start_hz
    ppm = error / chirp.start_hz * 1e6
    return Check("start", Verdict.PASS if abs(ppm) <= spec.tolerance_ppm else Verdict.FAIL,
                 f"{error / 1e3:+.1f} kHz ({ppm:+.2f} ppm, limit {spec.tolerance_ppm:g})")


def _sweep_time(spec: ReceiverSpec, chirp: Chirp, period_s: float) -> Check:
    expected = sweeps.period_s(chirp)
    limit = expected * spec.tolerance_ppm / 1e6 + TIMING_S
    error = period_s - expected
    return Check("sweep time", graded(abs(error), limit, TIMING_FAIL_FACTOR * limit),
                 f"repeats every {period_s * 1e6:.3f} us, {round(error * 1e9) + 0:+d} ns "
                 f"(limit {limit * 1e9:.0f})")


def _rate(chirp: Chirp, rate_hz_per_s: float) -> Check:
    error = rate_hz_per_s / chirp.rate_hz_per_s - 1
    return Check("rate", graded(abs(error), *RATE_LIMITS),
                 f"{rate_hz_per_s / 1e9:.4g} MHz/ms, {error:+.2%} (limit {RATE_LIMITS[0]:.1%})")


def _straightness(chirp: Chirp, off_hz: float) -> Check:
    share = off_hz / _bandwidth(chirp)
    return Check("straightness", graded(share, *STRAIGHTNESS_LIMITS),
                 f"{off_hz / 1e3:.3g} kHz rms off the line, {share:.3%} of the bandwidth "
                 f"(limit {STRAIGHTNESS_LIMITS[0]:.1%})")


def _settling_s(chirp: Chirp, result: sweeps.Measurement) -> float:
    """How long the jump, or the slower of a triangle's two turns, disturbs the line."""
    if result.settling_s is not None:
        return result.settling_s
    into = np.mod(result.times_s, chirp.time_s)
    outside = np.abs(result.error_hz) > result.settled_within_hz
    late = into[outside & (into < sweeps.SETTLED[1] * chirp.time_s)]
    return float(late.max()) if len(late) else 0.0


def _settling(settling_s: float, within_hz: float) -> Check:
    return Check("settling", graded(settling_s, *SETTLING_LIMITS_S),
                 f"within {within_hz / 1e3:.3g} kHz after {settling_s * 1e6:.0f} us "
                 f"(limit {SETTLING_LIMITS_S[0] * 1e6:g})")


def _judge(spec: ReceiverSpec, sweep: sweeps.Sweep, average: int) -> ChirpReport:
    chirp, count = sweep.chirp, min(average, sweep.count)
    result = sweeps.measure(sweep, count)
    settling_s, peak = _settling_s(chirp, result), measure.peak_dbfs(sweep.cap)
    checks = [
        _level(peak),
        _start(spec, chirp, sweep.start_hz),
        _sweep_time(spec, chirp, sweep.period_s),
        _rate(chirp, sweep.rate_hz_per_s),
        _straightness(chirp, result.straightness_hz),
        _settling(settling_s, result.settled_within_hz),
    ]
    readings = {
        "start_hz": sweep.start_hz,
        "stop_hz": sweep.stop_hz,
        "period_s": sweep.period_s,
        "rate_hz_per_s": sweep.rate_hz_per_s,
        "straightness_hz": result.straightness_hz,
        "settling_s": settling_s,
        "dip_hz": result.dip_hz,
        "level_dbfs": result.level_dbfs,
        "level_varies_db": float(np.ptp(result.level_db)),
        "averaged": count,
    }
    return ChirpReport(chirp, sweep.cap.gain_db, checks, peak, readings,
                       (result.times_s, result.error_hz), (result.level_freqs_hz, result.level_db))


def _judge_joined(
    spec: ReceiverSpec, chirp: Chirp, taken: chirp_capture.Slices, joined: stitch.Stitched
) -> ChirpReport:
    reach = Check("reach", Verdict.PASS, "followed to its end")
    if not joined.complete:
        reach = Check("reach", Verdict.FAIL, f"followed only up to {joined.seen_to_hz / 1e6:.0f} "
                      f"MHz, not {chirp.stop_hz / 1e6:.0f} MHz")
    timing = [] if chirp.recalibrate_hz else [_sweep_time(spec, chirp, joined.period_s)]
    line = Check("line", Verdict.INCONCLUSIVE, f"start, straightness and settling are not measured "
                 f"over about {stitch.MAX_STEP_HZ / 1e6:g} MHz")
    checks = [_level(taken.peak_dbfs), reach, *timing, _rate(chirp, joined.rate_hz_per_s), line]
    levels = joined.levels_dbfs
    readings = {
        "seen_to_hz": joined.seen_to_hz,
        "period_s": joined.period_s,
        "pauses_s": max(0.0, joined.period_s - sweeps.period_s(chirp)),
        "rate_hz_per_s": joined.rate_hz_per_s,
        "level_dbfs": float(np.median(levels)),
        "level_varies_db": float(np.ptp(levels)),
        "averaged": joined.averaged,
    }
    return ChirpReport(chirp, taken.captures[0].gain_db, checks, taken.peak_dbfs, readings,
                       level=(joined.level_freqs_hz, levels))


def _explain(captures: list[Capture], chirp: Chirp) -> Check:
    """Say why no capture held the sweep.

    Raises:
        RadioError: If it looks like the receiver's fault.
    """
    seen = [found for cap in captures if (found := sweeps.repetition(cap, chirp))]
    if len(seen) == len(captures):
        periods, step = [found.period_s for found in seen], seen[0].step_s
        period, expected = float(np.median(periods)), sweeps.period_s(chirp)
        if (np.ptp(periods) <= SAME_PERIOD * expected + step
                and abs(period - expected) > WRONG_PERIOD * expected + step):
            return Check("sweep time", Verdict.FAIL, f"repeats every {period * 1e6:.4g} us, not "
                         f"{expected * 1e6:.4g} us ({period / expected - 1:+.1%})")
    if any(not found.even for found in seen):
        raise RadioError("the sweeps are unevenly spaced, so the receiver probably lost samples; "
                         "try again")
    return Check("sweep", Verdict.FAIL, f"no matching sweep in {len(captures)} captures; check "
                 "that output A is the one connected to the radio")


def _not_joined(chirp: Chirp) -> Check:
    if not chirp.triangle and chirp.rate_hz_per_s > MAX_JOINED_HZ_PER_S:
        return Check("sweep", Verdict.INCONCLUSIVE, "no matching sweep, but one this wide cannot "
                     f"always be followed over {MAX_JOINED_HZ_PER_S / 1e9:g} MHz/ms; try a longer "
                     "--time")
    return Check("sweep", Verdict.FAIL, f"no matching sweep in {ATTEMPTS} attempts; check that "
                 "output A is the one connected to the radio")


def _run_joined(rx: Receiver, chirp: Chirp, gain: float | None, average: int) -> ChirpReport:
    layout, automatic = stitch.plan(chirp), gain is None
    for _ in range(ATTEMPTS):
        taken = chirp_capture.capture_slices(rx, chirp, layout, average, gain)
        gain, level = taken.gain, _level(taken.peak_dbfs)
        report = ChirpReport(chirp, gain, [level], taken.peak_dbfs)
        if level.verdict is not Verdict.PASS:
            if not automatic or gain <= 0:
                return report
            gain = max(0.0, gain - chirp_capture.GAIN_STEP_DB)  # set on the first slice only
            continue
        try:
            joined = stitch.stitch(taken.captures, layout, chirp, average)
        except sweeps.NoSweepError:
            report = replace(report, checks=[level, _not_joined(chirp)])
            continue
        return _judge_joined(rx.spec, chirp, taken, joined)
    return report


def _run_whole(rx: Receiver, chirp: Chirp, gain: float | None, average: int) -> ChirpReport:
    captures = []
    for _ in range(ATTEMPTS):
        cap = chirp_capture.capture(rx, chirp, average, gain)
        gain, peak = cap.gain_db, measure.peak_dbfs(cap)
        level = _level(peak)
        report = ChirpReport(chirp, gain, [level], peak)
        if level.verdict is not Verdict.PASS:
            return report
        try:
            sweep = sweeps.find(cap, chirp)
        except sweeps.SteadyError:
            steady = Check("sweep", Verdict.FAIL, "the signal is steady, not a chirp")
            return replace(report, checks=[level, steady])
        except sweeps.NoSweepError:
            captures.append(cap)
            continue
        # A short gap can pass for a sweep with the wrong start and rate.
        repeated = sweeps.repetition(cap, chirp)
        if repeated is None or repeated.even:
            return _judge(rx.spec, sweep, average)
        captures.append(cap)
    return replace(report, checks=[level, _explain(captures, chirp)])


def _too_weak(report: ChirpReport, gain: float | None) -> bool:
    """Whether noise may be to blame for a fault, and more gain would tell."""
    return (gain is not None and gain < measure.AUTO_GAIN_MAX_DB
            and report.peak_dbfs < measure.AUTO_GAIN_TARGET_DBFS
            and report.verdict in (Verdict.FAIL, Verdict.WARN))


def run(
    rx: Receiver, chirp: Chirp, gain: float | None = None, average: int = DEFAULT_AVERAGE
) -> ChirpReport:
    """Capture a chirp and judge it.

    Args:
        rx: The radio.
        chirp: What the synth says it is doing.
        gain: Receive gain in dB, or None to choose it.
        average: Sweeps to average, as far as the radio's memory holds them.

    Returns:
        The report. A sweep too wide for one capture is never passed outright, and one too weak
        for the gain asked for is never failed.

    Raises:
        ValueError: If this radio cannot judge the chirp.
        RadioError: If the radio seems to have lost samples every time.
    """
    _refuse(rx.spec, chirp)
    attempt = _run_joined if chirp_capture.needs_slices(rx.spec, chirp) else _run_whole
    report = attempt(rx, chirp, gain, average)
    if _too_weak(report, gain):
        weak = Check("level", Verdict.INCONCLUSIVE, f"peak {report.peak_dbfs:.1f} dBFS is too weak "
                     "to tell a fault from noise; raise --gain, or leave it out")
        return replace(report, checks=[weak])
    return report
