"""Captures a repeating chirp: chooses the sample rate, the length and the gain.

A sweep too wide for one capture is taken a slice at a time, for ``stitch`` to join.
"""

from collections.abc import Callable
from dataclasses import dataclass

from radar_synth.analysis import dsp, measure, stitch, sweeps
from radar_synth.radio.base import SYNTH_REFERENCE_PPM, Capture, Receiver, ReceiverSpec
from radar_synth.synth.chirp import Chirp

RATES_HZ = (2e6, 4e6, 8e6, 20e6)
SPAN_FACTOR = 1.5  # shows the dip after a sawtooth's jump, about a quarter of the bandwidth
GAIN_STEP_DB = 10
# With slices, take another step unless that would come near clipping. The Pluto is quieter for it.
GAIN_ENOUGH_DBFS = measure.CLIP_DBFS - GAIN_STEP_DB - 2

type Progress = Callable[[int, int], None]  # slices captured, and slices in all


def _bandwidth(chirp: Chirp) -> float:
    return chirp.stop_hz - chirp.start_hz


def middle_hz(chirp: Chirp) -> float:
    """Halfway up the sweep, to the nearest kHz."""
    return round(chirp.start_hz + _bandwidth(chirp) / 2, -3)


def span_hz(chirp: Chirp) -> float:
    """The width to capture: the sweep, and what lies beside it."""
    return SPAN_FACTOR * _bandwidth(chirp)


def rate_for(spec: ReceiverSpec, chirp: Chirp) -> float:
    """Lowest sample rate that covers a sweep and the space shown beside it.

    Args:
        spec: The receiver.
        chirp: The sweep to capture.

    Returns:
        The rate for ``Receiver.burst``.

    Raises:
        ValueError: If the sweep is too wide for the receiver, or out of its range.
    """
    middle = middle_hz(chirp)
    if not spec.rf_min_hz <= middle <= spec.rf_max_hz:
        raise ValueError(f"The chirp is outside this {spec.title}'s range.")
    # Both references may be off. Allow for the synth's; the span has room for the receiver's.
    slack = 2 * middle * SYNTH_REFERENCE_PPM / 1e6
    offered = [rate for rate in RATES_HZ if rate <= spec.max_burst_rate_hz]
    for rate in offered:
        if rate * dsp.USABLE_FRACTION >= span_hz(chirp) + slack:
            return rate
    widest = (offered[-1] * dsp.USABLE_FRACTION - slack) / SPAN_FACTOR
    raise ValueError(f"The {spec.title} can show sweeps up to {widest / 1e6:.1f} MHz wide.")


def needs_slices(spec: ReceiverSpec, chirp: Chirp) -> bool:
    """Whether a sweep is too wide for one capture, but can be joined from several."""
    if spec.max_burst_rate_hz < stitch.RATE_HZ or _bandwidth(chirp) <= stitch.MAX_STEP_HZ:
        return False
    try:
        rate_for(spec, chirp)
    except ValueError:
        return True
    return False


def check(spec: ReceiverSpec, chirp: Chirp) -> None:
    """Refuse a sweep that this receiver cannot capture, at once or in slices.

    Args:
        spec: The receiver.
        chirp: The sweep to capture.

    Raises:
        ValueError: If the sweep is too wide for the receiver, or out of its range.
    """
    if not needs_slices(spec, chirp):
        rate_for(spec, chirp)


def seconds_for(chirp: Chirp, count: int) -> float:
    """How long to capture, to be sure of so many whole sweeps."""
    return sweeps.periods_for(count) * sweeps.period_s(chirp)


def sweeps_that_fit(spec: ReceiverSpec, chirp: Chirp, wanted: int) -> int:
    """How many sweeps to average, when the receiver's memory may not hold all that are wanted."""
    longest = spec.max_burst_samples / rate_for(spec, chirp)
    fit = int(longest / sweeps.period_s(chirp) - sweeps.SPARE_PERIODS)
    return max(1, min(wanted, fit))


def _burst(receiver: Receiver, chirp: Chirp, gain: float, wanted: int = 1) -> Capture:
    spec = receiver.spec
    seconds = seconds_for(chirp, sweeps_that_fit(spec, chirp, wanted))
    return receiver.burst(middle_hz(chirp), rate_for(spec, chirp), seconds, gain)


def capture(receiver: Receiver, chirp: Chirp, count: int, gain: float | None) -> Capture:
    """Capture a sweep that fits in one capture.

    Args:
        receiver: The radio.
        chirp: The sweep to capture.
        count: Whole sweeps to hold, as far as the receiver's memory allows.
        gain: Receive gain in dB, or None to choose it.

    Returns:
        The capture.
    """
    if gain is not None:
        return _burst(receiver, chirp, min(gain, receiver.spec.max_gain_db), count)
    for step in range(0, measure.AUTO_GAIN_MAX_DB + 1, GAIN_STEP_DB):
        cap = _burst(receiver, chirp, step)
        if measure.peak_dbfs(cap) >= measure.AUTO_GAIN_TARGET_DBFS:
            break
    if count > 1:  # The gain was chosen on short captures, which are quicker.
        return _burst(receiver, chirp, cap.gain_db, count)
    return cap


@dataclass(frozen=True, slots=True)
class Slices:
    """Captures that together cover a wide sweep."""

    captures: list[Capture]
    gain: float  # asked for, and the same for all

    @property
    def peak_dbfs(self) -> float:
        """The strongest peak in any of them."""
        return max(measure.peak_dbfs(cap) for cap in self.captures)


def _choose_slice_gain(receiver: Receiver, freq_hz: float, seconds: float) -> float:
    gain = 0.0
    for step in range(0, measure.AUTO_GAIN_MAX_DB + 1, GAIN_STEP_DB):
        cap = receiver.burst(freq_hz, stitch.RATE_HZ, seconds, step)
        gain = cap.gain_db
        if measure.peak_dbfs(cap) >= GAIN_ENOUGH_DBFS:
            break
    return gain


def capture_slices(
    receiver: Receiver,
    chirp: Chirp,
    layout: stitch.Layout,
    count: int,
    gain: float | None,
    progress: Progress = lambda _done, _count: None,
) -> Slices:
    """Capture every slice of a wide sweep at one gain, so that their levels compare.

    Args:
        receiver: The radio.
        chirp: The sweep to capture.
        layout: From ``stitch.plan``.
        count: Whole sweeps for each capture to hold, as far as the memory allows.
        gain: Receive gain in dB, or None to choose it on the first slice.
        progress: Told after every slice. May raise to give up.

    Returns:
        One capture for each slice.
    """
    spec, slices = receiver.spec, len(layout.centres_hz)
    seconds = min(stitch.seconds_for(chirp, count), spec.max_burst_samples / stitch.RATE_HZ)
    progress(0, slices)
    if gain is None:
        gain = _choose_slice_gain(receiver, layout.centres_hz[0], seconds)
    gain = min(gain, spec.max_gain_db)
    captures = []
    for done, centre in enumerate(layout.centres_hz, 1):
        captures.append(receiver.burst(centre, stitch.RATE_HZ, seconds, gain))
        progress(done, slices)
    return Slices(captures, gain)
