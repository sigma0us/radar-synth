"""Cuts single sweeps of a chirp out of a capture, and measures them. No hardware access.

Nothing tells the receiver when a sweep starts, so the start is found in the signal. It is timed
from the turn or the jump back, not from the frequency, so that a reference error in the synth or
the receiver shows as a frequency error instead of moving the sweep in time.
"""

import math
from dataclasses import dataclass, replace

import numpy as np
from numpy.typing import NDArray

from radar_synth.radio.base import Capture
from radar_synth.synth.chirp import Chirp

type Floats = NDArray[np.float64]

PERIODS = 3.2  # capture this many: always two whole ones, and two starts to compare
MIN_PERIODS = 2.2
SPARE_PERIODS = 1.2  # to be sure of N whole sweeps, capture this many more
SMOOTHING_S = 0.2e-6  # while finding the sweep
MIN_SMOOTHING_SAMPLES = 3
MEASURE_FRACTION = 0.01  # of the sweep, over which the frequency error is averaged
SETTLED = (0.35, 0.97)  # part of each leg used to fit the line
JUMP_SEARCH = 0.15  # of a period, either side of the first estimate of the jump
JUMP_FRACTION = 0.1  # of the bandwidth below the line shows that the jump has begun
RATE_TOLERANCE = 0.1
MAX_BEND = 0.05  # of the bandwidth
MAX_PERIOD_ERROR = 0.01
STEADY_FRACTION = 0.02
SETTLED_FRACTION = 0.005  # of the bandwidth
SETTLED_NOISE_MULTIPLE = 5
TRACE_POINTS = 500
MAP_ROWS = 250
MIN_MAP_COLUMNS = 256
WINDOW_FACTOR = 1.5  # times the window that suits the rate; Hann's tapered ends count for less
MIN_LEVEL = 1e-12
MIN_CYCLES = 2
REPEAT_POINTS = 1000  # to a period, while looking for how often the signal repeats
REPEAT_PERIODS = 6.0  # the interval is found from at most this many
REPEAT_RANGE = (0.72, 1.39)  # of the expected period, so never both a period and its double
MAX_DIFFERENCE = 0.05  # of the bandwidth, between one repetition and the next
UNEVEN_DIFFERENCE = 0.012  # of the bandwidth; a pair of points further apart does not match
UNEVEN_NOISE_MULTIPLE = 5
UNEVEN_SPAN = 0.5  # of a period. A gap spoils every pair for up to a whole one.
UNEVEN_SHARE = 0.3  # of the pairs in any such span. The jump of a sawtooth accounts for far less.


class NoSweepError(ValueError):
    """The capture does not hold the sweep that was asked for."""


class SteadyError(NoSweepError):
    """The capture holds a steady tone."""


@dataclass(frozen=True, slots=True)
class Repetition:
    """How a signal repeats, whatever its shape."""

    period_s: float
    step_s: float  # how finely the period was resolved
    even: bool  # False if some repetitions are out of step, as when samples are missing


@dataclass(frozen=True, slots=True)
class Sweep:
    """One whole sweep in a capture: up, or up and down for a triangle."""

    cap: Capture
    chirp: Chirp  # what was asked for
    start_s: float  # into the capture
    period_s: float
    start_hz: float  # of the fitted line
    rate_hz_per_s: float

    @property
    def stop_hz(self) -> float:
        """Where the fitted line ends."""
        return self.start_hz + self.rate_hz_per_s * self.chirp.time_s

    @property
    def count(self) -> int:
        """How many whole sweeps follow, this one included."""
        length = len(self.cap.iq) / self.cap.rate
        return max(1, math.floor((length - self.start_s) / self.period_s))


@dataclass(frozen=True, slots=True)
class Measurement:
    """How well one sweep follows a straight line."""

    times_s: Floats
    averaged_s: float  # the time each point covers
    error_hz: Floats
    straightness_hz: float  # rms error once settled
    settling_s: float | None  # None for a triangle, which has no jump
    settled_within_hz: float
    dip_hz: float | None
    level_freqs_hz: Floats
    level_db: Floats
    level_dbfs: float


@dataclass(frozen=True, slots=True)
class TimeFrequency:
    """Level against frequency, across, and time into the sweep, down."""

    start_hz: float
    step_hz: float
    level_db: Floats


def period_s(chirp: Chirp) -> float:
    """Time from the start of one sweep to the start of the next."""
    return 2 * chirp.time_s if chirp.triangle else chirp.time_s


def periods_for(count: int) -> float:
    """How many periods to capture, to be sure of so many whole sweeps."""
    return max(PERIODS, count + SPARE_PERIODS)


