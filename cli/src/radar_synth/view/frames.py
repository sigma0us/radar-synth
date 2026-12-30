"""Turn captures and reports into messages for the browser. No hardware or network access."""

import base64
from typing import Any

import numpy as np
from numpy.typing import NDArray

from radar_synth.analysis import dsp, measure
from radar_synth.analysis.measure import CheckReport, Signal, StepReport
from radar_synth.radio.base import PLUTO, Capture
from radar_synth.view.live import PhaseNoise, Reading
from radar_synth.view.schema import ViewSettings

RATES_HZ = (0.5e6, 2e6, 4e6, 8e6)
MAX_TRACE_POINTS = 1600
MAX_SWEEP_POINTS = 2400
PHASE_NOISE_POINTS = 160
SPOT_OFFSETS_HZ = (1e3, 1e4, 1e5)
MAP_DEPTH_DB = 100  # below the strongest point; anything weaker is shown as this
COUNTS = 255  # largest value of a byte
SPOT_WIDTH = 0.1  # fraction of the offset averaged on each side
# The synth's reference is 100 MHz, so its spurs sit at multiples of that from the carrier.
SYNTH_REFERENCE_HZ = 100e6

type Payload = dict[str, Any]


def rate_for(span_hz: float) -> float:
    """Lowest sample rate whose usable band covers a span."""
    return next(rate for rate in RATES_HZ if rate * dsp.USABLE_FRACTION >= span_hz)


