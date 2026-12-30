"""MicroPython driver for the Skyworks Si570 programmable oscillator.

Section numbers refer to the Si570/Si571 datasheet, Rev 1.6. This covers the 20 and 50 ppm
CMOS parts, which use registers 7-12; the board carries a 570CAC000121DG.

Frequencies are integers in Hz: RFREQ has 38 bits and the ESP32's floats only 24.
"""

import time
from collections import namedtuple

try:
    from typing import TYPE_CHECKING
except ImportError:  # MicroPython has no typing module.
    TYPE_CHECKING = False

if TYPE_CHECKING:
    from machine import I2C

FIRST_REGISTER = 7
REGISTER_COUNT = 6
CONTROL_REGISTER = 135
FREEZE_REGISTER = 137
RECALL = 0x01
NEW_FREQ = 0x40
FREEZE_DCO = 0x10

MIN_OUTPUT_HZ = 10_000_000
MAX_CMOS_OUTPUT_HZ = 160_000_000
MIN_DCO_HZ = 4_850_000_000
MAX_DCO_HZ = 5_670_000_000
# Highest first: for equal DCO frequencies the datasheet prefers a high HS_DIV and a low N1.
HS_DIVIDERS = (11, 9, 7, 6, 5, 4)
MAX_N1 = 128
HS_DIV_OFFSET = 4
SETTLE_MS = 10

Si570Config = namedtuple("Si570Config", ("hs_div", "n1", "rfreq"))


def _decode(registers: bytes) -> Si570Config:
    """Split registers 7-12 into divider ratios and the raw 38-bit RFREQ."""
    hs_div = (registers[0] >> 5) + HS_DIV_OFFSET
    n1 = ((registers[0] & 0x1F) << 2 | registers[1] >> 6) + 1
    if n1 > 1 and n1 % 2:
        n1 += 1  # The chip rounds illegal odd ratios up.
    rfreq = registers[1] & 0x3F
    for value in registers[2:]:
        rfreq = rfreq << 8 | value
    return Si570Config(hs_div, n1, rfreq)


def _encode(config: Si570Config) -> bytes:
    """Pack divider ratios and RFREQ into registers 7-12. N1 is stored as the ratio minus 1."""
    n1_code = config.n1 - 1
    rfreq = config.rfreq
    return bytes(
        (
            (config.hs_div - HS_DIV_OFFSET) << 5 | n1_code >> 2,
            (n1_code & 0x3) << 6 | rfreq >> 32,
            rfreq >> 24 & 0xFF,
            rfreq >> 16 & 0xFF,
            rfreq >> 8 & 0xFF,
            rfreq & 0xFF,
        )
    )


def _choose_dividers(freq_hz: int) -> "tuple[int, int]":
    """Return HS_DIV and N1 for the lowest DCO frequency in range, which saves power."""
    best = None
    for hs_div in HS_DIVIDERS:
        n1 = -(-MIN_DCO_HZ // (freq_hz * hs_div))
        if n1 > 1 and n1 % 2:
            n1 += 1
        dco_hz = freq_hz * hs_div * n1
        if n1 <= MAX_N1 and dco_hz <= MAX_DCO_HZ and (best is None or dco_hz < best[0]):
            best = (dco_hz, hs_div, n1)
    if best is None:
        raise ValueError(f"No Si570 divider setting gives {freq_hz} Hz")
    return best[1], best[2]


class Si570:
    """One Si570 on an I2C bus."""

    def __init__(self, i2c: "I2C", address: int, startup_freq: int = 100_000_000) -> None:
        """Store the bus and the factory frequency.

        Args:
            i2c: I2C bus, up to 400 kHz.
            address: 7-bit address, set by the part number.
            startup_freq: Factory start-up frequency in Hz, also set by the part number. It
                calibrates out the crystal, which varies by up to 2000 ppm between parts.
        """
        self.i2c = i2c
        self.address = address
        self.startup_freq = startup_freq
        self.startup = None
        self.config = None

    def _write(self, register: int, value: int) -> None:
        self.i2c.writeto_mem(self.address, register, bytes((value,)))

    def read_startup_configuration(self) -> None:
        """Return the chip to its factory frequency and read that configuration.

        This moves the output, so do it before the PLL that uses this clock is set up.
        """
        self._write(CONTROL_REGISTER, RECALL)
        time.sleep_ms(SETTLE_MS)
        raw = self.i2c.readfrom_mem(self.address, FIRST_REGISTER, REGISTER_COUNT)
        self.startup = _decode(raw)
        self.config = self.startup

    def _require_startup(self) -> None:
        if self.startup is None:
            self.read_startup_configuration()

    def calculate_frequencies(self) -> int:
        """Return the output frequency in Hz for the present configuration."""
        self._require_startup()
        start, now = self.startup, self.config
        numerator = self.startup_freq * now.rfreq * start.hs_div * start.n1
        denominator = start.rfreq * now.hs_div * now.n1
        return (numerator + denominator // 2) // denominator

    def set_freq(self, desired_freq: int) -> None:
        """Set the output frequency and wait for it to settle.

        The output stops briefly, so any PLL that uses this clock must be recalibrated.

        Args:
            desired_freq: Output frequency in Hz, as an integer.

        Raises:
            TypeError: If ``desired_freq`` is not an integer.
            ValueError: If it is outside the CMOS output range.
        """
        if not isinstance(desired_freq, int):
            raise TypeError("desired_freq must be an integer in Hz, e.g. 100_000_000")
        if not MIN_OUTPUT_HZ <= desired_freq <= MAX_CMOS_OUTPUT_HZ:
            raise ValueError("Si570 CMOS output must be 10-160 MHz")
        self._require_startup()
        hs_div, n1 = _choose_dividers(desired_freq)
        # RFREQ scales with the DCO frequency, so the crystal frequency cancels out.
        start = self.startup
        numerator = start.rfreq * desired_freq * hs_div * n1
        rfreq = numerator // (self.startup_freq * start.hs_div * start.n1)
        config = Si570Config(hs_div, n1, rfreq)

        # Section 3.1.2.1. NewFreq must follow the unfreeze within 10 ms.
        self._write(FREEZE_REGISTER, FREEZE_DCO)
        for offset, value in enumerate(_encode(config)):
            self._write(FIRST_REGISTER + offset, value)
        self._write(FREEZE_REGISTER, 0x00)
        self._write(CONTROL_REGISTER, NEW_FREQ)
        time.sleep_ms(SETTLE_MS)
        self.config = config

    def dump_register(self) -> None:
        """Print the configuration registers and the frequency they give."""
        self._require_startup()
        for offset, value in enumerate(_encode(self.config)):
            print(f"R{FIRST_REGISTER + offset}=0x{value:02X}")  # noqa: T201
        print(  # noqa: T201
            f"HS_DIV={self.config.hs_div} N1={self.config.n1} "
            f"output={self.calculate_frequencies()} Hz"
        )
