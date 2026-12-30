"""Save and load captures as SigMF, which most SDR tools can open."""

import json
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from numpy.typing import NDArray

from radar_synth.analysis.measure import peak_dbfs
from radar_synth.radio.base import SPECS, Capture

# The "synthscope" fields keep the tool's first name, so that old recordings still load.


def _paths(base: Path) -> tuple[Path, Path]:
    base = Path(base)
    if base.suffix in (".sigmf-meta", ".sigmf-data"):
        base = base.with_suffix("")
    return Path(f"{base}.sigmf-data"), Path(f"{base}.sigmf-meta")


def check_free(base: Path) -> None:
    for path in _paths(base):
        if path.exists():
            raise FileExistsError(f"{path} already exists")


def save(
    base: Path, cap: Capture, commanded: float, atten: float | None, simulated: bool
) -> Path:
    check_free(base)
    data, meta = _paths(base)
    data.parent.mkdir(parents=True, exist_ok=True)
    cap.iq.astype("<c8").tofile(data)
    header = {
        "global": {
            "core:datatype": "cf32_le",
            "core:sample_rate": cap.rate,
            "core:version": "1.0.0",
            "core:hw": "simulated" if simulated else SPECS[cap.receiver].title,
            "core:recorder": "radar-synth",
            "synthscope:commanded_hz": commanded,
            "synthscope:receiver": cap.receiver,
            "synthscope:raw_peak_dbfs": peak_dbfs(cap),
            "synthscope:clock_hz": cap.clock_hz,
            "synthscope:gain_db": cap.gain_db,
            "synthscope:lo_offset_hz": cap.lo_offset_hz,
            "synthscope:external_attenuation_db": atten,
        },
        "captures": [
            {
                "core:sample_start": 0,
                "core:frequency": cap.freq_hz,
                "core:datetime": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        ],
        "annotations": [],
    }
    meta.write_text(json.dumps(header, indent=2) + "\n")
    return data


def load(base: Path) -> tuple[NDArray[np.complex64], dict]:
    data, meta = _paths(base)
    header = json.loads(meta.read_text())
    if header["global"]["core:datatype"] != "cf32_le":
        raise ValueError(f"{meta} is not cf32_le")
    return np.fromfile(data, "<c8"), header


def load_capture(base: Path) -> tuple[Capture, float]:
    """A recording as a Capture, with the frequency the synthesiser was told to produce."""
    iq, header = load(base)
    info, segment = header["global"], header["captures"][0]
    cap = Capture(
        iq,
        info["core:sample_rate"],
        segment["core:frequency"],
        info.get("synthscope:lo_offset_hz", 0.0),
        info.get("synthscope:gain_db", 0.0),
        info["synthscope:receiver"],
        info["synthscope:raw_peak_dbfs"],
        info["synthscope:clock_hz"],
    )
    return cap, info.get("synthscope:commanded_hz", segment["core:frequency"])