def reduce_peaks(
    freqs: NDArray[np.float64], level: NDArray[np.float64], limit: int
) -> tuple[float, float, NDArray[np.float64]]:
    """Shrink an evenly spaced trace for display, keeping the highest value in each group.

    Args:
        freqs: Evenly spaced frequencies.
        level: Level at each frequency.
        limit: Most points to return.

    Returns:
        Centre of the first group, spacing between groups, and the level of each group.
    """
    size = -(-len(level) // limit)
    spacing = float(freqs[1] - freqs[0]) if len(freqs) > 1 else 1.0
    starts = np.arange(0, len(level), size)
    first = float(freqs[0]) + (size - 1) / 2 * spacing
    return first, size * spacing, np.maximum.reduceat(level, starts)


def _rounded(values: NDArray[np.float64], digits: int = 1) -> list[float]:
    return [round(float(value), digits) for value in values]


def _trace(cap: Capture, settings: ViewSettings, display_hz: float) -> Payload:
    shift = (cap.freq_hz - display_hz) / cap.rate
    iq = cap.iq * np.exp(2j * np.pi * shift * np.arange(len(cap.iq))) if shift else cap.iq
    freqs, level = dsp.spectrum(iq, cap.rate, settings.rbw_hz / dsp.WINDOW_ENBW_BINS)
    shown = np.abs(freqs) <= settings.span_hz / 2
    start, step, reduced = reduce_peaks(freqs[shown], level[shown], MAX_TRACE_POINTS)
    return {"start_hz": start, "step_hz": step, "db": _rounded(reduced)}


def phase_noise(noise: PhaseNoise) -> Payload:
    """An averaged phase noise curve, thinned evenly on a logarithmic axis."""
    offsets, density = noise.offsets_hz, noise.density_db
    edges = np.geomspace(offsets[0], offsets[-1], PHASE_NOISE_POINTS + 1)
    group = np.clip(np.searchsorted(edges, offsets, side="right") - 1, 0, PHASE_NOISE_POINTS - 1)
    count = np.bincount(group, minlength=PHASE_NOISE_POINTS)
    filled = count > 0
    power = np.bincount(group, 10 ** (density / 10), PHASE_NOISE_POINTS)[filled] / count[filled]
    centre = np.bincount(group, offsets, PHASE_NOISE_POINTS)[filled] / count[filled]
    spots = [
        {
            "offset_hz": spot,
            "dbc_hz": round(
                dsp.level_between(
                    offsets, density, (1 - SPOT_WIDTH) * spot, (1 + SPOT_WIDTH) * spot
                ),
                1,
            ),
        }
        for spot in SPOT_OFFSETS_HZ
    ]
    return {
        "offset_hz": _rounded(centre),
        "dbc_hz": _rounded(10 * np.log10(power)),
        "spots": spots,
        "snapshots": noise.snapshots,
        "uncertainty_db": round(noise.uncertainty_db, 2),
        "jitter_deg": round(dsp.phase_jitter_deg(offsets, density, *measure.JITTER_BAND_HZ), 2),
    }


def _spurs(cap: Capture) -> list[Payload]:
    return [
        {"offset_hz": spur.offset_hz, "dbc": round(spur.dbc, 1)}
        for spur in dsp.find_spurs(cap.iq, cap.rate)
    ]


def live_frame(
    cap: Capture, settings: ViewSettings, reading: Reading | None, display_hz: float
) -> Payload:
    """What one capture shows, apart from the phase noise average.

    Args:
        cap: The capture.
        settings: The view it was taken for.
        reading: The signal in it, if any.
        display_hz: The frequency to put at the middle of the trace.

    Returns:
        The message. Its carrier is None when there is no signal.
    """
    peak = measure.peak_dbfs(cap)
    clipped = peak > measure.CLIP_DBFS
    return {
        **settings.model_dump(include={"centre_hz", "span_hz", "rbw_hz"}),
        "display_hz": round(display_hz, 1),
        "following": "off",
        "gain_db": cap.gain_db,
        "peak_dbfs": round(peak, 1),
        "clipped": clipped,
        "trace": _trace(cap, settings, display_hz),
        "carrier": _carrier(reading, settings.centre_hz) if reading else None,
        "phase_noise": None,
        "spurs": _spurs(cap) if reading and not clipped else [],
    }


def _carrier(reading: Reading, expected_hz: float) -> Payload:
    return {
        "freq_hz": round(reading.freq_hz, 1),
        "offset_hz": round(reading.freq_hz - expected_hz, 1),
        "ppm": round(reading.ppm, 3),
        "level_dbfs": round(reading.level_dbfs, 1),
        "snr_db": round(reading.snr_db, 1),
        "own_clock": reading.own_clock,
    }


def check_result(report: CheckReport) -> Payload:
    """The lock check's verdict, with the limit behind each line."""
    return {
        "verdict": report.verdict,
        "meaning": measure.MEANINGS[report.verdict],
        "commanded_hz": report.commanded_hz,
        "measured_hz": report.measured_hz,
        "found_hz": report.found_hz,
        "checks": [
            {
                "name": check.name,
                "verdict": check.verdict,
                "detail": check.detail,
                "limit": measure.LIMITS[check.name],
            }
            for check in report.checks
        ],
    }


def step_result(report: StepReport) -> Payload:
    """The step test's verdict and each measured frequency."""
    return {
        "verdict": report.verdict,
        "detail": report.detail,
        "measured": [
            {
                "commanded_hz": commanded,
                "error_hz": None if value is None else round(value - commanded, 1),
            }
            for commanded, value in report.measured
        ],
    }


def sweep_points(
    cap: Capture, start: float, stop: float
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """One slice of a wide sweep, reduced for display and kept within the range."""
    slices = max(1.0, (stop - start) / (cap.rate * dsp.USABLE_FRACTION))
    freqs, level = dsp.spectrum(cap.iq, cap.rate)
    first, step, reduced = reduce_peaks(freqs, level, int(MAX_SWEEP_POINTS / slices) + 1)
    absolute = cap.freq_hz + first + step * np.arange(len(reduced))
    inside = (absolute >= start) & (absolute <= stop)
    return absolute[inside], reduced[inside]


def sweep_trace(freqs: NDArray[np.float64], level: NDArray[np.float64]) -> Payload:
    """The sweep so far, in order of frequency."""
    order = np.argsort(freqs)
    return {"freq_hz": _rounded(freqs[order], 0), "db": _rounded(level[order])}


def _is_reference_spur(offset: float) -> bool:
    multiple = round(offset / SYNTH_REFERENCE_HZ)
    return (
        multiple != 0
        and abs(offset / (multiple * SYNTH_REFERENCE_HZ) - 1) * 1e6 <= PLUTO.tolerance_ppm
    )


def sweep_signals(signals: list[Signal]) -> list[Payload]:
    """Signals found by a sweep, relative to the strongest that is not the receiver's own."""
    main = next((s for s in signals if not s.own_clock), None)
    if main is None:
        return []
    return [
        {
            "freq_hz": round(s.freq_hz),
            "level_dbfs": round(s.level_dbfs, 1),
            "dbc": round(s.level_dbfs - main.level_dbfs, 1),
            "clipped": s.clipped,
            "own_clock": s.own_clock,
            "own_copy": s.own_copy,
            "reference_spur": _is_reference_spur(s.freq_hz - main.freq_hz),
        }
        for s in signals
    ]


def chirp_header(settings: ViewSettings, gain_db: float, peak: float) -> Payload:
    """What every chirp mode message says about its capture, found or not."""
    assert settings.chirp is not None  # noqa: S101 - ViewSettings checks this
    return {
        "chirp": settings.chirp.model_dump(),
        "sweeps": settings.sweeps,
        "detail": settings.detail,
        "gain_db": gain_db,
        "peak_dbfs": round(peak, 1),
        "clipped": peak > measure.CLIP_DBFS,
    }


def chirp_map(
    level_db: NDArray[np.float64], start_hz: float, step_hz: float, duration_s: float
) -> Payload:
    """Pack a picture of level against frequency and time, at a byte for each point."""
    low, step = float(level_db.max()) - MAP_DEPTH_DB, MAP_DEPTH_DB / COUNTS
    counts = np.clip(np.round((level_db - low) / step), 0, COUNTS).astype(np.uint8)
    rows, columns = counts.shape
    return {
        "start_hz": start_hz,
        "step_hz": step_hz,
        "duration_s": duration_s,
        "rows": rows,
        "columns": columns,
        "low_db": low,
        "db_per_count": step,
        "levels": base64.b64encode(counts.tobytes()).decode(),
    }
