"""USRP B200 through UHD."""

import time

import numpy as np
from numpy.typing import NDArray

from radar_synth.radio.base import (
    B200,
    CAPTURE_ATTEMPTS,
    SETTLE_S,
    Capture,
    RadioError,
    ReceiverSpec,
    check_burst,
    check_tunable,
)

MASTER_CLOCK_HZ = 40e6
MAX_BANDWIDTH_HZ = 56e6
LO_OFFSET_HZ = 6e6


def lo_offset_for(spec: ReceiverSpec, freq: float, rate: float) -> float:
    """LO offset that puts the receiver's LO leakage and DC spike outside the capture."""
    check_tunable(spec, freq, rate)
    return -LO_OFFSET_HZ if freq > 3e9 else LO_OFFSET_HZ


def _describe(sensor) -> str:
    return f"{sensor.value} {sensor.unit}".strip()


class B200Receiver:
    spec = B200

    def __init__(self, reference: str = "internal", serial: str | None = None):
        try:
            import uhd
        except ImportError as exc:
            raise RadioError("UHD is not installed; run this through pixi") from exc
        self._uhd = uhd
        args = f"type=b200,master_clock_rate={MASTER_CLOCK_HZ:.0f}"
        if serial:
            args += f",serial={serial}"
        try:
            self._usrp = uhd.usrp.MultiUSRP(args)
        except RuntimeError as exc:
            raise RadioError(f"cannot open the B200: {exc}") from exc
        self._usrp.set_clock_source(reference)
        if reference != "internal":
            self._wait(lambda: self._usrp.get_mboard_sensor("ref_locked", 0), "10 MHz reference")
        self._usrp.set_rx_antenna("RX2", 0)
        self._usrp.set_rx_agc(False, 0)
        self._stream = None

    def _wait(self, sensor, what: str) -> None:
        deadline = time.monotonic() + 2
        while not sensor().to_bool():
            if time.monotonic() > deadline:
                raise RadioError(f"B200 did not lock to its {what}")
            time.sleep(0.01)

    def info(self) -> dict[str, str]:
        usrp = self._usrp
        details = dict(usrp.get_usrp_rx_info(0))
        for name in usrp.get_mboard_sensor_names(0):
            details[f"sensor {name}"] = _describe(usrp.get_mboard_sensor(name, 0))
        for name in usrp.get_rx_sensor_names(0):
            details[f"sensor {name}"] = _describe(usrp.get_rx_sensor(name, 0))
        return details

    def capture(
        self, freq: float, rate: float, seconds: float, gain: float, lo_shift: float = 0
    ) -> Capture:
        lo_offset = lo_offset_for(self.spec, freq, rate) + lo_shift
        usrp, uhd = self._usrp, self._uhd
        if usrp.get_rx_rate(0) != rate or self._stream is None:
            self._stream = None
            usrp.set_rx_rate(rate, 0)
            args = uhd.usrp.StreamArgs("fc32", "sc16")
            args.channels = [0]
            self._stream = usrp.get_rx_stream(args)
        usrp.set_rx_bandwidth(min(rate + 2 * abs(lo_offset), MAX_BANDWIDTH_HZ), 0)
        usrp.set_rx_gain(gain, 0)
        usrp.set_rx_freq(uhd.types.TuneRequest(freq, lo_offset), 0)
        self._wait(lambda: usrp.get_rx_sensor("lo_locked", 0), "receive LO")
        time.sleep(SETTLE_S)
        actual_rate = usrp.get_rx_rate(0)
        for attempt in range(1, CAPTURE_ATTEMPTS + 1):
            try:
                iq = self._receive(int(round(seconds * actual_rate)))
                break
            except RadioError:
                if attempt == CAPTURE_ATTEMPTS:
                    raise
        return Capture(iq, actual_rate, usrp.get_rx_freq(0), lo_offset, usrp.get_rx_gain(0), "b200",
                       clock_hz=MASTER_CLOCK_HZ)

    def burst(self, freq: float, rate: float, seconds: float, gain: float) -> Capture:
        """Record at least this long without a gap. USB limits this radio's rate either way."""
        check_burst(self.spec, freq, rate)
        return self.capture(freq, rate, seconds, gain)

    def _receive(self, count: int) -> NDArray[np.complex64]:
        """Receive exactly count samples. Any gap is an error: it would look like a phase step."""
        types, stream = self._uhd.types, self._stream
        out = np.empty(count, np.complex64)
        chunk = np.empty((1, stream.get_max_num_samps()), np.complex64)
        metadata = types.RXMetadata()
        command = types.StreamCMD(types.StreamMode.num_done)
        command.num_samps = count
        command.stream_now = True
        stream.issue_stream_cmd(command)
        received = 0
        while received < count:
            n = stream.recv(chunk, metadata, 1.0)
            if metadata.error_code != types.RXMetadataErrorCode.none:
                error = metadata.strerror()
                self._drain(chunk)
                raise RadioError(f"capture interrupted: {error}")
            n = min(n, count - received)
            out[received : received + n] = chunk[0, :n]
            received += n
        return out

    def _drain(self, chunk: NDArray) -> None:
        types = self._uhd.types
        self._stream.issue_stream_cmd(types.StreamCMD(types.StreamMode.stop_cont))
        metadata = types.RXMetadata()
        while self._stream.recv(chunk, metadata, 0.1):
            pass
