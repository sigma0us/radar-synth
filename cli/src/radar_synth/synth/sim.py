"""A stand-in board: the firmware's own LMX2572 driver on a chip that always locks."""

import contextlib
import importlib.util
import io
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from radar_synth.synth.serial_link import BoardError

DRIVER_PATH = Path(__file__).resolve().parents[4] / "firmware" / "lmx2572.py"
LOCKED_STATUS = 2 << 9  # R110: tuning voltage in range
STATUS_REGISTER = 110


class _Chip:
    """Remembers register writes, and answers reads."""

    def __init__(self) -> None:
        self._registers: dict[int, int] = {}

    def write(self, data: bytes) -> None:
        self._registers[data[0]] = data[1] << 8 | data[2]

    def write_readinto(self, sent: bytes, received: bytearray) -> None:
        register = sent[0] & 0x7F
        value = LOCKED_STATUS if register == STATUS_REGISTER else self._registers.get(register, 0)
        received[1:] = value.to_bytes(2)


def _load_driver() -> Any:  # noqa: ANN401 - MicroPython source without usable types
    spec = importlib.util.spec_from_file_location("radar_synth_lmx2572", DRIVER_PATH)
    if spec is None or spec.loader is None or not DRIVER_PATH.exists():
        raise BoardError(f"cannot load the synthesizer driver from {DRIVER_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Replaces the name in this private copy only, not Python's time module.
    vars(module)["time"] = SimpleNamespace(
        sleep_ms=lambda _duration: None,
        ticks_ms=lambda: time.monotonic_ns() // 1_000_000,
        ticks_diff=lambda end, start: end - start,
    )
    return module.LMX2572


class SimBoard:
    """A board that has just powered up. Nothing carries over to the next command."""

    def __init__(self) -> None:
        """Start the synthesizer as the firmware does."""
        pin = SimpleNamespace(value=lambda _level=None: 1)
        pll = _load_driver()(spi=_Chip(), cs=pin, en=pin, lock_pin=pin)
        pll.enable()
        pll.setup()
        self._globals = {"pll": pll}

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
