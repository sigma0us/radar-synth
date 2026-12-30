"""ADALM-PLUTO through libiio.

The Pluto has no digital downconverter, so it would put its own LO leakage on top of a signal
at the tuned frequency. Instead the LO goes to one side, more bandwidth is captured, and the
wanted part is shifted and filtered here.
"""

import time
from dataclasses import dataclass, replace
from typing import Protocol

import numpy as np
from numpy.typing import NDArray
from scipy import signal

from radar_synth.analysis.dsp import peak_dbfs
from radar_synth.radio.base import (
    CAPTURE_ATTEMPTS,
    PLUTO,
    SETTLE_S,
    Capture,
    RadioError,
    ReceiverSpec,
    TuneError,
    check_burst,
    check_tunable,
)

FULL_SCALE = 2048  # 12-bit samples
FILTER_TAPS_PER_DECIMATION = 48
BLOCK_SAMPLES = 1 << 18
BLOCKS = 8
# Short captures use one block held in the Pluto's memory, so USB speed does not limit them.
BURST_RAW_RATE_HZ = 16e6
BURST_SAMPLES = 1 << 20
BURST_BLOCKS = 2
MIN_BURST_SAMPLES = 1 << 14
WIDE_DECIMATION = 2  # leaves room to keep DC and the image out of the band
TIMEOUT_MS = 5000
ADC_STATUS_REGISTER = 0x80000088
ADC_OVERFLOW = 0x4
ADC_STATUS_CLEAR = 0x6
TX_MIN_GAIN_DB = -89.75
# Self-test only. Below the receiver's damage limit even through a direct cable.
TX_TEST_GAIN_DB = -10
TX_TONE_OFFSET_HZ = 1.2e6  # keeps the transmitter's LO leakage out of a 2 MS/s capture
TX_TONE_SCALE = 0.5


@dataclass(frozen=True)
class Plan:
    lo_hz: float
    raw_rate: float
    decimation: int


class Device(Protocol):
    rf_range: tuple[float, float]
    clock_hz: float
    max_bandwidth_hz: float

    def configure(self, lo_hz: float, raw_rate: float, gain_db: float) -> tuple:
        """Apply settings and return the LO, rate and gain actually in use."""
        ...

    def read(self, count: int) -> tuple[NDArray[np.int16], bool]:
        """Return count (I, Q) rows and whether any samples were lost."""
        ...


