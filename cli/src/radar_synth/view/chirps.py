"""Chirp mode: captures a few sweeps, and turns one of them into a message for the browser."""

import base64
from typing import Any

import numpy as np

from radar_synth.analysis import dsp, measure, sweeps
from radar_synth.radio.base import SYNTH_REFERENCE_PPM, Capture, Receiver, ReceiverSpec
from radar_synth.view.schema import ChirpSettings, ViewSettings

RATES_HZ = (2e6, 4e6, 8e6, 20e6)
SPAN_FACTOR = 1.5  # shows the dip after a sawtooth's jump, about a quarter of the bandwidth
GAIN_STEP_DB = 10
MAP_DEPTH_DB = 100  # below the strongest point; anything weaker is shown as this
COUNTS = 255  # largest value of a byte

type Payload = dict[str, Any]


def _span(chirp: ChirpSettings) -> float:
    return SPAN_FACTOR * chirp.bandwidth_hz


def rate_for(spec: ReceiverSpec, chirp: ChirpSettings) -> float:
    """Lowest sample rate that covers a sweep and the space shown beside it.

    Args:
        spec: The receiver.
        chirp: The sweep to show.

    Returns:
        The rate for ``Receiver.burst``.

    Raises:
        ValueError: If the sweep is too wide for the receiver, or out of its range.
    """
    middle = chirp.middle_hz
    if not spec.rf_min_hz <= middle <= spec.rf_max_hz:
        raise ValueError(f"The chirp is outside this {spec.title}'s range.")
    # Both references may be off. Allow for the synth's; the span has room for the receiver's.
    slack = 2 * middle * SYNTH_REFERENCE_PPM / 1e6
    offered = [rate for rate in RATES_HZ if rate <= spec.max_burst_rate_hz]
    for rate in offered:
        if rate * dsp.USABLE_FRACTION >= _span(chirp) + slack:
            return rate
    widest = (offered[-1] * dsp.USABLE_FRACTION - slack) / SPAN_FACTOR
    raise ValueError(f"The {spec.title} can show sweeps up to {widest / 1e6:.1f} MHz wide.")


def seconds_for(chirp: ChirpSettings, count: int) -> float:
    """How long to capture, to be sure of so many whole sweeps."""
    return sweeps.periods_for(count) * sweeps.period_s(chirp.expected())


def sweeps_that_fit(spec: ReceiverSpec, chirp: ChirpSettings, wanted: int) -> int:
    """How many sweeps to average, when the receiver's memory may not hold all that are wanted."""
    longest = spec.max_burst_samples / rate_for(spec, chirp)
    fit = int(longest / sweeps.period_s(chirp.expected()) - sweeps.SPARE_PERIODS)
    return max(1, min(wanted, fit))


def _burst(receiver: Receiver, chirp: ChirpSettings, gain: float, wanted: int = 1) -> Capture:
    spec = receiver.spec
    seconds = seconds_for(chirp, sweeps_that_fit(spec, chirp, wanted))
    return receiver.burst(chirp.middle_hz, rate_for(spec, chirp), seconds, gain)


def _capture(receiver: Receiver, settings: ViewSettings, gain: float | None) -> Capture:
    """Capture at the gain asked for, the gain found last time, or else a newly chosen one."""
    assert settings.chirp is not None  # noqa: S101 - ViewSettings checks this
    chosen = settings.gain_db if settings.gain_db is not None else gain
    if chosen is not None:
        gain = min(chosen, receiver.spec.max_gain_db)
        return _burst(receiver, settings.chirp, gain, settings.sweeps)
    for step in range(0, measure.AUTO_GAIN_MAX_DB + 1, GAIN_STEP_DB):
        cap = _burst(receiver, settings.chirp, step)
        if measure.peak_dbfs(cap) >= measure.AUTO_GAIN_TARGET_DBFS:
            break
    if settings.sweeps > 1:  # The gain was chosen on short captures, which are quicker.
        return _burst(receiver, settings.chirp, cap.gain_db, settings.sweeps)
    return cap


def capture_frame(
    receiver: Receiver, settings: ViewSettings, gain: float | None
) -> tuple[Payload, float | None]:
    """Capture some sweeps, and describe the first whole one or the average of several.

    Args:
        receiver: The radio.
        settings: The view, in chirp mode.
        gain: The automatic gain in use, or None to choose it.

    Returns:
        The message, and the automatic gain to use next time. ``found`` is false, with a
        ``message`` for the user, if the capture does not hold the sweep.
    """
    assert settings.chirp is not None  # noqa: S101 - ViewSettings checks this
    cap = _capture(receiver, settings, gain)
    peak = measure.peak_dbfs(cap)
    keep = settings.gain_db is None and not measure.gain_is_off(peak, cap.gain_db)
    frame: Payload = {
        "chirp": settings.chirp.model_dump(),
        "sweeps": settings.sweeps,
        "detail": settings.detail,
        "gain_db": cap.gain_db,
        "peak_dbfs": round(peak, 1),
        "clipped": peak > measure.CLIP_DBFS,
    }
    try:
        sweep = sweeps.find(cap, settings.chirp.expected())
        frame |= {"found": True} | _describe(sweep, settings, _span(settings.chirp))
    except sweeps.NoSweepError as exc:
        frame |= {"found": False, "message": str(exc)}
    return frame, cap.gain_db if keep else None


def _describe(sweep: sweeps.Sweep, settings: ViewSettings, span_hz: float) -> Payload:
    count = min(settings.sweeps, sweep.count)
    result = sweeps.measure(sweep, count, settings.detail)
    picture = sweeps.time_frequency(sweep, span_hz, count, settings.detail)
    peak = float(picture.level_db.max())
    low, step = peak - MAP_DEPTH_DB, MAP_DEPTH_DB / COUNTS
    counts = np.clip(np.round((picture.level_db - low) / step), 0, COUNTS).astype(np.uint8)
    rows, columns = counts.shape
    return {
        "map": {
            "start_hz": picture.start_hz,
            "step_hz": picture.step_hz,
            "duration_s": sweeps.period_s(sweep.chirp),
            "rows": rows,
            "columns": columns,
            "low_db": low,
            "db_per_count": step,
            "levels": base64.b64encode(counts.tobytes()).decode(),
        },
        "peak_db": peak,
        "averaged": count,
        "error": {
            "time_s": [round(float(t), 9) for t in result.times_s],
            "hz": [round(float(e)) for e in result.error_hz],
        },
        "level": {
            "freq_hz": [round(float(f)) for f in result.level_freqs_hz],
            "db": [round(float(v), 2) for v in result.level_db],
        },
        "readings": {
            "start_hz": round(sweep.start_hz),
            "stop_hz": round(sweep.stop_hz),
            "period_s": sweep.period_s,
            "rate_hz_per_s": sweep.rate_hz_per_s,
            "averaged_s": result.averaged_s,
            "straightness_hz": round(result.straightness_hz),
            "settling_s": result.settling_s,
            "settled_within_hz": round(result.settled_within_hz),
            "dip_hz": None if result.dip_hz is None else round(result.dip_hz),
            "level_dbfs": round(result.level_dbfs, 1),
        },
    }
