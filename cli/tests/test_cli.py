import json

import numpy as np
import pytest

from radar_synth.analysis import recording
from radar_synth.cli import main


def test_check_exit_codes():
    assert main(["measure", "check", "5.8G", "--sim", "locked"]) == 0
    assert main(["measure", "check", "5.8G", "--sim", "unlocked"]) == 1


def test_check_json(capsys):
    main(["measure", "check", "5.8G", "--sim", "locked", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"] == "PASS"
    assert abs(out["measured_hz"] - 5.8e9) < 400e3


@pytest.mark.parametrize("extra", [[], ["--atten", "10"]])
def test_hardware_needs_enough_stated_attenuation(extra, capsys):
    assert main(["measure", "check", "5.8G", "--radio", "b200", *extra]) == 2
    assert "atten" in capsys.readouterr().err


def test_capture_then_analyze(tmp_path, capsys):
    base = tmp_path / "cap"
    args = ["measure", "capture", "5.8G", "--sim", "locked", "--seconds", "0.5", "-o", str(base)]
    assert main(args) == 0
    iq, meta = recording.load(base)
    assert iq.dtype == np.complex64 and len(iq) == 1_000_000
    assert meta["global"]["core:datatype"] == "cf32_le"
    assert meta["captures"][0]["core:frequency"] == pytest.approx(5.8e9)
    png = tmp_path / "plot.png"
    assert main(["measure", "analyze", str(base) + ".sigmf-meta", "--plot", str(png)]) == 3
    assert png.stat().st_size > 10_000
    assert "upper bound" in capsys.readouterr().out


def test_capture_does_not_overwrite(tmp_path):
    args = ["measure", "capture", "5.8G", "--sim", "locked", "--seconds", "0.1",
            "-o", str(tmp_path / "c")]
    assert main(args) == 0
    assert main(args) == 2


def test_steps_and_scan():
    assert main(["measure", "steps", "5.79G", "5.8G", "5.81G", "--sim", "locked"]) == 0
    assert main(["measure", "scan", "5.75G", "5.85G", "--sim", "locked"]) == 0


def test_bad_frequency_is_a_usage_error():
    with pytest.raises(SystemExit):
        main(["measure", "check", "banana", "--sim", "locked"])
