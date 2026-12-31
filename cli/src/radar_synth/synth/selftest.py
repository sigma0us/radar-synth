"""Tests the board over USB alone, with RF off, and suggests where a fault lies.

It shows that the parts respond and the PLL locks. What leaves the output needs a radio.
Register layouts are from the datasheet, SNAS740B.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from itertools import batched

from radar_synth.analysis.measure import Check, Verdict, worst
from radar_synth.synth.control import R44_OUTA_OFF, R44_OUTB_OFF, State, Synth
from radar_synth.synth.serial_link import BoardError

POINT_COUNT = 65
LOW_HZ, STEP_HZ = 3_200_000_000, 50_000_000
OFF_GRID_HZ = 1_234_567  # keeps all but the ends off multiples of 100 MHz, to use the fraction
POINTS_HZ = tuple(
    LOW_HZ + n * STEP_HZ + OFF_GRID_HZ * (0 < n < POINT_COUNT - 1) for n in range(POINT_COUNT)
)
POINTS_PER_SCRIPT = 10  # about 2 s if nothing locks; the computer waits 5 s for a script

# R0 switches between readback and lock detect, and R107 to R113 are status.
CHECKED_REGISTERS = (*range(1, 107), *range(114, 126))
SHOWN = 4  # how many registers or frequencies to name before "and so on"
LOCK_TIME_MS = 30  # the board took at most 13 ms; the driver gives up after 100
BAND_ENDS = (0, 183)

NOT_TESTED = ("Not tested: output power, frequency accuracy, output dividers, ramps, SYNC. "
              "These need a radio.")
NO_CLOCK = ("The 100 MHz clock is probably not reaching the LMX2572. "
            "Check TP1 and both sides of C16.")
NO_EXTERNAL_CLOCK = ("The external reference is probably not reaching the LMX2572. "
                     "Check the signal at J3.")
RF_UNKNOWN = "RF may be on; check with 'radar-synth synth status'"

POWERED = "print(json.dumps(pll.is_enabled))"
REGISTERS = """
held = pll.read_registers({wanted})
print(json.dumps([[n, pll.registers[n], held[n]] for n in {wanted} if held[n] != pll.registers[n]]))
"""
REFERENCE = """
def _answers():
    if not pins.REF_CLK_SEL.value():
        return None
    try:
        pins.create_default_i2c().readfrom_mem(0x55, 7, 6)
    except OSError:
        return False
    return True
print(json.dumps(_answers()))
"""
# Lock is judged first from the pin, then from the tuning voltage. Switching MUXout between them
# recalibrates, so these are two separate locks.
POINTS = """
def _point(freq_hz):
    start = pins.time.ticks_ms()
    pll.set_freq(freq_hz)
    pin = pll.wait_for_lock()
    waited = pins.time.ticks_diff(pins.time.ticks_ms(), start)
    pll.enable_readback()
    voltage = pll.wait_for_lock()
    status = pll.read_registers([110, 111, 112])
    pll.disable_readback()
    return [freq_hz, pin, voltage, waited,
            status[110] >> 5 & 0x7, status[111] & 0xFF, status[112] & 0x1FF]
print(json.dumps([_point(freq_hz) for freq_hz in {points}]))
"""
LOSS = """
def _drops():
    for _ in range(100):
        if not pll.is_locked():
            return True
        pins.time.sleep_ms(1)
    return False
def _loss():
    if not (pins.REF_CLK_SEL.value() and pins.REF_CLK_EN.value()):
        return None
    pll.set_freq({freq_hz})
    if not pll.wait_for_lock():
        return [False, False, False]
    try:
        pins.REF_CLK_EN.value(0)
        dropped = _drops()
    finally:
        pins.enable_internal_reference()
    pll.set_freq({freq_hz})
    return [True, dropped, pll.wait_for_lock()]
