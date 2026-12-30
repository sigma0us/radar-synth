"""MicroPython driver for the TI LMX2572 6.4 GHz synthesizer.

Section, table and equation numbers refer to the datasheet, SNAS740B.

All frequencies are integers in Hz. The ESP32 port has 32-bit floats, which cannot hold a
GHz-range frequency to better than a few hundred Hz, so floats are refused rather than rounded.

Writing R0 always restarts VCO calibration, because FCAL_EN must never be written as 0. The
driver therefore writes R0 only to tune, to reset, to change power state or to switch the
MUXout pin between lock detect and register readback.
"""

import time
from collections import namedtuple

try:
    from typing import TYPE_CHECKING
except ImportError:  # MicroPython has no typing module.
    TYPE_CHECKING = False

if TYPE_CHECKING:
    from machine import SPI, Pin

DEFAULT_FREQ_HZ = 5_800_000_000
MIN_OUTPUT_HZ = 12_500_000
MAX_OUTPUT_HZ = 6_400_000_000
MIN_VCO_HZ = 3_200_000_000
MAX_POWER = 63
MAX_PD_GAIN = 15
LAST_REGISTER = 125

# Reference path limits (table 1), with fPD limited to what a second-order modulator allows.
MIN_REF_HZ = 5_000_000
MAX_REF_HZ = 200_000_000
MIN_PFD_HZ = 5_000_000
MIN_MULT_IN_HZ = 10_000_000
MAX_MULT_IN_HZ = 40_000_000
MIN_MULT_OUT_HZ = 60_000_000
MAX_MULT_OUT_HZ = 150_000_000
MULT_HI_ABOVE_HZ = 100_000_000
MULTIPLIERS = (1, 3, 4, 5, 6, 7)
MAX_R_DIVIDER = 255

# fPD thresholds for VCO calibration speed (table 8).
HPFD_STEPS_HZ = (37_500_000, 75_000_000, 100_000_000)
LPFD_BELOW_HZ = 10_000_000

# Second-order modulator: PFD_DLY_SEL and minimum N change at this VCO frequency (table 3).
HIGH_VCO_HZ = 4_000_000_000
MIN_N_LOW_VCO = 26
MIN_N_HIGH_VCO = 30

LOCK_TIMEOUT_MS = 100
LOCK_POLL_MS = 1
POWER_UP_MS = 10
# Calibration has to finish before the R110-R112 status values are meaningful.
READBACK_SETTLE_MS = 5
# Delay before the MASH restarts after SYNC, in reference clocks: at least 4 lock times.
SYNC_MASH_RESET_COUNT = 30_000

R0_PHASE_SYNC = 1 << 14
R0_HPFD_SHIFT = 7
R0_LPFD_SHIFT = 5
R0_PFD_ADJ_MASK = 0xF << R0_LPFD_SHIFT
R0_LOCK_DETECT = 1 << 2
R0_RESET = 1 << 1
R0_POWERDOWN = 1 << 0
R44_OUTB_PD = 1 << 7
R44_OUTA_PD = 1 << 6
R58_IGNORE_SYNC_PINS = 1 << 15
VTUNE_LOCKED = 2

# fmin, fmax in MHz, then CMin, CMax, AMin, AMax for each VCO core (table 136).
VCO_CORES = (
    (3200, 3650, 131, 19, 138, 137),
    (3650, 4200, 143, 25, 162, 142),
    (4200, 4650, 135, 34, 126, 114),
    (4650, 5200, 136, 25, 195, 172),
    (5200, 5750, 133, 20, 190, 163),
    (5750, 6400, 151, 27, 256, 204),
)
# CHDIV field for a divide ratio of 2**index (table 83). Index 0 bypasses the divider.
CHDIV_CODES = (0, 0, 1, 3, 5, 7, 9, 12, 14)

