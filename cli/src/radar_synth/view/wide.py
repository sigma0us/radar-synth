"""Chirp mode for sweeps wider than one capture: takes a slice at a time and joins them."""

from typing import Any

from radar_synth.analysis import chirp_capture, measure, stitch, sweeps
from radar_synth.radio.base import Receiver
from radar_synth.view import frames
from radar_synth.view.schema import ChirpSettings, ViewSettings

type Payload = dict[str, Any]


def _next_gain(taken: chirp_capture.Slices, settings: ViewSettings) -> float | None:
    """The automatic gain to use next time, or None to choose it again."""
    if settings.gain_db is not None:
        return None
    if taken.peak_dbfs > measure.CLIP_DBFS:  # Another slice is stronger than the first.
        return max(0.0, taken.gain - chirp_capture.GAIN_STEP_DB)
    return None if measure.gain_is_off(taken.peak_dbfs, taken.gain) else taken.gain


def capture_frame(
    receiver: Receiver,
    settings: ViewSettings,
    gain: float | None,
    progress: chirp_capture.Progress,
) -> tuple[Payload, float | None]:
    """Capture every slice of a sweep and join them.

    Args:
        receiver: The radio.
        settings: The view, in chirp mode.
        gain: The automatic gain in use, or None to choose it.
        progress: Told after every slice. May raise to give up.

    Returns:
        The message, and the automatic gain to use next time. ``found`` is false, with a
        ``message`` for the user, if the captures do not hold the sweep.
    """
    assert settings.chirp is not None  # noqa: S101 - ViewSettings checks this
    chirp = settings.chirp.expected()
    layout = stitch.plan(chirp)
    chosen = settings.gain_db if settings.gain_db is not None else gain
    taken = chirp_capture.capture_slices(
        receiver, chirp, layout, settings.sweeps, chosen, progress)
    frame = frames.chirp_header(settings, taken.captures[0].gain_db, taken.peak_dbfs)
    try:
        result = stitch.stitch(taken.captures, layout, chirp, settings.sweeps, settings.detail)
        frame |= {"found": True} | _describe(result, settings.chirp, len(taken.captures))
    except sweeps.NoSweepError as exc:
        frame |= {"found": False, "message": str(exc)}
    return frame, _next_gain(taken, settings)


def _describe(result: stitch.Stitched, chirp: ChirpSettings, count: int) -> Payload:
    start, stop = chirp.start_hz, chirp.start_hz + chirp.bandwidth_hz
    end = stop if result.complete else result.seen_to_hz
    note = None if result.complete else (
        f"The sweep was only followed up to {end / 1e6:.0f} MHz, not {stop / 1e6:.0f} MHz.")
    levels = result.levels_dbfs
    return {
        "map": frames.chirp_map(
            result.level_db, result.start_hz, result.step_hz, result.period_s),
        "peak_db": float(result.level_db.max()),
        "averaged": result.averaged,
        "slices": count,
        "note": note,
        "level": {
            "freq_hz": [round(float(f)) for f in result.level_freqs_hz],
            "db": [round(float(v), 2) for v in levels],
        },
        "readings": {
            "start_hz": start,
            "stop_hz": end,
            "period_s": result.period_s,
            "rate_hz_per_s": result.rate_hz_per_s,
            "pauses_s": max(0.0, result.period_s - sweeps.period_s(chirp.expected())),
            "level_dbfs": round(float(levels.mean()), 1),
        },
    }
