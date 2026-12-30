"""Client for esp-sdr, which turns an ESP32-S3 into a receiver.

Written from the project's docs/protocol.md and docs/rx-controls.md. The firmware is GPL-3.0
and none of its code is used here.
"""

import json
import random
import time
import zlib

import numpy as np
from numpy.typing import NDArray

from synthscope.radio import Capture, RadioError
from synthscope.serial_link import Link, LinkTimeout

PINNED_REVISION = "1e8715f04a7776cadf5767db8613c9cd23200b75"
FAMILY = "S3SDR"
RECEIVER = "esp32-s3"
CRYSTAL_HZ = 40e6

RATE_HZ = 16e6
RATE_CODE = 6
MAX_SAMPLES = 16_380
COMPONENT_BITS = 10
FULL_SCALE = 1 << (COMPONENT_BITS - 1)

REPLY_TIMEOUT_S = 2.0
TUNE_TIMEOUT_S = 5.0  # A new frequency also remeasures the receiver's DC offsets.
PAYLOAD_TIMEOUT_S = 5.0
SYNC_TIMEOUT_S = 5.0  # long enough for the board to restart, if opening the port resets it
SYNC_RETRY_S = 1.0
MAX_NONCE = 2**63


def payload_bytes(samples: int) -> int:
    """Length of a CAP20 payload.

    Args:
        samples: Number of complex samples.

    Returns:
        Bytes, rounded up.
    """
    return (samples * 2 * COMPONENT_BITS + 7) // 8


def decode_iq20(payload: bytes, samples: int) -> NDArray[np.complex64]:
    """Unpack a CAP20 payload and undo its negated Q.

    Args:
        payload: Packed 20-bit samples, least significant bit first: I, then minus Q.
        samples: Number of complex samples.

    Returns:
        Samples with a full scale of 1.0 in I and in Q.

    Raises:
        ValueError: If the payload is the wrong length.
    """
    if len(payload) != payload_bytes(samples):
        raise ValueError(f"{len(payload)} bytes cannot hold {samples} samples")
    count = 2 * samples * COMPONENT_BITS
    bits = np.unpackbits(np.frombuffer(payload, np.uint8), count=count, bitorder="little")
    weights = 1 << np.arange(COMPONENT_BITS)
    weights[-1] = -FULL_SCALE  # two's complement sign bit
    values = (bits.reshape(samples, 2, COMPONENT_BITS) @ weights) / FULL_SCALE
    return (values[:, 0] - 1j * values[:, 1]).astype(np.complex64)


