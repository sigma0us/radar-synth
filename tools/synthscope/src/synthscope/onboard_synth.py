"""Run the board's LMX2572 from the computer, through esp-sdr's GPIO commands.

The register values come from firmware/lmx2572.py, which runs here unchanged. esp-sdr can
drive pins but not read them, so there is no register readback and no lock detect.
"""

import importlib.util
import signal
import time
from collections.abc import Callable
from pathlib import Path
from types import FrameType, SimpleNamespace, TracebackType
from typing import Any, NoReturn, Self

from synthscope.espsdr import EspSdr
from synthscope.radio import RadioError

DRIVER_PATH = Path(__file__).resolve().parents[4] / "firmware" / "lmx2572.py"

# ESP32-S3 GPIO numbers and safe levels. firmware/board.py is the source; a test compares them.
PIN_CE, PIN_CSB, PIN_SCK, PIN_SDI = 3, 5, 10, 6
PIN_REF_EN, PIN_REF_SEL = 7, 8
PIN_SYNC, PIN_RAMPCLK, PIN_RAMPDIR, PIN_SYSREFREQ = 39, 4, 40, 41
SAFE_LEVELS = {
    PIN_CE: 0,  # first, because an earlier run may have left the synthesizer on
    PIN_REF_EN: 0,
    PIN_REF_SEL: 1,
    PIN_CSB: 1,
    PIN_SCK: 1,
    PIN_SDI: 0,
    PIN_SYNC: 0,
    PIN_RAMPCLK: 0,
    PIN_RAMPDIR: 0,
    PIN_SYSREFREQ: 0,
}
REFERENCE_HZ = 100_000_000
REFERENCE_STARTUP_MS = 10
LOCK_WAIT_S = 0.1  # The firmware's own limit for reaching lock, which cannot be seen from here.
OUTPUT_REGISTER, OUTPUT_A_OFF_BIT = 44, 6
ENDING_SIGNALS = (signal.SIGTERM, signal.SIGHUP)  # SIGHUP: the terminal was closed
SIGNAL_EXIT_BASE = 128
RF_MAY_BE_ON = "the synthesizer may still be on: remove power from the board"


def _no_readback(*_args: object) -> NoReturn:
    raise NotImplementedError("esp-sdr cannot read pins, so lock and registers are unknown")


class _Pins:
    """GPIO outputs that skip commands which would change nothing."""

    def __init__(self, radio: EspSdr) -> None:
        self._radio = radio
        self.levels: dict[int, int] = {}

    def set(self, pin: int, level: int) -> None:
        if self.levels.get(pin) != level:
            self._radio.set_pin(pin, level)
            self.levels[pin] = level


class _OutputPin:
    """The part of MicroPython's Pin that the driver uses."""

    def __init__(self, pins: _Pins, number: int) -> None:
        self._pins, self._number = pins, number

    def value(self, level: int) -> None:
        self._pins.set(self._number, level)


class _GpioSpi:
    """SPI mode 3, write only: data changes while the clock is low and is taken as it rises."""

    write_readinto = staticmethod(_no_readback)

    def __init__(self, pins: _Pins) -> None:
        self._pins = pins

    def write(self, data: bytes) -> None:
        for byte in data:
            for position in range(7, -1, -1):
                self._pins.set(PIN_SCK, 0)
                self._pins.set(PIN_SDI, byte >> position & 1)
                self._pins.set(PIN_SCK, 1)


def _sleep_ms(duration_ms: int) -> None:
    time.sleep(duration_ms / 1000)


