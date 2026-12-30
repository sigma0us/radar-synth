"""One-page picture of a capture."""

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from radar_synth.analysis import dsp
from radar_synth.radio.base import Capture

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
    for axis in (top, middle, bottom):
        axis.grid(alpha=0.3)
        axis.spines[["top", "right"]].set_visible(False)
    fig.savefig(path, dpi=150)
    plt.close(fig)