# R0 to R125: a second-order modulator, both outputs off, and outputs muted while the VCO
# calibrates, so nothing is radiated until the caller has a lock.
# fmt: off
DEFAULT_REGISTERS = (
    0x231C, 0x0808, 0x0500, 0x0782, 0x0A43, 0x30C8, 0xC802, 0x00B2,  # R0
    0x2000, 0x0004, 0x10F8, 0xB018, 0x5001, 0x4000, 0x1820, 0x060E,  # R8
    0x0080, 0x0096, 0x0064, 0x27B7, 0x4848, 0x0409, 0x0001, 0x007C,  # R16
    0x071A, 0x0624, 0x0808, 0x0002, 0x0488, 0x0000, 0x18A6, 0xC3E6,  # R24
    0x05BF, 0x1E01, 0x0010, 0x0004, 0x003C, 0x0205, 0x0000, 0x03E8,  # R32
    0x0000, 0x0000, 0x0000, 0x0000, 0x1FE2, 0xC61F, 0x07F0, 0x0300,  # R40
    0x03E0, 0x4180, 0x0080, 0x0080, 0x0421, 0x0000, 0x0000, 0x0000,  # R48
    0x0000, 0x0020, 0x9001, 0x0001, 0x03E8, 0x00A8, 0x00AF, 0x0000,  # R56
    0x1388, 0x0000, 0x01F4, 0x0000, 0x03E8, 0x0000, 0xC350, 0x0081,  # R64
    0x0001, 0x003F, 0x0000, 0x0800, 0x000C, 0x0000, 0x0001, 0x0000,  # R72
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000,  # R80
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000,  # R88
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000,  # R96
    0x0000, 0x4440, 0x0007, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000,  # R104
    0x0000, 0x0000, 0x7802, 0x0000, 0x0000, 0x0000, 0x0000, 0x0000,  # R112
    0x0000, 0x0000, 0x0000, 0x0000, 0x0000, 0x2288,  # R120
)
# fmt: on

FrequencyPlan = namedtuple(
    "FrequencyPlan", ("vco_hz", "divider_log2", "n", "num", "core", "band", "amplitude")
)


def _require_int(name: str, value: int) -> None:
    """Refuse floats, which lose precision on the ESP32 before the driver sees them."""
    if not isinstance(value, int):
        raise TypeError(f"{name} must be an integer in Hz, e.g. 5_800_000_000")


def _interpolate(offset: int, span: int, start: int, stop: int) -> int:
    """Round start - offset * (start - stop) / span, as in equations 5 and 6."""
    return start - (2 * offset * (start - stop) + span) // (2 * span)


def plan_frequency(freq_hz: int, pfd_hz: int) -> FrequencyPlan:
    """Work out divider, VCO core and calibration start point for an output frequency.

    PLL_DEN is always ``pfd_hz``, which makes PLL_NUM a whole number of Hz and tuning exact.

    Args:
        freq_hz: Output frequency in Hz.
        pfd_hz: Phase detector frequency in Hz.

    Returns:
        The settings for ``LMX2572.set_freq``.

    Raises:
        TypeError: If ``freq_hz`` is not an integer.
        ValueError: If the frequency is out of range or needs too small an N divider.
    """
    _require_int("freq_hz", freq_hz)
    if not MIN_OUTPUT_HZ <= freq_hz <= MAX_OUTPUT_HZ:
        raise ValueError("Output frequency must be 12.5 MHz to 6.4 GHz")

    vco_hz, divider_log2 = freq_hz, 0
    while vco_hz < MIN_VCO_HZ:
        vco_hz *= 2
        divider_log2 += 1

    n, num = divmod(vco_hz, pfd_hz)
    min_n = MIN_N_HIGH_VCO if vco_hz >= HIGH_VCO_HZ else MIN_N_LOW_VCO
    if n < min_n:
        raise ValueError(f"N divider {n} is below {min_n}: use a lower phase detector frequency")

    vco_mhz = vco_hz // 1_000_000
    core = 1
    while core < len(VCO_CORES) and vco_mhz >= VCO_CORES[core - 1][1]:
        core += 1
    low, high, c_min, c_max, a_min, a_max = VCO_CORES[core - 1]
    band = _interpolate(vco_mhz - low, high - low, c_min, c_max)
    amplitude = _interpolate(vco_mhz - low, high - low, a_min, a_max)
    return FrequencyPlan(vco_hz, divider_log2, n, num, core, band, amplitude)


