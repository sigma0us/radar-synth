"""Chirp mode: captures a few sweeps, and turns one of them into a message for the browser."""

from typing import Any

from radar_synth.analysis import chirp_capture, measure, sweeps
from radar_synth.radio.base import Receiver, ReceiverSpec
from radar_synth.view import frames, wide
from radar_synth.view.schema import ChirpSettings, ViewSettings

type Payload = dict[str, Any]


def check(spec: ReceiverSpec, chirp: ChirpSettings) -> None:
    """Refuse a sweep that this receiver cannot show, in one capture or several.

    Args:
        spec: The receiver.
        chirp: The sweep to show.

    Raises:
        ValueError: If the sweep is too wide for the receiver, or out of its range.
    """
    chirp_capture.check(spec, chirp.expected())


def capture_frame(
    receiver: Receiver,
    settings: ViewSettings,
    gain: float | None,
    progress: chirp_capture.Progress = lambda _done, _count: None,
) -> tuple[Payload, float | None]:
    """Capture some sweeps, and describe the first whole one or the average of several.

    Args:
        receiver: The radio.
        settings: The view, in chirp mode.
        gain: The automatic gain in use, or None to choose it.
        progress: Told after every slice of a sweep too wide for one capture. May raise to
            give up.

    Returns:
        The message, and the automatic gain to use next time. ``found`` is false, with a
        ``message`` for the user, if the capture does not hold the sweep.
    """
    assert settings.chirp is not None  # noqa: S101 - ViewSettings checks this
    chirp = settings.chirp.expected()
    if chirp_capture.needs_slices(receiver.spec, chirp):
        return wide.capture_frame(receiver, settings, gain, progress)
    chosen = settings.gain_db if settings.gain_db is not None else gain
    cap = chirp_capture.capture(receiver, chirp, settings.sweeps, chosen)
    peak = measure.peak_dbfs(cap)
    keep = settings.gain_db is None and not measure.gain_is_off(peak, cap.gain_db)
    frame = frames.chirp_header(settings, cap.gain_db, peak)
    try:
        sweep = sweeps.find(cap, chirp)
        frame |= {"found": True} | _describe(sweep, settings)
    except sweeps.NoSweepError as exc:
        frame |= {"found": False, "message": str(exc)}
    return frame, cap.gain_db if keep else None


def _describe(sweep: sweeps.Sweep, settings: ViewSettings) -> Payload:
    count = min(settings.sweeps, sweep.count)
    result = sweeps.measure(sweep, count, settings.detail)
    span = chirp_capture.span_hz(sweep.chirp)
    picture = sweeps.time_frequency(sweep, span, count, settings.detail)
    return {
        "map": frames.chirp_map(
            picture.level_db, picture.start_hz, picture.step_hz, sweeps.period_s(sweep.chirp)),
        "peak_db": float(picture.level_db.max()),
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