def _bandwidth(chirp: Chirp) -> float:
    return chirp.stop_hz - chirp.start_hz


def _smooth[T: np.inexact](values: NDArray[T], count: int) -> NDArray[T]:
    weights = np.ones(count)
    if count % 2 == 0:  # An even number would be centred half a sample to one side.
        weights = np.concatenate([[0.5], np.ones(count - 1), [0.5]])
    return np.convolve(values, weights / count, "same").astype(values.dtype)


def _frequency(cap: Capture, count: int) -> Floats:
    """Frequency between each pair of samples, averaged over so many of them."""
    steps = cap.iq[1:] * np.conj(cap.iq[:-1])
    turns: Floats = np.angle(_smooth(steps, count)) / (2 * np.pi)
    return cap.freq_hz + turns * cap.rate


def _finding_samples(cap: Capture) -> int:
    return max(MIN_SMOOTHING_SAMPLES, round(SMOOTHING_S * cap.rate))


def _leg(chirp: Chirp, phase: Floats) -> Floats:
    """Time from the start frequency's end of the line, at a time into the period."""
    return chirp.time_s - np.abs(phase - chirp.time_s) if chirp.triangle else phase


def _settled(chirp: Chirp, phase: Floats) -> NDArray[np.bool_]:
    share = np.mod(phase, chirp.time_s) / chirp.time_s
    return (share > SETTLED[0]) & (share < SETTLED[1])


def _first_estimate(freq: Floats, times: Floats, chirp: Chirp) -> float:
    """Start time from the phase of the repetition, which no frequency error can shift."""
    period = period_s(chirp)
    whole = times < math.floor(times[-1] / period) * period
    centred = freq[whole] - freq[whole].mean()
    angle = float(np.angle(np.sum(centred * np.exp(-2j * np.pi * times[whole] / period))))
    # A sawtooth's fundamental is a quarter turn from its jump; a triangle's, half a turn.
    reference = math.pi if chirp.triangle else math.pi / 2
    return (reference - angle) / (2 * math.pi) * period


def _at_turn(freq: Floats, times: Floats, chirp: Chirp, start: float) -> float:
    """Move the start until the way up and the way down lie on the same line."""
    for _ in range(3):
        phase = np.mod(times - start, period_s(chirp))
        rest = freq - chirp.rate_hz_per_s * _leg(chirp, phase)
        used = _settled(chirp, phase)
        up = np.median(rest[used & (phase < chirp.time_s)])
        down = np.median(rest[used & (phase >= chirp.time_s)])
        start += float(down - up) / (2 * chirp.rate_hz_per_s)
    return start


def _at_jump(freq: Floats, times: Floats, chirp: Chirp, start: float) -> float:
    """Find where the frequency leaves the line to jump back."""
    period = chirp.time_s
    phase = np.mod(times - start, period)
    base = np.median((freq - chirp.rate_hz_per_s * phase)[_settled(chirp, phase)])
    margin = JUMP_SEARCH * period
    found = []
    first = math.ceil((times[0] + margin - start) / period)
    for cycle in range(first, math.floor((times[-1] - margin - start) / period) + 1):
        due = start + cycle * period
        near = np.abs(times - due) < margin
        line = base + chirp.rate_hz_per_s * (times[near] - due + period)
        below = freq[near] < line - JUMP_FRACTION * _bandwidth(chirp)
        if below.any():
            found.append(times[near][below.argmax()] - cycle * period)
    if not found:
        raise _not_found()
    return float(np.median(found))


def _not_found() -> NoSweepError:
    return NoSweepError(
        "No matching sweep found. Check that RF is on and that the chirp settings match the synth."
    )


def _measured_period(rest: Floats, cycles: Floats, chirp: Chirp, rate: float) -> float:
    """Period from how far each repetition falls from the common line."""
    numbers, counts = np.unique(cycles, return_counts=True)
    enough = numbers[counts > counts.max() / 2]  # leaves out those cut short by the capture
    if len(enough) < MIN_CYCLES:
        raise _not_found()
    middles = [float(np.median(rest[cycles == n])) for n in enough]
    drift = float(np.polyfit(enough, middles, 1)[0])
    return period_s(chirp) - drift / rate


