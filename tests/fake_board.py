"""Register-level model of the radar-synth board, for running the firmware on a host.

Pin numbers come from the KiCad netlist and register rules from the LMX2572 (SNAS740B) and
Si570 (Rev 1.6) datasheets. Neither is taken from the firmware, so a firmware mistake shows
up as a disagreement.
"""

import types

# ESP32-S3 GPIO numbers, from hardware/radar-synth.kicad_sch.
PIN_CE, PIN_CSB, PIN_MUXOUT = 3, 5, 42
PIN_SCK, PIN_SDI = 10, 6
PIN_REF_EN, PIN_REF_SEL = 7, 8
PIN_RF_SUPPLY = 13
# Every output wired to a chip on the switched RF supply.
RF_CONTROL_PINS = (PIN_CE, PIN_CSB, PIN_SCK, PIN_SDI, 39, 4, 40, 41, PIN_REF_EN, PIN_REF_SEL)

INTERNAL_REF_HZ = 100_000_000
LOCK_TIME_MS = 1
SI570_STARTUP_MS = 10
# LT3045 output within 1%: 4.6 x 33k x 1.1 uF, with the SET capacitor at its upper tolerance.
RF_SUPPLY_STARTUP_MS = 167
SI570_NEWFREQ_TIMEOUT_MS = 10
SI570_ADDRESS = 0x55
# 100 MHz start-up: HS_DIV = 5, N1 = 10, with a crystal 150 ppm above its 114.285 MHz nominal.
SI570_NVM = {7: 0x22, 8: 0x42, 9: 0xBB, 10: 0xE6, 11: 0x3E, 12: 0x6E}

VCO_CORES_MHZ = {
    1: (3200, 3650),
    2: (3650, 4200),
    3: (4200, 4650),
    4: (4650, 5200),
    5: (5200, 5750),
    6: (5750, 6400),
}
CHANNEL_DIVIDERS = {0: 2, 1: 4, 3: 8, 5: 16, 7: 32, 9: 64, 12: 128, 14: 256}

# Bits the datasheet says must hold a fixed value: register -> (mask, value).
FIXED_FIELDS = {
    0: (0x3418, 0x2018),
    1: (0xFFF8, 0x0808),
    5: (0xE7FF, 0x20C8),
    6: (0x07FF, 0x0002),
    7: (0xBFFF, 0x00B2),
    8: (0xB7FF, 0x2000),
    9: (0xAFFF, 0x0004),
    10: (0xF07F, 0x1078),
    11: (0xF00F, 0xB008),
    12: (0xF000, 0x5000),
    14: (0xFF87, 0x1800),
    16: (0xFE00, 0x0000),
    17: (0xFE00, 0x0000),
    19: (0xFF00, 0x2700),
    20: (0xC3FF, 0x4048),
    29: (0xFFFF, 0x0000),
    30: (0xFFFF, 0x18A6),
    34: (0xFFF8, 0x0010),
    37: (0x40FF, 0x0005),
    44: (0xC018, 0x0000),
    45: (0xE7C0, 0xC600),
    46: (0xFFFC, 0x07F0),
    52: (0xFFFF, 0x0421),
    57: (0xFFFF, 0x0020),
    58: (0x01FF, 0x0001),
    59: (0xFFFE, 0x0000),
    71: (0xFF03, 0x0001),
    72: (0xF800, 0x0000),
    75: (0xF83F, 0x0800),
    78: (0xF401, 0x0001),
    114: (0xFB80, 0x7800),
    115: (0xFF07, 0x0000),
}


class FakeClock:
    """Millisecond clock that only moves when the firmware sleeps."""

    def __init__(self):
        self.now_ms = 0

    def sleep_ms(self, duration_ms):
        self.now_ms += duration_ms

    def sleep(self, duration_s):
        self.now_ms += round(duration_s * 1000)

    def ticks_ms(self):
        return self.now_ms

    @staticmethod
    def ticks_diff(end, start):
        return end - start


