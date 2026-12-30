"""A radar-synth board running esp-sdr, in software.

The pins drive the LMX2572 model from the repo root's tests/fake_board.py, and whatever that
model puts out appears in the IQ. Replies follow esp-sdr's docs/protocol.md and
docs/rx-controls.md.
"""

import importlib.util
import json
import zlib
from pathlib import Path

import numpy as np

from synthscope.espsdr import PINNED_REVISION
from synthscope.radio import RadioError
from synthscope.serial_link import LinkTimeout

REPO = Path(__file__).resolve().parents[3]
PIN_SCK, PIN_SDI, PIN_CSB, PIN_CE, PIN_REF_EN = 10, 6, 5, 3, 7
BOARD_PINS = (3, 4, 5, 6, 7, 8, 10, 39, 40, 41, 42)
GAIN_MAX = 60
FULL_SCALE = 512
WIFI_DBFS = 0
SPI_BITS = 24


def load_fake_board():
    spec = importlib.util.spec_from_file_location("root_fake_board", REPO / "tests/fake_board.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def dbfs(level):
    return 10 ** (level / 20)


class FakeEspSdr:
    """Stands in for SerialLink. Levels are in dBFS at the highest gain and power code 10."""

    def __init__(self, leak_dbfs=-30.0, noise_dbfs=-50.0, ppm=0.0):
        self.leak_dbfs, self.noise_dbfs, self.ppm = leak_dbfs, noise_dbfs, ppm
        self.board = load_fake_board().FakeBoard()
        self.log = []
        self.pins = dict.fromkeys(BOARD_PINS, "Z")
        self.gain, self.mhz = None, 2412
        self.captures = 0
        self.closed = False
        self.overlapped = False  # a command was sent before the last reply was read
        # Behaviour to vary.
        self.info = "S3SDR 6 burst 16380"
        self.revision = PINNED_REVISION
        self.micropython = False
        self.db_per_power_code = 0.2
        self.divider_leak_dbfs = None  # radiated whether or not output A is on
        self.background_hz = None  # a steady outside signal
        self.background_dbfs = None  # its level, or None for the same as leak_dbfs
        self.receiver_spur_hz = None  # a fixed offset from the receiver's own frequency
        self.stuck_hz = None  # the synthesizer ignores its frequency commands
        self.wifi_in = lambda capture: False
        # Faults, each off until set.
        self.bad_crc = False
        self.short_read = False
        self.refuse = None  # a command prefix that gets an ERR reply
        self.lost = False
        self.lose_after = None  # commands left before the cable comes out
        self.reboot_after_captures = None
        self.interrupt_payload = False
        self._out = bytearray()
        self._partial = bytearray()
        self._shift = []
        self._rng = np.random.default_rng(7)

    # --- Link ------------------------------------------------------------------------------

    def write(self, data):
        self._check_lost()
        self._partial += data
        while b"\n" in self._partial:
            line, _, rest = bytes(self._partial).partition(b"\n")
            self._partial = bytearray(rest)
            if line:
                self._command(line.decode())

    def read_line(self, timeout_s):
        self._check_lost()
        if b"\n" not in self._out:
            self._out.clear()
            raise LinkTimeout("no reply")
        line, _, rest = bytes(self._out).partition(b"\n")
        self._out = bytearray(rest)
        return line

    def read_exact(self, count, timeout_s):
        self._check_lost()
        if self.interrupt_payload:
            self.interrupt_payload = False
            del self._out[: count // 2]
            raise KeyboardInterrupt
        if len(self._out) < count:
            self._out.clear()
            raise LinkTimeout("short read")
        data = bytes(self._out[:count])
        del self._out[:count]
        return data

    def close(self):
        self.closed = True

    # --- device ----------------------------------------------------------------------------

    def queue(self, data):
        """Leave bytes waiting to be read, as after an interrupted run."""
        self._out += data

    def commands(self, prefix):
        return [line for line in self.log if line.startswith(prefix)]

    def _check_lost(self):
        if self.lost:
            raise RadioError("the serial connection was lost")

    def _command(self, line):
        if self.lose_after is not None:
            self.lose_after -= 1
            if self.lose_after < 0:
                self.lost = True
                self._check_lost()
        self.log.append(line)
        self.overlapped |= bool(self._out) and not line.startswith("SYNC")
        self.board.clock.sleep_ms(1)  # The firmware polls for commands once per tick.
        if self.micropython:
            self._out += f">>> {line}\r\nNameError: name isn't defined\r\n".encode()
        elif self.refuse and line.startswith(self.refuse):
            self._out += b"ERR command\n"
        else:
            self._out += self._reply(line)

    def _reply(self, line):
        name, *args = line.split()
        if line == "CAP20 16380 6":
            return self._capture()
        if name == "GPIO":
            self._set_pin(int(args[0]), args[1])
        elif name == "FREQ":
            self.mhz = int(args[0])
        elif name == "GAIN":
            assert args[0] == "MANUAL" and 0 <= int(args[1]) <= GAIN_MAX
            self.gain = int(args[1])
        states = "".join(f" {pin}:{state}" for pin, state in sorted(self.pins.items()))
        limits = {"gain": [0, GAIN_MAX, 1], "rates": [80_000_000, 40_000_000, 16_000_000]}
        replies = {
            "SYNC": line,
            "INFO": self.info,
            "VERSION?": f"VERSION {json.dumps({'revision': self.revision})}",
            "LIMITS?": f"LIMITS {json.dumps(limits)}",
            "GPIO?": f"GPIO{states}",
            "GPIO": f"OK {line}",
            "FREQ": "OK",
            "GAIN": "OK",
            "RELEASE": "OK",
        }
        return f"{replies[name]}\n".encode()

    def _set_pin(self, pin, state):
        rising = state == "1" and self.pins[pin] != "1"
        falling = state == "0" and self.pins[pin] != "0"
        self.pins[pin] = state
        self.board.drive(pin, state == "1")
        if pin == PIN_CSB and falling:
            self._shift = []
        elif pin == PIN_SCK and rising and self.pins[PIN_CSB] == "0":
            self._shift.append(self.pins[PIN_SDI] == "1")
        elif pin == PIN_CSB and rising and self._shift and self.board.level(PIN_CE):
            assert len(self._shift) == SPI_BITS
            word = int("".join("1" if bit else "0" for bit in self._shift), 2)
            assert not word >> 23, "a register read was sent"
            self.board.synth.write(word >> 16, word & 0xFFFF)

    def reboot(self):
        self.pins = dict.fromkeys(BOARD_PINS, "Z")
        self.board.levels.clear()

    # --- radio -----------------------------------------------------------------------------

    def _tones(self):
        """Absolute frequency and level of everything on the air."""
        synth = self.board.synth
        power_db = (synth.field(44, 13, 8) - 10) * self.db_per_power_code
        output_hz = synth.rf_out_hz("A")
        if output_hz:
            yield (self.stuck_hz or output_hz) * (1 + self.ppm * 1e-6), self.leak_dbfs + power_db
        if self.divider_leak_dbfs is not None and synth.locked():
            divided = synth.vco_hz() / 2
            yield divided * (1 + self.ppm * 1e-6), self.divider_leak_dbfs
        if self.background_hz:
            level = self.leak_dbfs if self.background_dbfs is None else self.background_dbfs
            yield self.background_hz, level
        if self.receiver_spur_hz and output_hz:
            yield self.mhz * 1e6 + self.receiver_spur_hz, self.leak_dbfs

    def _complex_noise(self, count, level_dbfs):
        noise = self._rng.standard_normal((2, count)) * dbfs(level_dbfs) / np.sqrt(2)
        return noise[0] + 1j * noise[1]

    def iq(self, count=16_380, rate=16e6):
        t = np.arange(count) / rate
        iq = self._complex_noise(count, self.noise_dbfs)
        for hz, level in self._tones():
            offset = hz - self.mhz * 1e6
            if abs(offset) < rate / 2:
                iq += dbfs(level) * np.exp(2j * np.pi * offset * t)
        if self.wifi_in(self.captures):
            iq += self._complex_noise(count, WIFI_DBFS)
        return iq * dbfs((GAIN_MAX if self.gain is None else self.gain) - GAIN_MAX)

    def _capture(self):
        iq = self.iq()
        self.captures += 1
        payload = encode_iq20(iq)
        crc = zlib.crc32(payload) ^ self.bad_crc
        if self.short_read:
            payload = payload[:-1]
        if self.captures == self.reboot_after_captures:
            self.reboot()
        return f"DATA {len(iq)} {crc:08x} 1024\n".encode() + payload


def encode_iq20(iq):
    """Pack I in bits 0-9 and -Q in bits 10-19, least significant bit first."""
    lowest, highest = -FULL_SCALE, FULL_SCALE - 1
    i = np.clip(np.round(iq.real * FULL_SCALE), lowest, highest).astype(np.int64) & 0x3FF
    q = np.clip(np.round(-iq.imag * FULL_SCALE), lowest, highest).astype(np.int64) & 0x3FF
    words = i | q << 10
    bits = (words[:, None] >> np.arange(20)) & 1
    return np.packbits(bits.astype(np.uint8).ravel(), bitorder="little").tobytes()