def _check_multiplier(multiplier: int, input_hz: int, output_hz: int) -> None:
    if multiplier == 1:  # Bypassed.
        return
    in_ok = MIN_MULT_IN_HZ <= input_hz <= MAX_MULT_IN_HZ
    out_ok = MIN_MULT_OUT_HZ <= output_hz <= MAX_MULT_OUT_HZ
    if not (in_ok and out_ok):
        raise ValueError("Multiplier needs 10-40 MHz in and 60-150 MHz out")


def plan_reference(
    ref_hz: int, *, doubler: bool, pre_r: int, multiplier: int, post_r: int
) -> "tuple[int, int]":
    """Check a reference path against table 1.

    Returns:
        The multiplier output and phase detector frequencies in Hz.

    Raises:
        ValueError: If the chip does not support the combination.
    """
    if multiplier not in MULTIPLIERS or (doubler and multiplier > 1):
        raise ValueError("Multiplier must be 1 or 3-7, and 1 with the doubler on")
    if min(pre_r, post_r) < 1 or max(pre_r, post_r) > MAX_R_DIVIDER:
        raise ValueError("R dividers must be 1-255")
    path_hz = ref_hz * 2 if doubler else ref_hz
    mult_out_hz = path_hz * multiplier // pre_r
    _check_multiplier(multiplier, path_hz // pre_r, mult_out_hz)
    pfd_hz, remainder = divmod(path_hz * multiplier, pre_r * post_r)
    if path_hz > MAX_REF_HZ or pfd_hz < MIN_PFD_HZ:
        raise ValueError("Phase detector frequency must be 5 to 200 MHz")
    if remainder:
        raise ValueError("Phase detector frequency must be a whole number of Hz")
    return mult_out_hz, pfd_hz


def _pfd_adjust_bits(pfd_hz: int) -> int:
    """Return the FCAL_HPFD_ADJ and FCAL_LPFD_ADJ bits of R0 (table 8)."""
    high = sum(pfd_hz > limit for limit in HPFD_STEPS_HZ)
    low = 1 if pfd_hz < LPFD_BELOW_HZ else 0
    return high << R0_HPFD_SHIFT | low << R0_LPFD_SHIFT


def _check_power(power: int) -> None:
    if not 0 <= power <= MAX_POWER:
        raise ValueError("Power must be 0-63")


class LMX2572:
    """One LMX2572 on an SPI bus, with MUXout also wired to a lock-detect input.

    Call ``enable`` then ``setup`` before anything else.
    """

    def __init__(
        self, *, spi: "SPI", cs: "Pin", en: "Pin", lock_pin: "Pin", ref_freq: int = 100_000_000
    ) -> None:
        """Store the interfaces and hold the chip disabled.

        Args:
            spi: SPI bus: mode 0 or 3, up to 50 MHz so that readback works.
            cs: CSB output, active low.
            en: CE output, active high.
            lock_pin: Input wired to MUXout. This may be the SPI bus's MISO pin.
            ref_freq: Frequency at OSCin in Hz.

        Raises:
            TypeError: If ``ref_freq`` is not an integer.
            ValueError: If ``ref_freq`` is outside 5 to 200 MHz.
        """
        _require_int("ref_freq", ref_freq)
        if not MIN_REF_HZ <= ref_freq <= MAX_REF_HZ:
            raise ValueError("Reference frequency must be 5 to 200 MHz")
        self.spi = spi
        self.cs = cs
        self.en = en
        self.lock_pin = lock_pin
        self.ref_freq = ref_freq
        self.pfd_freq = ref_freq
        self.registers = dict(enumerate(DEFAULT_REGISTERS))
        self.is_enabled = False
        self.cs.value(1)
        self.en.value(0)

    # --- power and start-up ----------------------------------------------------------------

    def enable(self) -> None:
        """Drive CE high and wait for the internal LDOs."""
        self.en.value(1)
        self.is_enabled = True
        time.sleep_ms(POWER_UP_MS)

    def disable(self) -> None:
        """Drive CE low. The chip keeps its registers."""
        self.en.value(0)
        self.is_enabled = False

    def setup(self, port: str = "A", power: int = 50, freq: int = DEFAULT_FREQ_HZ) -> bool:
        """Initialise the chip, tune it, and turn one output on once the PLL has locked.

        The reference clock must already be running.

        Args:
            port: Output to use, "A" or "B".
            power: Output power code, 0-63. The effect is small above 35.
            freq: Output frequency in Hz.

        Returns:
            True if the PLL locked. If it did not, both outputs are left off.
        """
        self.reset()
        self.set_output_power(port, power)
        self.set_freq(freq)
        if not self.wait_for_lock():
            return False
        self.set_output_port([port])
        return True

    def reset(self) -> None:
        """Reset the chip and load the driver defaults, which leave both outputs off."""
        # RESET clears itself in the chip, so it must not reach the cache: a later R0 write
        # would then reset the chip again.
        self._transfer(0, DEFAULT_REGISTERS[0] | R0_RESET)
        self.pfd_freq = self.ref_freq
        self.configure_default()

    def configure_default(self) -> None:
        """Write the default registers from R125 down to R0, as section 7.5.1.1 requires."""
        for register in range(LAST_REGISTER, -1, -1):
            self.write_register(register, DEFAULT_REGISTERS[register])

    def power_down(self, enable: bool = True) -> None:
        """Set or clear the POWERDOWN bit. Clearing it recalibrates the VCO."""
        self._update_register(0, R0_POWERDOWN, R0_POWERDOWN if enable else 0)

    # --- register access -------------------------------------------------------------------

    def _require_enabled(self) -> None:
        """Keep the bus quiet while the chip is off, because it may have no power."""
        if not self.is_enabled:
            raise RuntimeError("the synthesizer is off")

    def _transfer(self, register: int, value: int) -> None:
        self._require_enabled()
        self.cs.value(0)
        self.spi.write(bytes((register & 0x7F, value >> 8 & 0xFF, value & 0xFF)))
        self.cs.value(1)

    def write_register(self, register: int, value: int) -> None:
        """Write a 16-bit register and remember its value."""
        self._transfer(register, value)
        self.registers[register] = value

    def _update_register(self, register: int, mask: int, bits: int) -> None:
        """Change the bits under ``mask``, starting from the last value written."""
        self.write_register(register, self.registers[register] & ~mask | bits)

    def _readback_selected(self) -> bool:
        return not self.registers[0] & R0_LOCK_DETECT

    def _read_raw(self, register: int) -> int:
        """Read a register. MUXout must already be in readback mode."""
        self._require_enabled()
        received = bytearray(3)
        self.cs.value(0)
        self.spi.write_readinto(bytes((register | 0x80, 0, 0)), received)
        self.cs.value(1)
        return received[1] << 8 | received[2]

    def read_registers(self, registers: "list[int] | range") -> "dict[int, int]":
        """Read several registers.

        Unless ``enable_readback`` was called first, MUXout has to be switched away from lock
        detect and back. Each switch recalibrates the VCO, so wait for lock afterwards.

        Returns:
            Register values by register number. They are not copied to the write cache, so a
            failed read cannot corrupt a later write.
        """
        borrowed = not self._readback_selected()
        if borrowed:
            self.enable_readback()
        try:
            return {register: self._read_raw(register) for register in registers}
        finally:
            if borrowed:
                self.disable_readback()

    def read_register(self, register: int) -> int:
        """Read one register. See ``read_registers`` for the side effect on lock."""
        return self.read_registers([register])[register]

    def enable_readback(self) -> None:
        """Use MUXout for register readback. This recalibrates the VCO."""
        self._update_register(0, R0_LOCK_DETECT, 0)
        time.sleep_ms(READBACK_SETTLE_MS)

    def disable_readback(self) -> None:
        """Use MUXout for lock detect. This recalibrates the VCO."""
        self._update_register(0, R0_LOCK_DETECT, R0_LOCK_DETECT)

    def read_bit(self, register: int, bit: int) -> bool:
        """Read one bit. See ``read_registers`` for the side effect on lock."""
        return bool(self.read_register(register) >> bit & 1)

    def set_bit(self, register: int, bit: int, value: bool) -> None:
        """Set or clear one bit, leaving the rest as last written."""
        self._update_register(register, 1 << bit, int(bool(value)) << bit)

    def dump_registers(self, start_reg: int = 0, end_reg: int = LAST_REGISTER) -> None:
        """Print registers in hex, four to a line."""
        values = self.read_registers(range(start_reg, end_reg + 1))
        for first in range(start_reg, end_reg + 1, 4):
            row = range(first, min(first + 4, end_reg + 1))
            print(" | ".join(f"R{r:03d}=0x{values[r]:04X}" for r in row))  # noqa: T201

    def simple_register_dump(self) -> None:
        """Print every register in hex, one to a line."""
        values = self.read_registers(range(LAST_REGISTER + 1))
        for register in range(LAST_REGISTER + 1):
            print(f"R{register:03d}: 0x{values[register]:04X}")  # noqa: T201

    # --- lock ------------------------------------------------------------------------------

    def is_locked(self) -> bool:
        """Report lock without disturbing the loop."""
        if not self.is_enabled:
            return False
        if self._readback_selected():
            return self._read_raw(110) >> 9 & 0x3 == VTUNE_LOCKED
        return self.lock_pin.value() == 1

    def wait_for_lock(self, timeout_ms: int = LOCK_TIMEOUT_MS) -> bool:
        """Wait until the PLL locks.

        Returns:
            True once locked, or False if ``timeout_ms`` passes first.
        """
        start = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), start) < timeout_ms:
            time.sleep_ms(LOCK_POLL_MS)
            if self.is_locked():
                return True
        return False

    def trigger_calibration(self, timeout_ms: int = 1000) -> dict:
        """Recalibrate the VCO and report the core it chose.

        Returns:
            ``success`` (locked in time), ``lock_status`` (locked on return), ``vco_num``
            (core 1-6) and ``time_ms``.
        """
        start = time.ticks_ms()
        borrowed = not self._readback_selected()
        self._update_register(0, R0_LOCK_DETECT, 0)
        success = self.wait_for_lock(timeout_ms)
        core = self._read_raw(110) >> 5 & 0x7
        if borrowed:
            self.disable_readback()
        return {
            "success": success,
            "lock_status": self.wait_for_lock() if success else False,
            "vco_num": core,
            "time_ms": time.ticks_diff(time.ticks_ms(), start),
        }

    # --- frequency -------------------------------------------------------------------------

    def set_ref(
        self,
        doubler: bool = False,
        pre_R: int = 1,
        multiplier: int = 1,
        R: int = 1,
        diff: bool = False,
    ) -> None:
        """Configure the path from OSCin to the phase detector. Call ``set_freq`` afterwards.

        Args:
            doubler: Double the reference. It needs a 50 % duty cycle.
            pre_R: Divider before the multiplier, 1-255.
            multiplier: 1 (bypass) or 3 to 7. It cannot be combined with the doubler.
            R: Divider after the multiplier, 1-255.
            diff: True for a differential reference, False for single-ended.

        Raises:
            ValueError: If the chip does not support the combination.
        """
        mult_out_hz, pfd_hz = plan_reference(
            self.ref_freq, doubler=doubler, pre_r=pre_R, multiplier=multiplier, post_r=R
        )
        self.pfd_freq = pfd_hz
        self.write_register(12, 0x5000 | pre_R)
        self.write_register(11, 0xB008 | R << 4)
        self.write_register(10, 0x1078 | multiplier << 7)
        mult_hi = multiplier > 1 and mult_out_hz > MULT_HI_ABOVE_HZ
        self.write_register(9, 0x0004 | mult_hi << 14 | bool(doubler) << 12)
        # Table 134: differential inputs also need the internal 50 ohm termination.
        self.write_register(5, 0x28C8 if diff else 0x30C8)

    def set_freq(self, freq: int, sync_en: bool = False) -> None:
        """Tune the PLL. Follow with ``wait_for_lock``.

        The VCO core is chosen afresh every time: a small step at the output can be a large
        step at the VCO, or cross from one core to the next.

        Args:
            freq: Output frequency in Hz, as an integer.
            sync_en: Enable phase synchronisation from the SYNC pin.

        Raises:
            TypeError: If ``freq`` is not an integer.
            ValueError: If ``freq`` cannot be produced from the present reference.
        """
        plan = plan_frequency(freq, self.pfd_freq)
        self._write_vco_start(plan)
        self._write_dividers(plan, halve_n=sync_en and plan.divider_log2 > 0)
        self._write_sync(sync_en)
        r0_bits = _pfd_adjust_bits(self.pfd_freq) | (R0_PHASE_SYNC if sync_en else 0)
        self._update_register(0, R0_PFD_ADJ_MASK | R0_PHASE_SYNC, r0_bits)

    def _write_vco_start(self, plan: FrequencyPlan) -> None:
        """Give VCO calibration its start point (partial assist, section 8.1.4.1)."""
        self.write_register(78, plan.band << 1 | 1)
        self.write_register(20, 0x4048 | plan.core << 11)
        self.write_register(17, plan.amplitude)

    def _write_dividers(self, plan: FrequencyPlan, halve_n: bool) -> None:
        """Program output mux, channel divider and N divider."""
        direct = plan.divider_log2 == 0
        self.write_register(75, 0x0800 | CHDIV_CODES[plan.divider_log2] << 6)
        self.write_register(46, 0x07F0 | direct)
        self._update_register(45, 0x3 << 11, direct << 11)

        n, num, den = plan.n, plan.num, self.pfd_freq
        if halve_n:
            # SYNC mode adds a divide-by-2 to the feedback path (table 137). Doubling DEN
            # halves N without rounding.
            den *= 2
            n, num = divmod(plan.vco_hz, den)
        self.write_register(43, num & 0xFFFF)
        self.write_register(42, num >> 16)
        self.write_register(39, den & 0xFFFF)
        self.write_register(38, den >> 16)
        self.write_register(37, (2 if plan.vco_hz >= HIGH_VCO_HZ else 1) << 8 | 5)
        self.write_register(36, n & 0xFFFF)
        self.write_register(34, 0x0010 | n >> 16)

    def _write_sync(self, enabled: bool) -> None:
        """Let the SYNC pin act only in SYNC mode. R0 must be written afterwards."""
        if enabled:
            self.write_register(70, SYNC_MASH_RESET_COUNT)
            self.write_register(69, 0)
        self._update_register(58, R58_IGNORE_SYNC_PINS, 0 if enabled else R58_IGNORE_SYNC_PINS)

    # --- outputs and loop ------------------------------------------------------------------

    def set_output(
        self, enable_a: bool = True, power_a: int = 40, enable_b: bool = False, power_b: int = 40
    ) -> None:
        """Set state and power code (0-63) of both outputs."""
        _check_power(power_a)
        _check_power(power_b)
        self._update_register(45, MAX_POWER, power_b)
        power_down = (0 if enable_a else R44_OUTA_PD) | (0 if enable_b else R44_OUTB_PD)
        self._update_register(
            44, MAX_POWER << 8 | R44_OUTA_PD | R44_OUTB_PD, power_a << 8 | power_down
        )

    def set_output_port(self, ports: "list[str]") -> None:
        """Turn on the listed ports, e.g. ``["A", "B"]``, and turn off any other."""
        if not isinstance(ports, (list, tuple)):
            raise ValueError("Ports must be a list")
        names = [port.upper() for port in ports]
        if not names or any(name not in ("A", "B") for name in names):
            raise ValueError("Ports must be 'A', 'B' or both")
        power_down = (0 if "A" in names else R44_OUTA_PD) | (0 if "B" in names else R44_OUTB_PD)
        self._update_register(44, R44_OUTA_PD | R44_OUTB_PD, power_down)

    def set_output_power(self, port: str, power: int) -> None:
        """Set the power code (0-63) of one port without changing which ports are on."""
        _check_power(power)
        name = port.upper()
        if name == "A":
            self._update_register(44, MAX_POWER << 8, power << 8)
        elif name == "B":
            self._update_register(45, MAX_POWER, power)
        else:
            raise ValueError("Port must be 'A' or 'B'")

    def set_pd_gain(self, gain_setting: int) -> None:
        """Set the charge pump gain code (table 2). This changes the loop bandwidth."""
        if not 0 <= gain_setting <= MAX_PD_GAIN:
            raise ValueError("Charge pump gain must be 0-15")
        self._update_register(14, MAX_PD_GAIN << 3, gain_setting << 3)

    def get_pd_gain(self) -> int:
        """Return the charge pump gain code last set."""
        return self.registers[14] >> 3 & MAX_PD_GAIN
