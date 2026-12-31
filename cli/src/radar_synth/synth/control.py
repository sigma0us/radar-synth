"""Controls the board's LMX2572 through the driver its firmware leaves running.

Each command is one script that the board runs to the end, so losing the computer part-way
cannot leave an output on without lock. Register layouts are from the datasheet, SNAS740B.
"""

import json
from collections.abc import Iterable
from dataclasses import dataclass, replace
from fractions import Fraction
from typing import Protocol

from radar_synth.synth.chirp import (
    MAX_OUTPUT_HZ,
    MIN_OUTPUT_HZ,
    PFD_HZ,
    RAMP_REGISTERS,
    Chirp,
    ChirpRequest,
    describe_chirp,
    plan_chirp,
)
from radar_synth.synth.serial_link import BoardError

MAX_POWER = 63
CHIRP_LOCK_TIMEOUT_MS = 1000  # the fastest wide chirps read as locked only 4% of the time
LAST_REGISTER = 125

R0_RAMP = 1 << 15
R0_PHASE_SYNC = 1 << 14
R0_LOCK_DETECT = 1 << 2
R44_POWER_SHIFT = 8
R44_OUTA_OFF, R44_OUTB_OFF = 1 << 6, 1 << 7
R45_OUTA_MUX_SHIFT, OUTA_MUX_VCO = 11, 1
R75_CHDIV_SHIFT, CHDIV_MASK = 6, 0x1F
DIVIDERS = {0: 2, 1: 4, 3: 8, 5: 16, 7: 32, 9: 64, 12: 128, 14: 256}

STATE_REGISTERS = (0, 34, 36, 38, 39, 42, 43, 44, 45, 75, *RAMP_REGISTERS)

# pll is the driver object that the firmware's main.py creates.
HELPERS = f"""
import json
def _state():
    values = [[n, pll.registers[n]] for n in {STATE_REGISTERS}]
    return [_locked(), pll.pfd_freq, values]
def _settles():
    # A chirp's tuning voltage is out of range while it jumps or recalibrates, so look for longer.
    if pll.registers[0] & {R0_RAMP}:
        return pll.wait_for_lock({CHIRP_LOCK_TIMEOUT_MS})
    return pll.wait_for_lock()
def _locked():
    return pll.is_locked() or bool(pll.registers[0] & {R0_RAMP}) and _settles()
def _outputs(off):
    for bit in (6, 7):
        pll.set_bit(44, bit, bool(off >> bit & 1))
def _quietly(change):
    before = pll.registers[44]
    _outputs(0xC0)
    change()
    if _settles():
        _outputs(before)
def _tune(freq_hz):
    if pll.registers[0] & {R0_RAMP}:
        # These take effect when set_freq writes R0.
        pll.registers[0] = pll.registers[0] & ~{R0_RAMP} | {R0_LOCK_DETECT}
        pll.set_bit(7, 14, False)
        pll.write_register(60, 0x03E8)
    pll.set_freq(freq_hz)
def _chirp(start_hz, registers):
    if pll.pfd_freq != {PFD_HZ}:
        raise ValueError("chirps need the firmware's 100 MHz phase detector frequency")
    _tune(start_hz)
    if pll.wait_for_lock():
        for number, value in registers:
            pll.write_register(number, value)
        pll.set_bit(7, 14, True)  # no muting, and no lock-detect delay, while ramping
        pll.write_register(60, 0)
        # The lock-detect pin stays low in ramp mode. With the pin switched to readback, the
        # driver judges lock from the tuning voltage instead.
        pll.registers[0] &= ~{R0_LOCK_DETECT}
        pll.set_bit(0, 15, True)
"""
TUNE = "_quietly(lambda: _tune({freq_hz}))"
CHIRP = "_quietly(lambda: _chirp({start_hz}, {registers}))"
POWER = "pll.set_output_power('A', {power})"
OUTPUT_OFF = "pll.set_bit(44, 6, True)"
OUTPUT_ON = "if _locked(): pll.set_bit(44, 6, False)"
# The chip mutes its outputs while it recalibrates. Switching them off first would show in R44.
READ = """
print(json.dumps([[n, v] for n, v in pll.read_registers({wanted}).items()]))
if not _settles():
    _outputs(0xC0)
"""
SILENCE = """
_outputs(0xC0)
print(json.dumps([pll.registers[44], pll.read_registers([44])[44]]))
"""
# The lock pin may be stuck, so the tuning voltage must agree. Switching between them recalibrates.
RESTORE = """
_outputs(0xC0)
_tune({freq_hz})
pin = pll.wait_for_lock()
pll.enable_readback()
voltage = pll.wait_for_lock()
pll.disable_readback()
agreed = pin and voltage and pll.wait_for_lock()
if agreed:
    _outputs({off})
print(json.dumps(agreed))
"""


class Python(Protocol):
    """Somewhere to run MicroPython code beside the firmware's driver."""

    def run(self, code: str) -> str:
        """Run code and return what it printed."""
        ...


@dataclass(frozen=True, slots=True)
class State:
    """What the synthesizer is doing."""

    locked: bool
    freq_hz: int
    power: int  # output A's power code, not dBm
    output_a: bool
    output_b: bool
    chirp: Chirp | None = None  # freq_hz is then where it starts


