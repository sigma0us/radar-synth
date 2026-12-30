"""Chirp mode for sweeps wider than one capture: takes a slice at a time and joins them."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from radar_synth.analysis import measure, stitch, sweeps
from radar_synth.radio.base import Capture, Receiver, ReceiverSpec
from radar_synth.view import frames
from radar_synth.view.schema import ChirpSettings, ViewSettings

GAIN_STEP_DB = 10
# Take another step unless that would come near clipping. The Pluto is quieter for it.
GAIN_ENOUGH_DBFS = measure.CLIP_DBFS - GAIN_STEP_DB - 2

type Payload = dict[str, Any]
type Progress = Callable[[int, int], None]  # slices captured, and slices in all


def can_show(spec: ReceiverSpec, chirp: ChirpSettings) -> bool:
    """Whether the receiver is fast enough to join slices of this sweep.

    Args:
        spec: The receiver.
        chirp: The sweep to show.

    Returns:
        False for a slower receiver, or a sweep that one slice would cover.
    """
    return spec.max_burst_rate_hz >= stitch.RATE_HZ and chirp.bandwidth_hz > stitch.MAX_STEP_HZ


@dataclass(frozen=True, slots=True)
class _Taken:
    captures: list[Capture]
    gain: float | None  # to use next time, or None to choose it again

    @property
    def peak_dbfs(self) -> float:
        return max(measure.peak_dbfs(cap) for cap in self.captures)


def _seconds(spec: ReceiverSpec, settings: ViewSettings) -> float:
    assert settings.chirp is not None  # noqa: S101 - ViewSettings checks this
    wanted = stitch.seconds_for(settings.chirp.expected(), settings.sweeps)
    return min(wanted, spec.max_burst_samples / stitch.RATE_HZ)


def _choose_gain(receiver: Receiver, freq_hz: float, seconds: float) -> float:
    gain = 0.0
    for step in range(0, measure.AUTO_GAIN_MAX_DB + 1, GAIN_STEP_DB):
        cap = receiver.burst(freq_hz, stitch.RATE_HZ, seconds, step)
        gain = cap.gain_db
        if measure.peak_dbfs(cap) >= GAIN_ENOUGH_DBFS:
            break
    return gain


def _take(
    receiver: Receiver,
    settings: ViewSettings,
    layout: stitch.Layout,
    gain: float | None,
    progress: Progress,
) -> _Taken:
    """Capture every slice at one gain, so that their levels compare."""
    count = len(layout.centres_hz)
    seconds = _seconds(receiver.spec, settings)
    progress(0, count)
    chosen = settings.gain_db if settings.gain_db is not None else gain
    if chosen is None:
        chosen = _choose_gain(receiver, layout.centres_hz[0], seconds)
    chosen = min(chosen, receiver.spec.max_gain_db)
    captures = []
    for done, centre in enumerate(layout.centres_hz, 1):
        captures.append(receiver.burst(centre, stitch.RATE_HZ, seconds, chosen))
        progress(done, count)
    peak = max(measure.peak_dbfs(cap) for cap in captures)
    if settings.gain_db is not None:
        return _Taken(captures, None)
    if peak > measure.CLIP_DBFS:  # Another slice is stronger than the one that set the gain.
        return _Taken(captures, max(0.0, chosen - GAIN_STEP_DB))
    return _Taken(captures, None if measure.gain_is_off(peak, chosen) else chosen)


def capture_frame(
    receiver: Receiver, settings: ViewSettings, gain: float | None, progress: Progress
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
    taken = _take(receiver, settings, layout, gain, progress)
    peak = taken.peak_dbfs
    frame = frames.chirp_header(settings, taken.captures[0].gain_db, peak)
    try:
        result = stitch.stitch(taken.captures, layout, chirp, settings.sweeps, settings.detail)
        frame |= {"found": True} | _describe(result, settings.chirp, len(taken.captures))
    except sweeps.NoSweepError as exc:
        frame |= {"found": False, "message": str(exc)}
    return frame, taken.gain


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