def _load_driver(pins: _Pins) -> Any:  # noqa: ANN401 - MicroPython source without usable types
    """Create the firmware's LMX2572 driver on these pins, holding the chip disabled."""
    spec = importlib.util.spec_from_file_location("radar_synth_lmx2572", DRIVER_PATH)
    if spec is None or spec.loader is None:
        raise RadioError(f"cannot load the synthesizer driver from {DRIVER_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Replaces the name in this private copy only, not Python's time module.
    vars(module)["time"] = SimpleNamespace(sleep_ms=_sleep_ms, ticks_ms=_no_readback)
    return module.LMX2572(
        spi=_GpioSpi(pins),
        cs=_OutputPin(pins, PIN_CSB),
        en=_OutputPin(pins, PIN_CE),
        lock_pin=SimpleNamespace(value=_no_readback),
        ref_freq=REFERENCE_HZ,
    )


def _attempt(step: Callable[[], None]) -> RadioError | None:
    try:
        step()
    except RadioError as exc:
        return exc
    return None


def _terminate(number: int, _frame: FrameType | None) -> NoReturn:
    raise SystemExit(SIGNAL_EXIT_BASE + number)


class OnboardSynth:
    """The synthesizer and its reference, switched off again when the ``with`` block ends."""

    def __init__(self, radio: EspSdr) -> None:
        """Prepare to use a connected device. Nothing is sent until ``__enter__``.

        Args:
            radio: The board's ESP32-S3, running esp-sdr.
        """
        self._radio = radio
        self._pins = _Pins(radio)
        self._driver: Any = None
        self._old_handlers: dict[signal.Signals, Any] = {}

    def __enter__(self) -> Self:
        """Put every pin at its safe level.

        Raises:
            RadioError: If the device fails. Everything is switched off first if possible.
        """
        for ending in ENDING_SIGNALS:
            self._old_handlers[ending] = signal.signal(ending, _terminate)
        try:
            for pin, level in SAFE_LEVELS.items():
                self._pins.set(pin, level)
            self._driver = _load_driver(self._pins)
        except BaseException as exc:
            # Python does not call __exit__ now, and an earlier run may have left RF on.
            self._finish(exc)
            raise
        return self

    def __exit__(
        self,
        _kind: type[BaseException] | None,
        error: BaseException | None,
        _trace: TracebackType | None,
    ) -> None:
        """Switch the synthesizer and reference off, whatever went wrong.

        Args:
            _kind: Type of the error that ended the block, if any.
            error: That error. It is kept, with a note if the shutdown also fails.
            _trace: Its traceback.

        Raises:
            RadioError: If the shutdown fails and there was no earlier error.
        """
        self._finish(error)

    def start(self, freq_hz: int, power: int) -> None:
        """Start the reference and the PLL, leaving output A off.

        Args:
            freq_hz: Output frequency in Hz.
            power: Output power code, 0 to 63.
        """
        self._pins.set(PIN_REF_SEL, 1)
        self._pins.set(PIN_REF_EN, 1)
        _sleep_ms(REFERENCE_STARTUP_MS)
        self._driver.enable()
        self._driver.reset()  # also turns both outputs off
        self.set_power(power)
        self.set_freq(freq_hz)

    def set_output(self, on: bool) -> None:
        """Turn the output A buffer on or off. The PLL and its divider keep running.

        Args:
            on: Whether output A is on.
        """
        self._driver.set_bit(OUTPUT_REGISTER, OUTPUT_A_OFF_BIT, not on)

    def set_power(self, power: int) -> None:
        """Set the output A power code.

        Args:
            power: 0 to 63.
        """
        self._driver.set_output_power("A", power)

    def set_freq(self, freq_hz: int) -> None:
        """Tune the PLL and allow it time to lock. Whether it did cannot be seen from here.

        Args:
            freq_hz: Output frequency in Hz.
        """
        self._driver.set_freq(freq_hz)
        time.sleep(LOCK_WAIT_S)

    def chip_off(self) -> None:
        """Drive CE low."""
        self._driver.disable()

    def check_pins(self) -> None:
        """Confirm that the device still drives every pin as it was told to.

        Raises:
            RadioError: If not. A restart releases the pins, which would look like RF off.
        """
        states = self._radio.pin_states()
        wrong = [pin for pin, level in self._pins.levels.items() if states.get(pin) != str(level)]
        if wrong:
            raise RadioError(f"the ESP32-S3 restarted during the test (GPIO {wrong} changed)")

    def _finish(self, error: BaseException | None) -> None:
        """Shut down without interruption, and say so if RF may still be on."""
        self._old_handlers[signal.SIGINT] = signal.getsignal(signal.SIGINT)
        for number in self._old_handlers:
            signal.signal(number, signal.SIG_IGN)
        try:
            failure = self._shut_down()
        finally:
            for number, handler in self._old_handlers.items():
                signal.signal(number, handler)
        if failure is None:
            return
        if error is None:
            raise RadioError(f"{failure}; {RF_MAY_BE_ON}") from failure
        error.add_note(f"Shutdown failed too ({failure}); {RF_MAY_BE_ON}")

    def _shut_down(self) -> RadioError | None:
        """Try every step even if an earlier one fails, and return the first failure."""
        steps: list[Callable[[], None]] = [
            self._radio.resync,
            lambda: self._radio.set_pin(PIN_CE, 0),
            lambda: self._radio.set_pin(PIN_REF_EN, 0),
            self._radio.release,
        ]
        failures = [failure for failure in map(_attempt, steps) if failure is not None]
        return failures[0] if failures else None