def find(cap: Capture, chirp: Chirp) -> Sweep:
    """Find the first whole sweep in a capture, and how often it repeats.

    Args:
        cap: At least MIN_PERIODS repetitions of the chirp, without a gap.
        chirp: What the synth was told to do.

    Returns:
        The sweep, with a straight line fitted to its settled part.

    Raises:
        NoSweepError: If the capture does not hold that chirp.
    """
    # Over many sweeps, a small error in the expected time adds up. Learn it from the first few.
    few = math.ceil(PERIODS * period_s(chirp) * cap.rate)
    sweep = _find(replace(cap, iq=cap.iq[:few]), chirp)
    if len(cap.iq) <= few:
        return sweep
    time = sweep.period_s / (2 if chirp.triangle else 1)
    stop = chirp.start_hz + sweep.rate_hz_per_s * time
    learned = Chirp(chirp.start_hz, stop, time, chirp.triangle)
    return replace(_find(cap, learned), chirp=chirp)


def _find(cap: Capture, chirp: Chirp) -> Sweep:
    period = period_s(chirp)
    freq = _frequency(cap, _finding_samples(cap))
    times = (np.arange(len(freq)) + 0.5) / cap.rate
    if times[-1] < MIN_PERIODS * period:
        raise NoSweepError("The capture is too short to hold a whole sweep.")
    low, high = np.percentile(freq, [5, 95])
    if high - low < STEADY_FRACTION * _bandwidth(chirp):
        raise SteadyError("The signal is steady, not a chirp. Start one, or switch to CW.")
    refine = _at_turn if chirp.triangle else _at_jump
    start = refine(freq, times, chirp, _first_estimate(freq, times, chirp))
    phase = np.mod(times - start, period)
    used = _settled(chirp, phase)
    leg = _leg(chirp, phase)
    rate, base = np.polyfit(leg[used], freq[used], 1)
    if abs(rate / chirp.rate_hz_per_s - 1) > RATE_TOLERANCE:
        raise _not_found()
    rest = (freq - base - rate * leg)[used]
    if np.percentile(np.abs(rest), 95) > MAX_BEND * _bandwidth(chirp):
        raise _not_found()
    rising = phase[used] < chirp.time_s
    cycles = np.floor((times[used] - start) / period)
    measured = _measured_period(rest[rising], cycles[rising], chirp, float(rate))
    if abs(measured / period - 1) > MAX_PERIOD_ERROR:
        raise NoSweepError("The sweeps are unevenly spaced, so the receiver lost samples.")
    # The start and the line were fitted to every repetition at once, so they hold for the middle
    # one. Count back from there with the period just measured.
    start += float(cycles.mean()) * (period - measured)
    return Sweep(cap, chirp, start % measured, measured, float(base), float(rate))


def repetition(cap: Capture, chirp: Chirp) -> Repetition | None:
    """Find how often a signal repeats, by comparing it with itself a period later.

    Unlike ``find``, this needs neither the right shape nor every sample: a gap spoils only the
    pairs of points that lie either side of it.

    Args:
        cap: At least MIN_PERIODS repetitions.
        chirp: What the synth was told to do, which sets where to look.

    Returns:
        The repetition, or None if the signal does not repeat at anything like the right interval.
    """
    period = period_s(chirp)
    block = max(1, int(period * cap.rate / REPEAT_POINTS))
    freq = _frequency(cap, _finding_samples(cap))
    points = len(freq) // block
    freq = freq[: points * block].reshape(points, block).mean(axis=1)
    per_period = period * cap.rate / block
    few = freq[: int(REPEAT_PERIODS * per_period)]
    lags = range(math.ceil(REPEAT_RANGE[0] * per_period), int(REPEAT_RANGE[1] * per_period))
    typical = [float(np.median(np.abs(few[lag:] - few[:-lag]))) for lag in lags]
    best = int(np.argmin(typical))
    if typical[best] > MAX_DIFFERENCE * _bandwidth(chirp):
        return None
    differences = np.abs(freq[lags[best] :] - freq[: -lags[best]])
    limit = max(UNEVEN_DIFFERENCE * _bandwidth(chirp), UNEVEN_NOISE_MULTIPLE * typical[best])
    span = round(UNEVEN_SPAN * per_period)
    spoilt = np.convolve(differences > limit, np.ones(span) / span, "valid")
    return Repetition(
        lags[best] * block / cap.rate, block / cap.rate, float(spoilt.max()) < UNEVEN_SHARE)


def _average(sweep: Sweep, values: Floats, count: int) -> tuple[Floats, Floats]:
    """Line up so many sweeps and average them. Returns times into the sweep, and the values."""
    rate = sweep.cap.rate
    times = (np.arange(len(values)) + 0.5) / rate
    first = math.ceil(sweep.start_s * rate - 0.5)
    phase = times[first : first + round(sweep.period_s * rate)] - sweep.start_s
    phase = phase[phase < sweep.period_s]
    total = np.zeros(len(phase))
    for number in range(count):
        total += np.interp(sweep.start_s + number * sweep.period_s + phase, times, values)
    return phase, total / count