class FakeLmx2572:
    """LMX2572 behaviour the driver depends on: registers, calibration, lock and RF outputs."""

    def __init__(self, board):
        self._board = board
        self.registers = {}
        self.violations = []
        self.calibrations = 0
        self.emissions = []
        self.stuck_unlocked = False
        self.corrupt_reads = False
        # Faults for the computer's self-test to find.
        self.stuck_low = {}  # register -> bits that cannot be set
        self.dead_vco_hz = set()  # where the loop does not lock
        self.stuck_band = None
        self.stuck_muxout = None
        self.lock_time_ms = LOCK_TIME_MS
        self._latched = None
        self._calibrated_at_ms = 0

    def lose_power(self):
        self.registers = {}
        self._latched = None

    def field(self, register, high, low, source=None):
        registers = self.registers if source is None else source
        return (registers.get(register, 0) >> low) & ((1 << (high - low + 1)) - 1)

    def write(self, register, value):
        if register == 0 and value & 0x2:
            self.registers = {0: 0x221C}
            self._latched = None
            return
        value &= ~self.stuck_low.get(register, 0)
        mask, fixed = FIXED_FIELDS.get(register, (0, 0))
        if value & mask != fixed:
            self.violations.append(f"R{register}=0x{value:04X}")
        self.registers[register] = value
        if register == 0 and value & 0x8:
            self.calibrations += 1
            self._latched = dict(self.registers)
            self._latched["ref_hz"] = self._board.reference_hz()
            self._calibrated_at_ms = self._board.clock.now_ms
        self._record_emission()

    def read(self, register):
        if not self._board.level(PIN_CE) or self.field(0, 2, 2):
            return 0xFFFF
        if self.corrupt_reads:
            return 0xDEAD
        if register == 110:
            return (2 << 9 if self.locked() else 0) | self.vco_core() << 5
        if register in (111, 112):
            return self._calibration_result(register)
        return self.registers.get(register, 0)

    def _calibration_result(self, register):
        """Band (R111) and amplitude (R112). Nothing calibrates without a clock."""
        if self._latched is None or not self._latched["ref_hz"]:
            return 0
        if register == 112:
            return self.field(17, 8, 0, self._latched)
        return self.field(78, 8, 1, self._latched) if self.stuck_band is None else self.stuck_band

    def pfd_hz(self):
        r = self._latched
        numerator = r["ref_hz"] * (1 + self.field(9, 12, 12, r)) * self.field(10, 11, 7, r)
        return numerator / (self.field(12, 11, 0, r) * self.field(11, 11, 4, r))

    def vco_hz(self):
        """VCO frequency the N divider asks for, whether or not the loop can lock there."""
        r = self._latched
        n = self.field(34, 2, 0, r) << 16 | r.get(36, 0)
        num = r.get(42, 0) << 16 | r.get(43, 0)
        den = r.get(38, 0) << 16 | r.get(39, 0)
        # SYNC mode puts an extra divide-by-2 in the feedback path when the divider is in use.
        extra = 2 if self.field(0, 14, 14, r) and self.field(45, 12, 11, r) == 0 else 1
        return (n * den + num) * self.pfd_hz() * extra / den

    def vco_core(self):
        r = self._latched
        if r is None:
            return 0
        if self.field(20, 10, 10, r):
            return self.field(20, 13, 11, r)
        mhz = self.vco_hz() / 1e6
        return next((c for c, (lo, hi) in VCO_CORES_MHZ.items() if lo <= mhz <= hi), 0)

    def locked(self):
        if self._latched is None or not self._latched["ref_hz"] or self.stuck_unlocked:
            return False
        if not self._board.level(PIN_CE) or self.registers.get(0, 0) & 0x1:
            return False
        if not self._board.reference_hz() or round(self.vco_hz()) in self.dead_vco_hz:
            return False
        if self._board.clock.now_ms - self._calibrated_at_ms < self.lock_time_ms:
            return False
        low, high = VCO_CORES_MHZ.get(self.vco_core(), (0, 0))
        return low <= self.vco_hz() / 1e6 <= high and self._pfd_settings_ok()

    def _pfd_settings_ok(self):
        r, pfd, vco = self._latched, self.pfd_hz(), self.vco_hz()
        hpfd = 0 if pfd <= 37.5e6 else 1 if pfd <= 75e6 else 2 if pfd <= 100e6 else 3
        delays = {2: 1 if vco < 4e9 else 2, 3: 2 if vco < 4.9e9 else 3}
        return (
            self.field(0, 8, 7, r) == hpfd
            and self.field(37, 13, 8, r) == delays[self.field(44, 2, 0, r)]
        )

    def muxout(self):
        """Lock detect. The real chip holds it low while ramping, though the datasheet is silent."""
        if self.stuck_muxout is not None:
            return self.stuck_muxout
        ramping = self.field(0, 15, 15)
        return int(bool(self.field(0, 2, 2)) and self.locked() and not ramping)

    def rf_out_hz(self, port):
        """Frequency leaving a port, or None when its buffer is off or the loop is unlocked."""
        powered_down = self.field(44, 6, 6) if port == "A" else self.field(44, 7, 7)
        if powered_down or not self.locked():
            return None
        mux = self.field(45, 12, 11) if port == "A" else self.field(46, 1, 0)
        if mux == 1:
            return self.vco_hz()
        return self.vco_hz() / CHANNEL_DIVIDERS[self.field(75, 10, 6)]

    def _record_emission(self):
        """Log every state in which an output buffer is on without a lock and without mute."""
        buffers_on = self.field(44, 7, 6) != 0b11 and 44 in self.registers
        if buffers_on and not self.locked() and not self.field(0, 9, 9):
            self.emissions.append(dict(self.registers))


