"""Decide what the on-board RF check shows. Works on measurements alone, with no hardware.

A result is FAIL only when the line goes away with the synthesizer's chip enable, so it is
the synthesizer's, and it then misbehaves. Everything weaker is INCONCLUSIVE: weak leakage, a
dead output and leakage from the chip's own divider cannot be told apart from here.
"""

from collections.abc import Iterator
from dataclasses import dataclass

from synthscope.measure import STEP_RESIDUAL_HZ, Check, Verdict, fit_ppm
from synthscope.radio import SYNTH_REFERENCE_PPM

MIN_CHANGE_DB = 10.0
RECEIVER_PPM = 25.0  # Assumed: the rating of the XIAO module's crystal is not known here.
TOLERANCE_PPM = SYNTH_REFERENCE_PPM + RECEIVER_PPM


@dataclass(frozen=True, slots=True)
class Reading:
    """What the receiver heard near the expected frequency in one state of the board."""

    level_dbfs: float  # of the strongest line, or of the noise if there is none
    snr_db: float
    freq_hz: float | None  # absolute; None if no line stands clear of the noise
    clipped: bool


@dataclass(frozen=True, slots=True)
class Evidence:
    """Every reading of one run."""

    rounds: list[tuple[Reading, Reading]]  # output A on, then off
    steps: list[tuple[int, Reading]]  # commanded Hz, the main frequency first
    left_behind: Reading  # at the main frequency, with the synthesizer tuned elsewhere
    moved: Reading  # at the main frequency, with the receiver tuned elsewhere
    before_chip_off: Reading
    chip_off: list[Reading]  # with CE low, at the same frequencies as steps

    def readings(self) -> Iterator[Reading]:
        """Go through every reading.

        Yields:
            Each reading in turn.
        """
        for on, off in self.rounds:
            yield from (on, off)
        yield from (reading for _, reading in self.steps)
        yield from (self.left_behind, self.moved, self.before_chip_off, *self.chip_off)

    def weakest_on_dbfs(self) -> float:
        """Find the lowest level with output A on.

        Returns:
            Level in dBFS.
        """
        return min(on.level_dbfs for on, _ in self.rounds)


def _found(evidence: Evidence) -> list[tuple[float, float]]:
    """Commanded and actual frequency of every step with a line that needs the synthesizer."""
    return [
        (hz, on.freq_hz)
        for (hz, on), off in zip(evidence.steps, evidence.chip_off, strict=True)
        if on.freq_hz is not None and on.level_dbfs - off.level_dbfs >= MIN_CHANGE_DB
    ]


def ppm_error(evidence: Evidence) -> float | None:
    """Work out the frequency error that the synthesizer and receiver make together.

    Args:
        evidence: The readings.

    Returns:
        Parts per million, or None if no step gave a line.
    """
    found = _found(evidence)
    return fit_ppm(found)[0] if found else None


def judge(evidence: Evidence) -> list[Check]:
    """Turn one run's readings into checks. ``measure.worst`` gives the overall verdict.

    Args:
        evidence: The readings.

    Returns:
        One check, if nothing more can be judged, or one for each part of the test.
    """
    if any(reading.clipped for reading in evidence.readings()):
        return [Check("level", Verdict.INCONCLUSIVE, "the receiver clipped in at least one state")]
    if all(on.freq_hz is None for on, _ in evidence.rounds):
        return [
            Check(
                "carrier",
                Verdict.INCONCLUSIVE,
                "none heard; weak leakage and a dead output look the same",
            )
        ]
    chip_off = _judge_chip_off(evidence)
    checks = [_judge_frequency(evidence), _judge_moved(evidence)]
    if chip_off.verdict is not Verdict.PASS:
        checks = [_not_attributable(check) for check in checks]
    return [chip_off, _judge_output_switch(evidence), *checks]