def plan_capture(spec: ReceiverSpec, freq: float, rate: float, lo_shift: float) -> Plan:
    """Put the wanted band in one half of the raw band, clear of DC and of its image."""
    check_tunable(spec, freq, rate)
    sustained = rate <= spec.max_raw_rate_hz / 2
    decimation = int((spec.max_raw_rate_hz if sustained else BURST_RAW_RATE_HZ) // rate)
    raw_rate = rate * decimation
    offset = raw_rate / 4
    if freq + offset + abs(lo_shift) > spec.rf_max_hz:
        return Plan(freq - offset + abs(lo_shift), raw_rate, decimation)
    return Plan(freq + offset - abs(lo_shift), raw_rate, decimation)


def downconvert(
    raw: NDArray[np.complex64], raw_rate: float, offset: float, decimation: int
) -> NDArray[np.complex64]:
    """Shift offset to zero, low-pass and decimate, dropping the filter's run-in and run-out."""
    taps = signal.firwin(
        FILTER_TAPS_PER_DECIMATION * decimation + 1, 1 / decimation, window=("kaiser", 9)
    ).astype(np.float32)
    mixed = raw * np.exp(-2j * np.pi * offset / raw_rate * np.arange(len(raw)))
    filtered = signal.upfirdn(taps, mixed, down=decimation)
    run_in = FILTER_TAPS_PER_DECIMATION
    return filtered[run_in : (len(raw) - 1) // decimation + 1].astype(np.complex64)


class PlutoReceiver:
    def __init__(self, device: Device):
        self._device = device
        low, high = device.rf_range
        widest = min(PLUTO.max_burst_rate_hz, device.max_bandwidth_hz / WIDE_DECIMATION)
        self.spec = replace(PLUTO, rf_min_hz=low, rf_max_hz=high, max_burst_rate_hz=widest)
        self._configured: tuple | None = None  # the last request and what it gave

    def info(self) -> dict[str, str]:
        return self._device.info()

    def _configure(self, *request: float) -> tuple:
        """Leave the radio alone when nothing changed, since it takes time to settle."""
        if self._configured is None or self._configured[0] != request:
            self._configured = None  # A failure part-way leaves the settings unknown.
            self._configured = request, self._device.configure(*request)
        return self._configured[1]

    def capture(
        self, freq: float, rate: float, seconds: float, gain: float, lo_shift: float = 0
    ) -> Capture:
        plan = plan_capture(self.spec, freq, rate, lo_shift)
        wanted = int(round(seconds * rate))
        count = (wanted + FILTER_TAPS_PER_DECIMATION) * plan.decimation
        if plan.raw_rate > self.spec.max_raw_rate_hz and count > BURST_SAMPLES:
            raise TuneError(
                f"above {self.spec.max_raw_rate_hz / 2e6:g} MS/s the Pluto can capture at most "
                f"{1e3 * BURST_SAMPLES / plan.raw_rate:.0f} ms"
            )
        lo, raw_rate, actual_gain = self._configure(plan.lo_hz, plan.raw_rate, gain)
        for _ in range(CAPTURE_ATTEMPTS):
            counts, lost = self._device.read(count)
            if not lost:
                break
        else:
            raise RadioError("the Pluto lost samples; try another USB port or close other programs")
        cap = self._finish(counts, Plan(lo, raw_rate, plan.decimation), freq, actual_gain)
        return replace(cap, iq=cap.iq[:wanted])

    def burst(self, freq: float, rate: float, seconds: float, gain: float) -> Capture:
        """Record at least this long in one block, held in the Pluto's own memory.

        The lost-samples flag is ignored: at these rates it is raised by gaps between blocks,
        and samples within a block are always continuous.
        """
        check_burst(self.spec, freq, rate)
        raw_rate = rate * WIDE_DECIMATION
        count = (round(seconds * rate) + FILTER_TAPS_PER_DECIMATION) * WIDE_DECIMATION
        if count > BURST_SAMPLES:
            raise TuneError(
                f"at {rate / 1e6:g} MS/s the Pluto can capture at most "
                f"{1e3 * BURST_SAMPLES / raw_rate:.0f} ms"
            )
        offset = raw_rate / 4 if freq + raw_rate / 4 <= self.spec.rf_max_hz else -raw_rate / 4
        lo, _, actual_gain = self._configure(freq + offset, raw_rate, gain)
        counts, _ = self._device.read(max(count, MIN_BURST_SAMPLES))
        return self._finish(counts, Plan(lo, raw_rate, WIDE_DECIMATION), freq, actual_gain)

    def _finish(
        self, counts: NDArray[np.int16], actual: Plan, freq: float, gain: float
    ) -> Capture:
        """Turn raw samples into a capture of the wanted band."""
        raw = counts.astype(np.float32).view(np.complex64)[:, 0] / FULL_SCALE
        iq = downconvert(raw, actual.raw_rate, freq - actual.lo_hz, actual.decimation)
        component_peak = np.abs(counts.astype(np.int32)).max() / FULL_SCALE
        return Capture(
            iq,
            actual.raw_rate / actual.decimation,
            freq,
            actual.lo_hz - freq,
            gain,
            "pluto",
            peak_dbfs(np.array([component_peak])),
            self._device.clock_hz,
            actual.raw_rate,
        )


def silence_transmitter(phy) -> None:
    """Until the Pluto is power-cycled or another program turns it back on."""
    phy.find_channel("voltage0", True).attrs["hardwaregain"].value = str(TX_MIN_GAIN_DB)
    phy.find_channel("altvoltage1", True).attrs["powerdown"].value = "1"


class PlutoTransmitter:
    """Low-power test tones. Use as a context manager, which always turns the output off.

    The tone generator follows the sample rate, so set that before calling tone().
    """

    # In-phase and quadrature generators for the main tone, then for the one beside it.
    MAIN = ("altvoltage0", "altvoltage2")
    SIDE = ("altvoltage1", "altvoltage3")

    def __init__(self, phy, dds):
        self._phy, self._dds = phy, dds
        self._lo = phy.find_channel("altvoltage1", True)

    def __enter__(self) -> "PlutoTransmitter":
        return self

    def __exit__(self, *_exc) -> None:
        silence_transmitter(self._phy)
        for name in self.MAIN + self.SIDE:
            self._dds.find_channel(name, True).attrs["scale"].value = "0"

    def tune(self, freq: float) -> None:
        self._lo.attrs["frequency"].value = str(round(freq - TX_TONE_OFFSET_HZ))

    def tone(self, side_offset_hz: float = 0, side_ratio: float = 0) -> None:
        self._generate(self.MAIN, TX_TONE_OFFSET_HZ, TX_TONE_SCALE)
        self._generate(self.SIDE, TX_TONE_OFFSET_HZ + side_offset_hz, TX_TONE_SCALE * side_ratio)
        self._phy.find_channel("voltage0", True).attrs["hardwaregain"].value = str(TX_TEST_GAIN_DB)
        self._lo.attrs["powerdown"].value = "0"

    def _generate(self, pair: tuple[str, str], freq: float, scale: float) -> None:
        for name, phase in zip(pair, ("90000", "0"), strict=True):
            attrs = self._dds.find_channel(name, True).attrs
            attrs["frequency"].value = str(round(freq))
            attrs["phase"].value = phase
            attrs["scale"].value = f"{scale:.6f}"
            attrs["raw"].value = "1"


class LibiioDevice:
    def __init__(self, uri: str = "usb:"):
        try:
            import iio
        except ImportError as exc:
            raise RadioError("libiio is not installed; run this through pixi") from exc
        self._iio = iio
        try:
            self._context = iio.Context(uri)
        except OSError as exc:
            raise RadioError(f"cannot open a Pluto at {uri}: {exc}") from exc
        self._context.set_timeout(TIMEOUT_MS)
        phy = self._phy = self._context.find_device("ad9361-phy")
        self._adc = self._context.find_device("cf-ad9361-lpc")
        if phy is None or self._adc is None:
            raise RadioError(f"the device at {uri} is not a Pluto")
        self._rx = phy.find_channel("voltage0", False)
        self._lo = phy.find_channel("altvoltage0", True)
        silence_transmitter(phy)
        self._rx.attrs["gain_control_mode"].value = "manual"
        # It can suppress a real tone, and the image it corrects is filtered out anyway.
        self._rx.attrs["quadrature_tracking_en"].value = "0"
        low, _, high = self._lo.attrs["frequency_available"].value.strip("[]").split()
        self.rf_range = float(low), float(high)
        # The crystal frequency the Pluto was calibrated to, not the nominal 40 MHz.
        self.clock_hz = float(phy.attrs["xo_correction"].value)
        # An unmodified Pluto passes 20 MHz.
        self.max_bandwidth_hz = float(
            self._rx.attrs["rf_bandwidth_available"].value.strip("[]").split()[-1]
        )
        self._mask = iio.ChannelsMask(self._adc)
        self._mask.channels = [
            self._adc.find_channel(name, False) for name in ("voltage0", "voltage1")
        ]

    def transmitter(self) -> PlutoTransmitter:
        return PlutoTransmitter(self._phy, self._context.find_device("cf-ad9361-dds-core-lpc"))

    def info(self) -> dict[str, str]:
        details = {
            name: str(self._context.attrs[name])
            for name in ("hw_model", "hw_serial", "fw_version")
        }
        low, high = self.rf_range
        details["receive range"] = f"{low / 1e6:g} to {high / 1e6:g} MHz"
        temperature = self._phy.find_channel("temp0", False).attrs["input"].value
        details["temperature"] = f"{float(temperature) / 1000:.1f} C"
        details["transmit LO"] = (
            "off"
            if self._phy.find_channel("altvoltage1", True).attrs["powerdown"].value == "1"
            else "ON"
        )
        return details

    def configure(self, lo_hz: float, raw_rate: float, gain_db: float) -> tuple:
        rx = self._rx.attrs
        if abs(float(rx["sampling_frequency"].value) - raw_rate) > 1:
            rx["sampling_frequency"].value = str(round(raw_rate))
            actual = float(rx["sampling_frequency"].value)
            if abs(actual - raw_rate) > 1:
                raise RadioError(f"the Pluto chose {actual:g} S/s instead of {raw_rate:g}")
        rx["rf_bandwidth"].value = str(round(raw_rate))
        self._lo.attrs["frequency"].value = str(round(lo_hz))
        rx["hardwaregain"].value = str(gain_db)
        time.sleep(SETTLE_S)
        gain = float(rx["hardwaregain"].value.split()[0])
        return float(self._lo.attrs["frequency"].value), raw_rate, gain

    def read(self, count: int) -> tuple[NDArray[np.int16], bool]:
        out = np.empty((count, 2), np.int16)
        size, blocks = (count, BURST_BLOCKS) if count <= BURST_SAMPLES else (BLOCK_SAMPLES, BLOCKS)
        stream = self._iio.Stream(self._adc.get_buffer(0), self._mask, size, blocks)
        next(stream)  # The first block spans the start of the stream.
        self._adc.reg_write(ADC_STATUS_REGISTER, ADC_STATUS_CLEAR)
        filled = 0
        while filled < count:
            block = np.frombuffer(next(stream).read(), np.int16).reshape(-1, 2)
            part = block[: count - filled]
            out[filled : filled + len(part)] = part
            filled += len(part)
        lost = bool(self._adc.reg_read(ADC_STATUS_REGISTER) & ADC_OVERFLOW)
        return out, lost
