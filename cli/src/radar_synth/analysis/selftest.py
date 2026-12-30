"""Check the receiver, the cabling and the verdicts, using the Pluto's own transmitter.

The transmitter and receiver share a crystal, so this says nothing about absolute frequency
accuracy, and the phase noise it shows is better than a separate source would give.
"""

from dataclasses import dataclass
from typing import Protocol

from radar_synth.analysis import dsp, measure
from radar_synth.analysis.measure import Verdict
from radar_synth.radio.base import RadioError, Receiver

# Input level at zero gain. Leakage between unconnected ports is about -75; a cable with 21 dB
# of attenuation gives about -40.
MIN_LEVEL_DBFS = -65
PROBE_GAIN_DB = 20
STEP_HZ = 10e6
STUCK_STEP_HZ = 200e3  # small enough that a tone which stays put is still in view
SPUR_OFFSET_HZ, SPUR_DBC, SPUR_TOLERANCE_DB = 200e3, -40, 1.5
MODULATION_HZ, MODULATION_RATIO = 20e3, 0.5


class Transmitter(Protocol):
    def tune(self, freq: float) -> None: ...

    def tone(self, side_offset_hz: float = 0, side_ratio: float = 0) -> None:
        """Send one tone, with a weaker one beside it at a given amplitude ratio."""
        ...


@dataclass(frozen=True)
class Result:
    name: str
    ok: bool
    detail: str


def _expect(name: str, wanted: Verdict, got: Verdict, detail: str) -> Result:
    return Result(name, got is wanted, f"{got}, wanted {wanted}: {detail}")


def _summary(report: measure.CheckReport) -> str:
    bad = [f"{c.name} {c.detail}" for c in report.checks if c.verdict is not Verdict.PASS]
    return "; ".join(bad) or "all checks passed"


def _check_path(rx: Receiver, freq: float) -> None:
    cap = rx.capture(freq, measure.RATE_HZ, 0.05, PROBE_GAIN_DB)
    level = dsp.find_carrier(cap.iq, cap.rate).level_dbfs - cap.gain_db
    if level < MIN_LEVEL_DBFS:
        raise RadioError(
            "the test tone barely reaches the receiver; connect TX to RX with a cable and "
            "20 to 30 dB of attenuation"
        )


def run(rx: Receiver, tx: Transmitter, freq: float) -> list[Result]:
    tx.tune(freq)
    tx.tone()
    _check_path(rx, freq)
    results = []

    report = measure.check(rx, freq)
    results.append(_expect("clean tone", Verdict.PASS, report.verdict, _summary(report)))

    followed = measure.steps(rx, [freq - STEP_HZ, freq, freq - 2 * STEP_HZ], tx.tune)
    results.append(_expect("following steps", Verdict.PASS, followed.verdict, followed.detail))

    tx.tune(freq)
    close = [freq - STUCK_STEP_HZ, freq, freq + STUCK_STEP_HZ]
    stuck = measure.steps(rx, close, lambda _hz: None)
    results.append(_expect("ignored steps", Verdict.FAIL, stuck.verdict, stuck.detail))

    tx.tone(MODULATION_HZ, MODULATION_RATIO)
    report = measure.check(rx, freq)
    results.append(_expect("modulated tone", Verdict.FAIL, report.verdict, _summary(report)))

    tx.tone(SPUR_OFFSET_HZ, 10 ** (SPUR_DBC / 20))
    cap = rx.capture(freq, measure.RATE_HZ, 0.5, measure.auto_gain(rx, freq))
    near = [
        s.dbc for s in dsp.find_spurs(cap.iq, cap.rate) if abs(s.offset_hz - SPUR_OFFSET_HZ) < 1e3
    ]
    ok = bool(near) and abs(near[0] - SPUR_DBC) <= SPUR_TOLERANCE_DB
    found = f"{near[0]:.1f} dBc" if near else "nothing"
    results.append(Result("spur level", ok, f"sent {SPUR_DBC} dBc, found {found}"))
    return results