def _output_divider(registers: dict[int, int]) -> int:
    if registers[45] >> R45_OUTA_MUX_SHIFT & 0x3 == OUTA_MUX_VCO:
        return 1
    return DIVIDERS[registers[75] >> R75_CHDIV_SHIFT & CHDIV_MASK]


def output_frequency(registers: dict[int, int], pfd_hz: int) -> int:
    """Work out output A's frequency from the values the driver last wrote.

    Args:
        registers: Values of at least ``STATE_REGISTERS``.
        pfd_hz: Phase detector frequency in Hz.

    Returns:
        The frequency in Hz, assuming lock.
    """
    n = (registers[34] & 0x7) << 16 | registers[36]
    num = registers[42] << 16 | registers[43]
    den = registers[38] << 16 | registers[39]
    divider = _output_divider(registers)
    # SYNC mode adds a divide-by-2 to the feedback path when the channel divider is in use.
    feedback = 2 if registers[0] & R0_PHASE_SYNC and divider > 1 else 1
    return round(Fraction((n * den + num) * pfd_hz * feedback, den * divider))


class Synth:
    """The LMX2572 on a board running this repository's firmware."""

    def __init__(self, python: Python) -> None:
        """Use a board.

        Args:
            python: The board's prompt.
        """
        self._python = python

    def status(self) -> State:
        """Read the state from the lock pin and the driver, without disturbing the signal."""
        return self.run("")[1]

    def tune(self, freq_hz: int) -> State:
        """Change frequency with both outputs off, restoring them only once locked.

        Args:
            freq_hz: Output frequency in Hz.

        Returns:
            The state afterwards. Without lock, both outputs are off.

        Raises:
            ValueError: If the LMX2572 cannot produce the frequency.
        """
        if not MIN_OUTPUT_HZ <= freq_hz <= MAX_OUTPUT_HZ:
            raise ValueError("the synth covers 12.5 MHz to 6.4 GHz")
        return self.run(TUNE.format(freq_hz=freq_hz))[1]

    def chirp(self, request: ChirpRequest) -> State:
        """Sweep repeatedly, with both outputs off until the start frequency has locked.

        Args:
            request: What to sweep. ``tune`` returns to a steady tone.

        Returns:
            The state afterwards. Without lock, both outputs are off and nothing sweeps.

        Raises:
            ValueError: If the LMX2572 cannot do it.
        """
        plan = plan_chirp(request)
        return self.run(CHIRP.format(start_hz=plan.start_hz, registers=plan.registers))[1]

    def set_power(self, power: int) -> State:
        """Set output A's power code, 0 to 63, without switching it on or off."""
        if not 0 <= power <= MAX_POWER:
            raise ValueError(f"the power code is 0 to {MAX_POWER}")
        return self.run(POWER.format(power=power))[1]

    def set_output(self, on: bool) -> State:
        """Switch output A. It stays off if the PLL is not locked."""
        return self.run(OUTPUT_ON if on else OUTPUT_OFF)[1]

    def registers(self, wanted: Iterable[int]) -> tuple[dict[int, int], State]:
        """Read registers from the chip.

        This interrupts lock and the outputs for a moment, except during a chirp.

        Args:
            wanted: Register numbers, 0 to 125.

        Returns:
            Values by register number, and the state afterwards.
        """
        lines, state = self.run(READ.format(wanted=list(wanted)))
        return dict(sorted(json.loads(lines[0]))), state

    def silence(self) -> tuple[int, int]:
        """Switch both outputs off, then read R44 back from the chip.

        Reading interrupts lock for a moment.

        Returns:
            What was written to R44, and what the chip holds. The outputs are off for certain only
            if these are the same.
        """
        lines, _ = self.run(SILENCE)
        wrote, held = json.loads(lines[0])
        return wrote, held

    def restore(self, before: State) -> State:
        """Return to an earlier steady tone, with the outputs that were on, once locked.

        Args:
            before: From ``status``. The power code is not changed.

        Returns:
            The state afterwards. Locked means by both the lock pin and the tuning voltage, and
            unless it is, both outputs are off.
        """
        off = R44_OUTA_OFF * (not before.output_a) | R44_OUTB_OFF * (not before.output_b)
        lines, state = self.run(RESTORE.format(freq_hz=before.freq_hz, off=off))
        return replace(state, locked=state.locked and json.loads(lines[0]))

    def run(self, command: str) -> tuple[list[str], State]:
        """Run a script on the board.

        Args:
            command: MicroPython source, which may use ``HELPERS``.

        Returns:
            The lines it printed, and the state it left.

        Raises:
            BoardError: If the script failed, or the board does not run this firmware.
        """
        try:
            printed = self._python.run(f"{HELPERS}\n{command}\nprint(json.dumps(_state()))\n")
        except BoardError as exc:
            if "NameError" in str(exc) and "pll" in str(exc):
                raise BoardError("the board is not running the radar-synth firmware") from exc
            raise
        *lines, last = printed.splitlines()
        locked, pfd_hz, values = json.loads(last)
        registers = dict(values)
        outputs = registers[44]
        freq_hz = output_frequency(registers, pfd_hz)
        ramping = registers[0] & R0_RAMP
        return lines, State(
            locked=locked,
            freq_hz=freq_hz,
            power=outputs >> R44_POWER_SHIFT & MAX_POWER,
            output_a=not outputs & R44_OUTA_OFF,
            output_b=not outputs & R44_OUTB_OFF,
            chirp=describe_chirp(registers, freq_hz, _output_divider(registers))
            if ramping else None,
        )