class EspSdr:
    """One ESP32-S3 running esp-sdr. It sends a command only after reading the last reply."""

    def __init__(self, link: Link) -> None:
        """Use an open link. Call ``connect`` first.

        Args:
            link: The serial connection.
        """
        self._link = link
        self._mhz = 0
        self._gain = 0

    def connect(self) -> str:
        """Confirm that the device is an ESP32-S3 with the pinned esp-sdr.

        Returns:
            The firmware's Git revision.

        Raises:
            RadioError: If it is anything else.
        """
        try:
            self.resync()
            info = self._ask("INFO")
        except LinkTimeout as exc:
            raise RadioError("the device does not answer as esp-sdr; is it flashed?") from exc
        if info.split()[:1] != [FAMILY]:
            raise RadioError(
                f"expected {FAMILY} but the device answered {info!r}; it may be another board, "
                "or still be running MicroPython"
            )
        revision = self._revision()
        if revision != PINNED_REVISION:
            raise RadioError(
                f"esp-sdr is revision {revision}, but only {PINNED_REVISION} is supported"
            )
        return revision

    def resync(self) -> None:
        """Discard everything up to the device's answer to a fresh number.

        Raises:
            RadioError: If the device does not answer.
        """
        deadline = time.monotonic() + SYNC_TIMEOUT_S
        while True:
            request = f"SYNC {random.randrange(MAX_NONCE)}".encode()
            # The leading newline ends any half-sent command.
            self._link.write(b"\n" + request + b"\n")
            try:
                self._skip_past(request, deadline)
                return
            except LinkTimeout:
                if time.monotonic() > deadline:
                    raise

    def set_pin(self, pin: int, level: int) -> None:
        """Drive a GPIO.

        Args:
            pin: ESP32-S3 GPIO number.
            level: 0 or 1.

        Raises:
            RadioError: If the device refuses.
        """
        self._expect(f"GPIO {pin} {level}", f"OK GPIO {pin} {level}")

    def pin_states(self) -> dict[int, str]:
        """Report how every available GPIO is set.

        Returns:
            "0", "1" or "Z" (not driven) by GPIO number. These are settings, not measured levels.

        Raises:
            RadioError: If the reply is malformed.
        """
        reply = self._ask("GPIO?")
        name, *entries = reply.split()
        try:
            pairs = [entry.split(":") for entry in entries]
            states = {int(pin): state for pin, state in pairs}
        except ValueError as exc:
            raise RadioError(f"malformed reply to GPIO?: {reply!r}") from exc
        if name != "GPIO":
            raise RadioError(f"malformed reply to GPIO?: {reply!r}")
        return states

    def tune(self, mhz: int) -> None:
        """Set the receive frequency.

        Args:
            mhz: Frequency in whole MHz.

        Raises:
            RadioError: If the device refuses.
        """
        self._expect(f"FREQ {mhz}", "OK", TUNE_TIMEOUT_S)
        self._mhz = mhz

    def gain_range(self) -> tuple[int, int]:
        """Ask for the manual gain limits.

        Returns:
            Lowest and highest index. An index is a table entry, not dB.

        Raises:
            RadioError: If the reply is malformed.
        """
        reply = self._ask("LIMITS?")
        try:
            lowest, highest, _step = json.loads(reply.removeprefix("LIMITS "))["gain"]
            return int(lowest), int(highest)
        except (ValueError, KeyError, TypeError) as exc:
            raise RadioError(f"malformed reply to LIMITS?: {reply!r}") from exc

    def set_gain(self, index: int) -> None:
        """Fix the gain, turning off automatic gain control.

        Args:
            index: Gain table entry.

        Raises:
            RadioError: If the device refuses.
        """
        self._expect(f"GAIN MANUAL {index}", "OK")
        self._gain = index

    def capture(self) -> Capture:
        """Record one burst of the greatest length, about 1 ms.

        Returns:
            The samples. ``gain_db`` holds the gain index.

        Raises:
            RadioError: If the burst is refused, short or damaged.
        """
        reply = self._ask(f"CAP20 {MAX_SAMPLES} {RATE_CODE}")
        name, *fields = reply.split()
        try:
            samples, crc = int(fields[0]), int(fields[1], 16)
        except (ValueError, IndexError) as exc:
            raise RadioError(f"malformed DATA header: {reply!r}") from exc
        if name != "DATA" or samples != MAX_SAMPLES:
            raise RadioError(f"malformed DATA header: {reply!r}")
        payload = self._link.read_exact(payload_bytes(samples), PAYLOAD_TIMEOUT_S)
        if zlib.crc32(payload) != crc:
            raise RadioError("the capture was damaged in transfer (CRC mismatch)")
        return Capture(
            decode_iq20(payload, samples),
            RATE_HZ,
            freq_hz=self._mhz * 1e6,
            lo_offset_hz=0.0,
            gain_db=self._gain,
            receiver=RECEIVER,
            clock_hz=CRYSTAL_HZ,
        )

    def release(self) -> None:
        """Let another program use the receiver.

        Raises:
            RadioError: If the device refuses.
        """
        self._expect("RELEASE", "OK")

    def _skip_past(self, answer: bytes, deadline: float) -> None:
        # The answer may directly follow the rest of an interrupted binary transfer.
        while not self._link.read_line(SYNC_RETRY_S).rstrip(b"\r").endswith(answer):
            if time.monotonic() > deadline:
                raise LinkTimeout("the device did not answer SYNC")

    def _revision(self) -> str:
        reply = self._ask("VERSION?")
        try:
            return str(json.loads(reply.removeprefix("VERSION "))["revision"])
        except (ValueError, KeyError, TypeError) as exc:
            raise RadioError(f"malformed reply to VERSION?: {reply!r}") from exc

    def _ask(self, command: str, timeout_s: float = REPLY_TIMEOUT_S) -> str:
        self._link.write(command.encode() + b"\n")
        reply = self._link.read_line(timeout_s).decode("ascii", "replace").strip()
        if reply.startswith("ERR"):
            raise RadioError(f"the device refused {command!r}: {reply}")
        return reply

    def _expect(self, command: str, wanted: str, timeout_s: float = REPLY_TIMEOUT_S) -> None:
        reply = self._ask(command, timeout_s)
        if reply != wanted:
            raise RadioError(f"expected {wanted!r} after {command!r}, got {reply!r}")
