"""One-page picture of a capture."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.figure import Figure

from radar_synth.analysis import dsp
from radar_synth.analysis.chirp_check import STRAIGHTNESS_LIMITS, ChirpReport
from radar_synth.analysis.sweeps import SETTLED
from radar_synth.radio.base import Capture

MIN_LEVEL_SPAN_DB = 6  # so that noise does not look like a slope
LINE = {"color": "#1f5fa8", "linewidth": 1}


def save_plot(cap: Capture, commanded: float, path: Path) -> None:
    fig, (top, middle, bottom) = plt.subplots(3, 1, figsize=(9, 10), layout="constrained")
    freqs, level = dsp.spectrum(cap.iq, cap.rate)
    top.plot((freqs + cap.freq_hz - commanded) / 1e3, level, **LINE)
    top.set(
        title=f"Spectrum around {commanded / 1e6:.6g} MHz",
        xlabel="Offset from commanded frequency (kHz)",
        ylabel=f"dBFS in {dsp.RBW_HZ} Hz bins",
    )
    times, track = dsp.frequency_track(cap.iq, cap.rate)
    middle.plot(times, track - track.mean(), **LINE)
    middle.set(
        title="Frequency against time", xlabel="Time (s)", ylabel="Deviation from mean (Hz)"
    )
    offsets, noise = dsp.phase_noise(cap.iq, cap.rate)
    bottom.semilogx(offsets, noise, **LINE)
    bottom.set(
        title="Phase noise, synth plus receiver (upper bound on the synth)",
        xlabel="Offset from carrier (Hz)",
        ylabel="dBc/Hz",
    )
    _finish(fig, path)


def save_chirp_plot(report: ChirpReport, path: Path) -> None:
    """Draw how far one sweep strays from its line, if that was measured, and its level.

    Args:
        report: A report that holds a level trace.
        path: The picture to write.
    """
    assert report.level is not None  # noqa: S101 - the caller checks
    traces = 2 if report.error else 1
    fig, axes = plt.subplots(traces, 1, figsize=(9, 3.5 * traces), layout="constrained")
    axes = [axes] if traces == 1 else list(axes)
    chirp = report.chirp
    if report.error:
        times, error = report.error
        axes[0].plot(times * 1e6, error / 1e3, **LINE)
        axes[0].set(xlabel="Time into the sweep (us)", ylabel="Frequency error (kHz)")
        # Scale to the settled part. The jump back of a sawtooth would hide everything else.
        first, last = (round(share * len(error)) for share in SETTLED)
        least = STRAIGHTNESS_LIMITS[1] * (chirp.stop_hz - chirp.start_hz)
        limit = 1.5 * max(abs(error[first:last]).max(), least) / 1e3
        axes[0].set_ylim(-limit, limit)
    freqs, level = report.level
    axes[-1].plot(freqs / 1e6, level, **LINE)
    axes[-1].set(xlabel="Frequency (MHz)", ylabel="Level (dBFS), receiver included")
    axes[-1].ticklabel_format(useOffset=False)
    low, high = level.min(), level.max()
    room = max(1.0, (MIN_LEVEL_SPAN_DB - (high - low)) / 2)
    axes[-1].set_ylim(low - room, high + room)
    axes[0].set_title(f"{report.verdict}: chirp {chirp.start_hz / 1e6:.3f} to "
                      f"{chirp.stop_hz / 1e6:.3f} MHz in {chirp.time_s * 1e6:.4g} us")
    _finish(fig, path)


def _finish(fig: Figure, path: Path) -> None:
    for axis in fig.axes:
        axis.grid(alpha=0.3)
        axis.spines[["top", "right"]].set_visible(False)
    fig.savefig(path, dpi=150)
    plt.close(fig)
