"""Runs code on a MicroPython board that is waiting at its prompt, without restarting it."""

import time
from types import TracebackType
from typing import Protocol, Self

from synthscope.radio import RadioError
from synthscope.serial_link import LinkTimeout

INTERRUPT, RAW_MODE, NORMAL_MODE, END = b"\x03", b"\x01", b"\x02", b"\x04"
RAW_PROMPT = b"raw REPL; CTRL-B to exit\r\n>"
ACCEPTED = b"OK"
PROMPT_TIMEOUT_S = 2.0
RUN_TIMEOUT_S = 5.0
# The board's USB input buffer is small and has no flow control.
CHUNK_BYTES = 128
CHUNK_PAUSE_S = 0.01


class Port(Protocol):
    """The part of a serial link that this needs."""

    def write(self, data: bytes) -> None:
        """Send bytes."""
        ...

    def read_exact(self, count: int, timeout_s: float) -> bytes:
        """Read a fixed number of bytes."""
        ...

    def close(self) -> None:
        """Close the port."""
        ...


class MicroPython:
    """A board's raw REPL, for use in a ``with`` block.

    Everything the board's own program defined stays available. Ctrl-D outside raw mode would
    restart the board, so it is never sent there.
    """

    def __init__(self, port: Port) -> None:
        """Take over a port. It is closed when the ``with`` block ends.

        Args:
            port: The board's open serial port.
        """
        self._port = port

    def __enter__(self) -> Self:
        """Enter raw mode.

        Raises:
            RadioError: If the board does not answer as MicroPython does.
        """
        try:
            self._port.write(b"\r" + INTERRUPT + RAW_MODE)
            self._read_until(RAW_PROMPT, PROMPT_TIMEOUT_S)
        except LinkTimeout as exc:
            self._port.close()
            raise RadioError("the board did not give a MicroPython prompt") from exc
        except BaseException:
            self._port.close()
            raise
        return self

    def __exit__(
        self,
        _kind: type[BaseException] | None,
        _error: BaseException | None,
        _trace: TracebackType | None,
    ) -> None:
        """Return the board to its normal prompt and close the port."""
        try:
            self._port.write(b"\r" + NORMAL_MODE)
        finally:
            self._port.close()

    def run(self, code: str) -> str:
        """Run code to completion.

        Args:
            code: MicroPython source.

        Returns:
            What it printed.

        Raises:
            RadioError: If the code raised an error or the board stopped answering.
        """
        data = code.encode()
        for start in range(0, len(data), CHUNK_BYTES):
            self._port.write(data[start : start + CHUNK_BYTES])
            time.sleep(CHUNK_PAUSE_S)
        self._port.write(END)
        if self._port.read_exact(len(ACCEPTED), PROMPT_TIMEOUT_S) != ACCEPTED:
            raise RadioError("the board did not accept the command")
        printed = self._read_until(END, RUN_TIMEOUT_S)
        error = self._read_until(END, RUN_TIMEOUT_S).strip()
        self._read_until(b">", PROMPT_TIMEOUT_S)
        if error:
            raise RadioError(f"the board reported {error.splitlines()[-1]}")
        return printed

    def _read_until(self, mark: bytes, timeout_s: float) -> str:
        """Read past ``mark`` and return the text before it."""
        deadline = time.monotonic() + timeout_s
        received = bytearray()
        while not received.endswith(mark):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise LinkTimeout(f"no complete reply within {timeout_s:g} s")
            received += self._port.read_exact(1, remaining)
        return received[: -len(mark)].decode(errors="replace")