def measure(sweep: Sweep, count: int = 1, detail: int = 1) -> Measurement:
    """Compare a sweep, or the average of several, with the fitted line.

    Args:
        sweep: From ``find``.
        count: Sweeps to average, as far as the capture holds them. What repeats stays, and
            noise falls with the square root of the number.
        detail: How much finer than usual to resolve time. Finer is noisier.

    Returns:
        The frequency error and level along it. Each point is averaged over MEASURE_FRACTION of
        the sweep, or less for a finer detail, which leaves out faster noise.
    """
    cap, chirp = sweep.cap, sweep.chirp
    count = min(count, sweep.count)
    samples = max(1, round(MEASURE_FRACTION * chirp.time_s * cap.rate / detail))
    phase, freq = _average(sweep, _frequency(cap, samples), count)
    line = sweep.start_hz + sweep.rate_hz_per_s * _leg(chirp, phase)
    error = freq - line
    settled = _settled(chirp, phase)
    noise = float(np.std(error[settled]))
    within = max(SETTLED_FRACTION * _bandwidth(chirp), SETTLED_NOISE_MULTIPLE * noise)
    settling = dip = None
    if not chirp.triangle:
        before_end = phase < SETTLED[1] * chirp.time_s
        outside = phase[before_end & (np.abs(error) > within)]
        settling = float(outside[-1]) if len(outside) else 0.0
        found = _average(sweep, _frequency(cap, _finding_samples(cap)), count)[1]
        dip = max(0.0, sweep.start_hz - float(found.min()))
    power = _smooth(np.abs(cap.iq.astype(np.complex128)) ** 2, samples)[1:]
    level = 10 * np.log10(np.maximum(_average(sweep, power, count)[1], MIN_LEVEL))
    up = np.flatnonzero((phase > (settling or 0)) & (phase < chirp.time_s))
    up = up[:: max(1, len(up) // TRACE_POINTS)]
    every = max(1, len(phase) // TRACE_POINTS)
    return Measurement(
        times_s=phase[::every],
        averaged_s=samples / cap.rate,
        error_hz=error[::every],
        straightness_hz=noise,
        settling_s=settling,
        settled_within_hz=within,
        dip_hz=dip,
        level_freqs_hz=line[up],
        level_db=level[up],
        level_dbfs=float(np.median(level[settled])),
    )


def time_frequency(
    sweep: Sweep, span_hz: float, count: int = 1, detail: int = 1
) -> TimeFrequency:
    """Show how the frequency content changes during a sweep.

    Args:
        sweep: From ``find``.
        span_hz: Width to show, about the middle of the capture.
        count: Sweeps whose power to average, as far as the capture holds them.
        detail: How much finer than usual to resolve time. Finer blurs frequency.

    Returns:
        MAP_ROWS spectra, evenly spaced through the sweep. A steady tone reads its true level.
    """
    cap = sweep.cap
    # The window that suits a rate: long enough to resolve frequency, but not so long that the
    # sweep moves by more than that during it.
    usual = WINDOW_FACTOR * cap.rate / sweep.rate_hz_per_s**0.5
    size = max(MIN_SMOOTHING_SAMPLES, round(usual / detail))
    columns = max(size, MIN_MAP_COLUMNS * cap.rate / span_hz)
    points = 1 << math.ceil(math.log2(columns))
    window = np.hanning(size + 2)[1:-1]
    into = (np.arange(MAP_ROWS) + 0.5) / MAP_ROWS * sweep.period_s
    padded = np.pad(cap.iq, size)
    power = np.zeros((MAP_ROWS, points))
    count = min(count, sweep.count)
    for number in range(count):
        middles = sweep.start_s + number * sweep.period_s + into
        first = np.round(middles * cap.rate).astype(int)
        rows = padded[first[:, None] + size - size // 2 + np.arange(size)] * window
        power += np.abs(np.fft.fft(rows, points)) ** 2
    power = np.fft.fftshift(power, axes=1) / (count * window.sum() ** 2)
    freqs = (np.arange(points) - points // 2) * cap.rate / points
    shown = np.abs(freqs) <= span_hz / 2
    level = 10 * np.log10(np.maximum(power[:, shown], MIN_LEVEL))
    return TimeFrequency(cap.freq_hz + float(freqs[shown][0]), cap.rate / points, level)