class FakeSi570:
    """Si570 behaviour: NVM recall, frozen reprogramming and the NewFreq handshake."""

    def __init__(self, board):
        self._board = board
        self._unfrozen_at_ms = None
        self.silent = False
        self.load(SI570_NVM, INTERNAL_REF_HZ)

    def load(self, registers, output_hz):
        """Set the factory configuration held in NVM."""
        self._nvm = dict(registers)
        self.registers = dict(registers)
        self._active = dict(registers)
        hs_div, n1, rfreq = self._decode(registers)
        self._crystal_hz = output_hz * hs_div * n1 / rfreq

    def lose_power(self):
        self.registers = dict(self._nvm)
        self._active = dict(self._nvm)

    @staticmethod
    def _decode(r):
        hs_div = (r[7] >> 5) + 4
        n1 = ((r[7] & 0x1F) << 2 | r[8] >> 6) + 1
        if n1 > 1 and n1 % 2:
            n1 += 1  # The datasheet rounds illegal odd dividers up.
        rfreq = (r[8] & 0x3F) << 32 | r[9] << 24 | r[10] << 16 | r[11] << 8 | r[12]
        return hs_div, n1, rfreq / (1 << 28)

    def write(self, register, value):
        frozen = self.registers.get(137, 0) & 0x10
        now = self._board.clock.now_ms
        if register in SI570_NVM and not frozen:
            raise AssertionError(f"Si570 R{register} written while the DCO is running")
        if register == 137 and frozen and not value & 0x10:
            self._unfrozen_at_ms = now
        if register == 135 and value & 0x01:
            self.registers.update(self._nvm)
            self._active = dict(self._nvm)
        if register == 135 and value & 0x40:
            unfrozen_at = self._unfrozen_at_ms
            if unfrozen_at is None or now - unfrozen_at > SI570_NEWFREQ_TIMEOUT_MS:
                raise AssertionError("Si570 NewFreq outside the unfreeze window")
            self._active = {r: self.registers[r] for r in SI570_NVM}
        self.registers[register] = value & ~0x41 if register == 135 else value

    def dividers(self):
        return self._decode(self._active)

    def dco_hz(self):
        return self._crystal_hz * self.dividers()[2]

    def output_hz(self):
        hs_div, n1, _ = self.dividers()
        return self.dco_hz() / (hs_div * n1)