print(json.dumps(_loss()))
"""


@dataclass(frozen=True, slots=True)
class Point:
    """What the chip did at one frequency."""

    freq_hz: int
    pin_locked: bool  # by the lock-detect pin
    voltage_locked: bool  # by the tuning voltage, R110
    lock_ms: int
    core: int  # R110
    band: int  # R111
    amplitude: int  # R112

    @property
    def locked(self) -> bool:
        """Whether both agree that it locked."""
        return self.pin_locked and self.voltage_locked


@dataclass(frozen=True, slots=True)
class SelfTestReport:
    """What was found."""

    checks: list[Check]
    points: list[Point] = field(default_factory=list)
    state: State | None = None  # afterwards, or None if the test stopped at once
    hint: str | None = None

    @property
    def verdict(self) -> Verdict:
        """The worst of the checks."""
        return worst(check.verdict for check in self.checks)


def _some(items: list[str]) -> str:
    more = f" and {len(items) - SHOWN} more" if len(items) > SHOWN else ""
    return ", ".join(items[:SHOWN]) + more


def _megahertz(points: list[Point]) -> str:
    return f"{_some([f'{point.freq_hz / 1e6:.0f}' for point in points])} MHz"


def judge_registers(wrong: list[tuple[int, int, int]]) -> Check:
    """Judge what was read back.

    Args:
        wrong: Number, value written and value held, for each register that differs.
    """
    count = len(CHECKED_REGISTERS)
    if not wrong:
        return Check("registers", Verdict.PASS, f"{count} of {count} read back as written")
    named = _some([f"R{n} holds 0x{held:04X}, not 0x{wrote:04X}" for n, wrote, held in wrong])
    return Check("registers", Verdict.FAIL, f"{count - len(wrong)} of {count} read back as "
                 f"written: {named}. Check the SPI wiring, CE and the supply")


def judge_reference(answers: bool | None, locks: bool) -> Check:
    """Judge the on-board reference.

    Args:
        answers: Whether the Si570 does, or None if the external reference is in use.
        locks: Whether the PLL locked anywhere, so that some reference must be running.
    """
    if answers is None:
        return Check("reference", Verdict.INCONCLUSIVE, "the external reference on J3 is in use, "
                     "so the Si570 was not tried")
    if not answers and locks:
        return Check("reference", Verdict.INCONCLUSIVE, "no Si570 answers, but the PLL locks, so "
                     "another reference such as the Crystek must be fitted")
    if not answers:
        return Check("reference", Verdict.FAIL, "the Si570 does not answer and nothing locks; "
                     "check the 100 MHz reference and its supply")
    return Check("reference", Verdict.PASS, "the Si570 answers")


def judge_lock_range(points: list[Point]) -> Check:
    """Judge where the PLL locks."""
    missed = [point for point in points if not point.locked]
    ends = f"{points[0].freq_hz / 1e9:g} to {points[-1].freq_hz / 1e9:g} GHz"
    text = f"locked at {len(points) - len(missed)} of {len(points)} points, {ends}"
    if not missed:
        return Check("lock range", Verdict.PASS, text)
    if len(missed) < len(points):
        text += f"; not at {_megahertz(missed)}"
    if odd := [point for point in missed if point.pin_locked != point.voltage_locked]:
        text += f"; the lock pin and the tuning voltage disagree at {_megahertz(odd)}"
    return Check("lock range", Verdict.FAIL, text)


def judge_lock_time(points: list[Point]) -> Check:
    """Judge the slowest lock."""
    locked = [point for point in points if point.locked]
    if not locked:
        return Check("lock time", Verdict.INCONCLUSIVE, "nothing locked")
    slowest = max(locked, key=lambda point: point.lock_ms)
    return Check("lock time", Verdict.PASS if slowest.lock_ms <= LOCK_TIME_MS else Verdict.WARN,
                 f"slowest {slowest.lock_ms} ms, at {slowest.freq_hz / 1e6:.0f} MHz "
                 f"(limit {LOCK_TIME_MS})")


def _never_calibrates(points: list[Point]) -> bool:
    return len({(point.core, point.band, point.amplitude) for point in points}) == 1


def judge_calibration(points: list[Point]) -> Check:
    """Judge whether the VCO calibration follows the frequency."""
    def check(verdict: Verdict, text: str) -> Check:
        return Check("VCO calibration", verdict, text)

    if _never_calibrates(points):
        return check(Verdict.FAIL, "not running: its result is the same at every frequency")
    if points[-1].core <= points[0].core:
        return check(Verdict.FAIL, f"does not follow the frequency: core {points[0].core} at "
                     f"the bottom and {points[-1].core} at the top")
    cores = len({point.core for point in points})
    if ends := [point for point in points if point.locked and point.band in BAND_ENDS]:
        return check(Verdict.WARN, f"at the end of its range at {_megahertz(ends)}")
    return check(Verdict.PASS, f"used {cores} cores, never at the end of its range")


def judge_loss(seen: list[bool] | None) -> Check:
    """Judge whether losing the reference shows.

    Args:
        seen: Whether it locked first, lost lock without the reference, and locked again with it.
            None if the on-board reference is not in use.
    """
    def check(verdict: Verdict, text: str) -> Check:
        return Check("loss of lock", verdict, text)

    if seen is None:
        return check(Verdict.INCONCLUSIVE, "not tried, because the external reference on J3 is "
                     "in use")
    before, dropped, after = seen
    if not before:
        return check(Verdict.INCONCLUSIVE, "it did not lock this time, so there was none to lose")
    if not dropped:
        return check(Verdict.FAIL, "lock was still reported with the reference off, so lock "
                     "detect cannot be trusted")
    if not after:
        return check(Verdict.FAIL, "it did not lock again when the reference came back")
    return check(Verdict.PASS, "reported when the reference was switched off")


def _prepare(synth: Synth) -> State:
    """Read the state to return to, or refuse.

    Raises:
        BoardError: If the synthesizer is off or chirping.
    """
    lines, state = synth.run(POWERED)
    if not json.loads(lines[0]):
        raise BoardError("the synthesizer is off; run rf_on() at the board's own prompt, or "
                         "restart the board")
    if state.chirp:
        raise BoardError("a chirp is running; run 'radar-synth synth freq 5.8G' first")
    return state


def _measure_points(synth: Synth) -> Iterator[Point]:
    for some in batched(POINTS_HZ, POINTS_PER_SCRIPT, strict=False):
        lines, _ = synth.run(POINTS.format(points=list(some)))
        yield from (Point(*values) for values in json.loads(lines[0]))


def _examine(synth: Synth) -> tuple[list[Check], list[Point]]:
    lines, _ = synth.run(REGISTERS.format(wanted=list(CHECKED_REGISTERS)))
    registers = judge_registers(json.loads(lines[0]))
    lines, _ = synth.run(REFERENCE)
    answers = json.loads(lines[0])
    points = list(_measure_points(synth))
    locked = [point.freq_hz for point in points if point.locked]
    reference = judge_reference(answers, bool(locked))
    loss = Check("loss of lock", Verdict.INCONCLUSIVE, "nothing locked, so there was none to lose")
    if locked and answers is False:
        loss = Check("loss of lock", Verdict.INCONCLUSIVE, "not tried, because a reference other "
                     "than the Si570 cannot be switched off")
    elif locked:
        lines, _ = synth.run(LOSS.format(freq_hz=locked[len(locked) // 2]))
        loss = judge_loss(json.loads(lines[0]))
    return [registers, reference, judge_lock_range(points), judge_lock_time(points),
            judge_calibration(points), loss], points


def _hint(checks: list[Check], points: list[Point]) -> str | None:
    """Name the cause, if everything else shows that it can only be the clock."""
    found = {check.name: check.verdict for check in checks}
    if (found["registers"] is not Verdict.PASS or any(point.locked for point in points)
            or not _never_calibrates(points)):
        return None
    return {Verdict.PASS: NO_CLOCK, Verdict.INCONCLUSIVE: NO_EXTERNAL_CLOCK}.get(
        found["reference"])


def run(synth: Synth) -> SelfTestReport:
    """Test the board, with both outputs off, and return it to what it was doing.

    Args:
        synth: The board's synthesizer.

    Returns:
        The report. If the outputs could not be confirmed off, nothing else was tried.

    Raises:
        BoardError: If the board is busy or off, or stopped answering. The message then says
            whether the outputs are off.
    """
    before = _prepare(synth)
    try:
        wrote, held = synth.silence()
    except BoardError as exc:
        raise BoardError(f"the self-test could not switch RF off: {exc}. {RF_UNKNOWN}") from exc
    if held != wrote or ~held & (R44_OUTA_OFF | R44_OUTB_OFF):
        return SelfTestReport([Check(
            "outputs off", Verdict.FAIL, f"R44 holds 0x{held:04X}, not 0x{wrote:04X}, so RF may "
            "still be on. Check the SPI wiring, CE and the supply")])
    try:
        checks, points = _examine(synth)
    except BoardError as exc:
        raise BoardError(f"the self-test stopped: {exc}. Both outputs were left off; run "
                         "'radar-synth synth freq', then 'radar-synth synth on'") from exc
    try:
        state = synth.restore(before)
    except BoardError as exc:
        raise BoardError(f"the self-test could not confirm its return to "
                         f"{before.freq_hz / 1e6:.6f} MHz: {exc}. {RF_UNKNOWN}") from exc
    if not state.locked and any(point.locked for point in points):
        checks.append(Check("return", Verdict.FAIL, "it does not lock at the earlier "
                            f"{before.freq_hz / 1e6:.6f} MHz, so RF is off"))
    return SelfTestReport(checks, points, state, _hint(checks, points))
