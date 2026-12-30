"""Bytes and lines over a serial port, with a time limit on every read."""

import termios
from collections.abc import Generator
from contextlib import contextmanager
from typing import Protocol

import serial

BAUD = 115_200  # Has no effect on the ESP32-S3's native USB port.
WRITE_TIMEOUT_S = 2.0


class BoardError(RuntimeError):
    """The board is missing, or did not answer as expected."""


class LinkTimeout(BoardError):
    """The device did not send enough in time."""


class Link(Protocol):
    """A byte stream to a device that answers in lines and counted blocks."""

    def write(self, data: bytes) -> None:
        """Send bytes."""
        ...

    def read_line(self, timeout_s: float) -> bytes:
        """Read up to the next newline, which is not returned."""
        ...

    def read_exact(self, count: int, timeout_s: float) -> bytes:
        """Read a fixed number of bytes."""
        ...

    def close(self) -> None:
        """Close the port."""
        ...


@contextmanager
def _reporting(port: str) -> Generator[None]:
    """Turn every kind of port failure into a BoardError. An unplugged cable raises termios's."""
    try:
        yield
    except (OSError, termios.error) as exc:
        raise BoardError(f"serial port {port} failed: {exc}") from exc


class SerialLink:
    """A Link over a real serial port."""

    def __init__(self, port: str) -> None:
        """Open a port for this program alone.

        DTR and RTS keep pyserial's defaults: the ESP32-S3's USB port can take a change in one
        of them alone as a reset.

        Args:
            port: Device path.

        Raises:
            BoardError: If the port cannot be opened.
        """
        self._name = port
        with _reporting(port):
            self._port = serial.Serial(
                port, BAUD, write_timeout=WRITE_TIMEOUT_S, exclusive=True
            )

    def write(self, data: bytes) -> None:
        """Send bytes.

        Args:
            data: What to send.

        Raises:
            BoardError: If the port fails.
        """
        with _reporting(self._name):
            self._port.write(data)

    def read_line(self, timeout_s: float) -> bytes:
        """Read one line.

        Args:
            timeout_s: Longest time to wait for the whole line.

        Returns:
            The line, without its newline.

        Raises:
            LinkTimeout: If no newline arrives in time.
            BoardError: If the port fails.
        """
        with _reporting(self._name):
            self._set_timeout(timeout_s)
            line = self._port.read_until(b"\n")
        if not line.endswith(b"\n"):
            raise LinkTimeout(f"no reply within {timeout_s:g} s")
        return line[:-1]

    def read_exact(self, count: int, timeout_s: float) -> bytes:
        """Read a fixed number of bytes.

        Args:
            count: Number of bytes.
            timeout_s: Longest time to wait for all of them.

        Returns:
            Exactly ``count`` bytes.

        Raises:
            LinkTimeout: If they do not all arrive in time.
            BoardError: If the port fails.
        """
        with _reporting(self._name):
            self._set_timeout(timeout_s)
            data = self._port.read(count)
        if len(data) < count:
            raise LinkTimeout(f"only {len(data)} of {count} bytes arrived in {timeout_s:g} s")
        return data

    def close(self) -> None:
        """Close the port."""
        self._port.close()

    def _set_timeout(self, timeout_s: float) -> None:
        if self._port.timeout != timeout_s:  # Setting it reconfigures the port, which is slow.
            self._port.timeout = timeout_s