def _not_attributable(check: Check) -> Check:
    """Soften a failure by a line that may not come from the synthesizer."""
    if check.verdict is not Verdict.FAIL:
        return check
    return Check(check.name, Verdict.INCONCLUSIVE, f"{check.detail}; it may be an outside signal")


def _judge_chip_off(evidence: Evidence) -> Check:
    drop = evidence.before_chip_off.level_dbfs - evidence.chip_off[0].level_dbfs
    if evidence.before_chip_off.freq_hz is not None and drop >= MIN_CHANGE_DB:
        return Check("chip off", Verdict.PASS, f"the line drops {drop:.1f} dB with CE low")
    return Check(
        "chip off",
        Verdict.INCONCLUSIVE,
        f"only {drop:.1f} dB lower with CE low, so it may not be the synthesizer",
    )


def _judge_output_switch(evidence: Evidence) -> Check:
    change = evidence.weakest_on_dbfs() - max(off.level_dbfs for _, off in evidence.rounds)
    detail = (
        f"weakest on state is {change:.1f} dB above the strongest off state, "
        f"over {len(evidence.rounds)} rounds (limit {MIN_CHANGE_DB:g})"
    )
    if any(on.freq_hz is None for on, _ in evidence.rounds):
        return Check("output switch", Verdict.INCONCLUSIVE, f"no line in some on states; {detail}")
    if change >= MIN_CHANGE_DB:
        return Check("output switch", Verdict.PASS, detail)
    return Check(
        "output switch",
        Verdict.INCONCLUSIVE,
        f"{detail}; leakage from the divider, which stays on, could cause this",
    )


def _stayed_behind(evidence: Evidence) -> bool:
    """Whether the synthesizer's own line was still there after it was tuned elsewhere."""
    behind = evidence.left_behind
    return (
        behind.freq_hz is not None
        and behind.level_dbfs > evidence.weakest_on_dbfs() - MIN_CHANGE_DB
        and behind.level_dbfs - evidence.chip_off[0].level_dbfs >= MIN_CHANGE_DB
    )


def _judge_frequency(evidence: Evidence) -> Check:
    if _stayed_behind(evidence):
        return Check("frequency", Verdict.FAIL, "a line stayed behind when the frequency changed")
    found = _found(evidence)
    if not found:
        return Check("frequency", Verdict.INCONCLUSIVE, "no line from the synthesizer found")
    ppm, residual = fit_ppm(found)
    detail = (
        f"common error {ppm:+.2f} ppm (limit {TOLERANCE_PPM:g}), "
        f"worst residual {residual / 1e3:.2f} kHz (limit {STEP_RESIDUAL_HZ / 1e3:g})"
    )
    if abs(ppm) > TOLERANCE_PPM or residual > STEP_RESIDUAL_HZ:
        return Check("frequency", Verdict.FAIL, detail)
    if len(found) < len(evidence.steps):
        return Check(
            "frequency",
            Verdict.INCONCLUSIVE,
            f"the synthesizer's line was found at only {len(found)} of {len(evidence.steps)} "
            f"frequencies; {detail}",
        )
    return Check("frequency", Verdict.PASS, detail)


def _judge_moved(evidence: Evidence) -> Check:
    reference, moved = evidence.steps[0][1], evidence.moved
    if reference.freq_hz is None:
        return Check("receiver moved", Verdict.INCONCLUSIVE, "no line to compare with")
    if moved.freq_hz is None:
        drop = reference.level_dbfs - moved.level_dbfs
        gone = drop >= MIN_CHANGE_DB
        return Check(
            "receiver moved",
            Verdict.FAIL if gone else Verdict.INCONCLUSIVE,
            "the line did not stay in place" if gone else "the line became too weak to measure",
        )
    shift = moved.freq_hz - reference.freq_hz
    return Check(
        "receiver moved",
        Verdict.PASS if abs(shift) <= STEP_RESIDUAL_HZ else Verdict.FAIL,
        f"the line moved {shift / 1e3:+.2f} kHz (limit {STEP_RESIDUAL_HZ / 1e3:g})",
    )