class FakeBoard:
    """Pins, clocks and buses wired as on the schematic.

    Boards made before the LT3045 have nothing on GPIO13, and their RF supply is always on.
    """

    def __init__(self, switched_supply=True):
        self.switched_supply = switched_supply
        self.backfed = set()
        self.spi_pins = {}
        self._supply_enabled_at_ms = None
        self.clock = FakeClock()
        self.levels = {}
        self.configured = {}
        self._ref_enabled_at_ms = None
        self.synth = FakeLmx2572(self)
        self.si570 = FakeSi570(self)
        self.machine = _make_machine(self)

    def level(self, pin):
        return self.levels.get(pin, 0)

    def rf_powered(self):
        """Whether the synthesizer and the reference have their 3.3 V."""
        if not self.switched_supply:
            return True
        if not self.level(PIN_RF_SUPPLY):
            return False
        return self.clock.now_ms - self._supply_enabled_at_ms >= RF_SUPPLY_STARTUP_MS

    def _switch_supply(self, value):
        if value and not self.level(PIN_RF_SUPPLY):
            self._supply_enabled_at_ms = self.clock.now_ms
        if self.switched_supply and not value:
            self.synth.lose_power()
            self.si570.lose_power()
            self.backfed.update(pin for pin in RF_CONTROL_PINS if self.level(pin))

    def drive(self, pin, value):
        value = int(bool(value))
        if pin == PIN_RF_SUPPLY:
            self._switch_supply(value)
        if pin in RF_CONTROL_PINS and value and not self.rf_powered():
            self.backfed.add(pin)
        if pin == PIN_REF_EN and value and not self.level(pin):
            self._ref_enabled_at_ms = self.clock.now_ms
        self.levels[pin] = value

    def reference_hz(self):
        """Clock at OSCin: needs OE high (570C option), buffer selected, and start-up time."""
        if not (self.rf_powered() and self.level(PIN_REF_EN) and self.level(PIN_REF_SEL)):
            return 0
        if self.clock.now_ms - self._ref_enabled_at_ms < SI570_STARTUP_MS:
            return 0
        return round(self.si570.output_hz())


def _make_machine(board):  # noqa: C901 - one small class per peripheral
    """Build a stand-in for MicroPython's ``machine`` module bound to one board."""

    class Pin:
        IN, OUT = 0, 1

        def __init__(self, number, mode=None, value=None):
            self.number = number
            if mode is not None:
                board.configured[number] = mode
            if value is not None:
                self.value(value)

        def init(self, mode, value):
            board.configured[self.number] = mode
            self.value(value)

        def value(self, level=None):
            if level is not None:
                # A pin that the SPI peripheral owns ignores the GPIO level.
                if self.number not in board.spi_pins:
                    board.drive(self.number, level)
                return None
            return board.synth.muxout() if self.number == PIN_MUXOUT else board.level(self.number)

        def on(self):
            board.drive(self.number, 1)

        def off(self):
            board.drive(self.number, 0)

    class SPI:
        def __init__(self, *_args, polarity=0, sck=None, mosi=None, **_kwargs):
            idle = ((sck, polarity), (mosi, 0))
            self._pins = {pin.number: level for pin, level in idle if pin}
            board.spi_pins.update(self._pins)
            for number, level in self._pins.items():
                board.drive(number, level)

        def deinit(self):
            for number in self._pins:
                board.spi_pins.pop(number, None)

        def write(self, data):
            assert board.level(PIN_CSB) == 0, "SPI write without chip select"
            assert len(data) == 3
            assert not data[0] & 0x80
            if board.level(PIN_CE) and board.rf_powered():
                board.synth.write(data[0], data[1] << 8 | data[2])

        def write_readinto(self, tx, rx):
            assert board.level(PIN_CSB) == 0, "SPI read without chip select"
            assert tx[0] & 0x80
            value = board.synth.read(tx[0] & 0x7F)
            rx[1], rx[2] = value >> 8, value & 0xFF

    class I2C:
        def __init__(self, *_args, **_kwargs):
            pass

        def writeto_mem(self, address, register, data):
            assert address == SI570_ADDRESS
            for offset, value in enumerate(data):
                board.si570.write(register + offset, value)

        def readfrom_mem(self, address, register, count):
            assert address == SI570_ADDRESS
            if board.si570.silent:
                raise OSError(19, "ENODEV")
            return bytes(board.si570.registers.get(register + i, 0) for i in range(count))

    class Timer:
        PERIODIC = 1

        def __init__(self, *_args):
            pass

        def init(self, **kwargs):
            board.heartbeat = kwargs["callback"]

    machine = types.ModuleType("machine")
    machine.Pin, machine.SPI, machine.I2C, machine.Timer = Pin, SPI, I2C, Timer
    machine.ADC = machine.SoftSPI = object
    return machine
