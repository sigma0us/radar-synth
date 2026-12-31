"""A stand-in board: the firmware's own LMX2572 driver on a chip that always locks."""

import contextlib
import importlib.util
import io
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from radar_synth.synth.serial_link import BoardError

STARTUP_BYTES = bytes((0x22, 0x42, 0xBB, 0xE6, 0x3E, 0x6E))  # what a Si570 may hold
DRIVER_PATH = Path(__file__).resolve().parents[4] / "firmware" / "lmx2572.py"
LOCKED_STATUS = 2 << 9  # R110: tuning voltage in range


class _Clock:
    """Milliseconds that pass only while the board sleeps."""

    def __init__(self) -> None:
        self._now_ms = 0

    def sleep_ms(self, duration_ms: int) -> None:
        self._now_ms += duration_ms

    def ticks_ms(self) -> int:
        return self._now_ms

    @staticmethod
    def ticks_diff(end: int, start: int) -> int:
        return end - start


class _Pin:
    """Remembers its level."""

    def __init__(self, level: int = 1) -> None:
        self._level = level

    def value(self, level: int | None = None) -> int:
        if level is not None:
            self._level = level
        return self._level


class _Chip:
    """Remembers register writes, and answers reads."""

    def __init__(self, reference: _Pin) -> None:
        self._registers: dict[int, int] = {}
        self._reference = reference

    def value(self, _level: int | None = None) -> int:
        """The lock-detect pin: high whenever there is a reference."""
        return self._reference.value()

    def _status(self, register: int) -> int:
        """The VCO calibration's result: just what the driver told it to start from."""
        core, band = self._registers[20] >> 11 & 0x7, self._registers[78] >> 1 & 0xFF
        locked = LOCKED_STATUS * self._reference.value()
        return {110: locked | core << 5, 111: band, 112: self._registers[17]}[register]

    def write(self, data: bytes) -> None:
        self._registers[data[0]] = data[1] << 8 | data[2]

    def write_readinto(self, sent: bytes, received: bytearray) -> None:
        register = sent[0] & 0x7F
        value = (self._status(register) if register in (110, 111, 112)
                 else self._registers.get(register, 0))
        received[1:] = value.to_bytes(2)


def _load_driver(clock: _Clock) -> Any:  # noqa: ANN401 - MicroPython source without usable types
    spec = importlib.util.spec_from_file_location("radar_synth_lmx2572", DRIVER_PATH)
    if spec is None or spec.loader is None or not DRIVER_PATH.exists():
        raise BoardError(f"cannot load the synthesizer driver from {DRIVER_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Replaces the name in this private copy only, not Python's time module.
    vars(module)["time"] = clock
    return module.LMX2572


class SimBoard:
    """A board that has just powered up. Nothing carries over to the next command."""

    def __init__(self) -> None:
        """Start the synthesizer as the firmware does."""
        clock, reference = _Clock(), _Pin()
        chip = _Chip(reference)
        pll = _load_driver(clock)(spi=chip, cs=_Pin(), en=_Pin(), lock_pin=chip)
        pll.enable()
        pll.setup()
        si570 = SimpleNamespace(readfrom_mem=lambda _address, _first, _count: STARTUP_BYTES)
        pins = SimpleNamespace(
            time=clock, REF_CLK_EN=reference, REF_CLK_SEL=_Pin(),
            enable_internal_reference=lambda: reference.value(1),
            create_default_i2c=lambda: si570)
        self._globals = {"pll": pll, "pins": pins}

    def run(self, code: str) -> str:
        """Run code beside the driver and return what it printed.

        Args:
            code: One of the scripts in ``radar_synth.synth.control``.

        Returns:
            The printed text.
        """
        printed = io.StringIO()
        with contextlib.redirect_stdout(printed):
            exec(code, self._globals)  # noqa: S102 - our own scripts only
        return printed.getvalue()
