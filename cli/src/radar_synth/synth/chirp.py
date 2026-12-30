"""Plans chirps for the LMX2572's automatic ramp generator.

The chip adds a fixed increment to the N divider's fraction on every ramp clock. Everything here
is arithmetic: ``control`` sends the result. Section and table numbers are from SNAS740B.
"""

from dataclasses import dataclass

PFD_HZ = 100_000_000  # what the firmware sets up; ramps need 125 MHz or less (7.3.13)
MIN_OUTPUT_HZ, MAX_OUTPUT_HZ = 12_500_000, 6_400_000_000
MIN_VCO_HZ, MAX_VCO_HZ = 3_200_000_000, 6_400_000_000

MAX_VCO_BANDWIDTH_HZ = 10_000_000  # about this much needs no calibration break (7.3.13)
WIDE_VCO_BANDWIDTH_HZ = 200_000_000  # on request; tried on the board
# How far each band of the VCO may sweep before it recalibrates: about 1 V of tuning at its lowest
# gain (table 135), and at most the 50 MHz of table 139. The board reached 86 MHz from 5.79 GHz.
VCO_REACH_HZ = (
    (3_650_000_000, 30_000_000), (4_200_000_000, 35_000_000), (4_650_000_000, 45_000_000),
    (MAX_VCO_HZ, 50_000_000),
)
MIN_TIME_S = 100e-6  # measured: within about 20 kHz of the line 25 us after a jump back
MAX_STEPS = 0xFFFF
CYCLES_PER_STEP = 2  # RAMPx_DLY on: finer rates and longer sweeps than one step per cycle
STEP_S = CYCLES_PER_STEP / PFD_HZ
MAX_TIME_S = MAX_STEPS * STEP_S

RAMP_DEN = 1 << 24  # the denominator while ramping, whatever PLL_DEN says
PLL_DEN = (1 << 32) - 1  # what the datasheet asks for in PLL_DEN (7.3.13)
STEP_UNIT_HZ = PFD_HZ / RAMP_DEN
GUARD_HZ = 1_000_000  # how far outside the sweep the chip's own limits sit
NEVER = 2  # times the bandwidth: a threshold the sweep cannot reach, so it never recalibrates

R97_RAMP0_RESET = 1 << 15
R98_RAMP0_SLOW, R98_INC_SHIFT = 1 << 0, 2
R101_RAMP1_SLOW, R101_RAMP1_RESET, R101_THEN_RAMP1 = 1 << 6, 1 << 5, 1 << 4
# Automatic ramps, with ramp 1 leading to ramp 0. Each recalibration pauses the sweep for at least
# 313 x 2^4 reference cycles, or 50 us, as table 139 suggests.
R105_PAUSE_COUNT, R106_PAUSE_SCALE = 313 << 6, 4
R78_THRESHOLD_TOP = 1 << 11
RAMP_REGISTERS = (78, 79, 80, 98, 99, 100, 101)  # enough to describe a running chirp


@dataclass(frozen=True, slots=True)
class ChirpRequest:
    """What the user asks for."""

    freq_hz: int
    bandwidth_hz: int
    time_s: float  # one sweep, from one end to the other
    centred: bool = False  # freq_hz is the middle, not the start
    triangle: bool = False
    wide: bool = False  # allow sweeps so wide that they may have to recalibrate on the way

    @property
    def start_hz(self) -> int:
        """Where the sweep begins."""
        return self.freq_hz - self.bandwidth_hz // 2 if self.centred else self.freq_hz


@dataclass(frozen=True, slots=True)
class Chirp:
    """What the chip does."""

    start_hz: float
    stop_hz: float
    time_s: float
    triangle: bool
    recalibrate_hz: float | None = None  # the sweep pauses after every so many Hz

    @property
    def rate_hz_per_s(self) -> float:
        """How fast the frequency rises."""
        return (self.stop_hz - self.start_hz) / self.time_s


@dataclass(frozen=True, slots=True)
class ChirpPlan:
    """A chirp, and the register values that make it once the start frequency is locked."""

    chirp: Chirp
    start_hz: int
    registers: list[tuple[int, int]]


def _divider(freq_hz: float) -> int:
    divider = 1
    while freq_hz * divider < MIN_VCO_HZ:
        divider *= 2
    return divider


def _check(request: ChirpRequest) -> int:
    """Refuse what the chip cannot do, and return the channel divider."""
    start, stop = request.start_hz, request.start_hz + request.bandwidth_hz
    if start < MIN_OUTPUT_HZ or stop > MAX_OUTPUT_HZ:
        raise ValueError(f"the sweep would cover {start / 1e6:g} to {stop / 1e6:g} MHz, but the "
                         "synth covers 12.5 MHz to 6400 MHz")
    divider = _divider(start)
    if stop * divider > MAX_VCO_HZ:
        raise ValueError(f"the sweep may not cross {MAX_VCO_HZ / divider / 1e6:g} MHz, where the "
                         "synth changes its output divider")
    smooth, wide = MAX_VCO_BANDWIDTH_HZ / divider, WIDE_VCO_BANDWIDTH_HZ / divider
    if request.bandwidth_hz > wide:
        raise ValueError(f"the widest sweep at {start / 1e6:g} MHz is {wide / 1e6:g} MHz")
    if request.bandwidth_hz > smooth and not request.wide:
        raise ValueError(f"the widest sweep sure to be smooth at {start / 1e6:g} MHz is "
                         f"{smooth / 1e6:g} MHz; add --wide for up to {wide / 1e6:g} MHz")
    if not MIN_TIME_S <= request.time_s <= MAX_TIME_S:
        raise ValueError(
            f"one sweep would take {request.time_s * 1e6:g} us, but it must take "
            f"{MIN_TIME_S * 1e6:g} us to 1.31 ms: for this bandwidth, "
            f"{request.bandwidth_hz / MAX_TIME_S / 1e9:.3g} to "
            f"{request.bandwidth_hz / MIN_TIME_S / 1e9:.3g} MHz/ms")
    return divider


def _fit(request: ChirpRequest, divider: int) -> tuple[int, int]:
    """Choose a whole increment and step count, keeping the bandwidth and moving the time."""
    units = request.bandwidth_hz * divider / STEP_UNIT_HZ
    increment = round(units / (request.time_s / STEP_S))
    if increment and round(units / increment) > MAX_STEPS:
        increment += 1
    if not increment:
        slowest = STEP_UNIT_HZ / STEP_S / divider
        raise ValueError(f"the slowest rate here is {slowest / 1e9:.3g} MHz/ms")
    return increment, round(units / increment)


def _reach(start_vco_hz: float) -> int:
    return next(hz for top, hz in VCO_REACH_HZ if start_vco_hz <= top)


def _threshold(start_vco_hz: int, bandwidth_vco_hz: int) -> int:
    """How far the VCO may sweep before it recalibrates, in Hz."""
    reach = _reach(start_vco_hz)
    return NEVER * bandwidth_vco_hz if bandwidth_vco_hz <= reach else reach


def recalibration_hz(start_hz: float, bandwidth_hz: float) -> float | None:
    """How often a sweep planned here pauses.

    Args:
        start_hz: Where it starts, at the output.
        bandwidth_hz: How far it rises.

    Returns:
        How far it rises between pauses, or None if it does not pause.
    """
    divider = _divider(start_hz)
    reach = _reach(start_hz * divider) / divider
    return reach if bandwidth_hz > reach else None


def _split(value: int, first: int) -> list[tuple[int, int]]:
    """Spread a 33-bit value over three registers: bit 32, then the upper and lower halves."""
    return [(first, value >> 32), (first + 1, value >> 16 & 0xFFFF), (first + 2, value & 0xFFFF)]


def _units(vco_hz: int) -> int:
    return vco_hz * RAMP_DEN // PFD_HZ


def plan_chirp(request: ChirpRequest) -> ChirpPlan:
    """Work out the ramp registers.

    Args:
        request: What the user wants.

    Returns:
        The closest chirp the chip can make, and its registers.

    Raises:
        ValueError: If the chip cannot do it, saying which limit was broken.
    """
    divider = _check(request)
    increment, steps = _fit(request, divider)
    fraction_hz = request.start_hz * divider % PFD_HZ
    numerator = fraction_hz * PLL_DEN // PFD_HZ
    # The datasheet measures this limit from the start frequency, but on the board the chip also
    # counts the start's fraction of N. Without it, the chip stays at the start.
    highest = _units(fraction_hz + GUARD_HZ) + increment * steps
    down = (1 << 30) - increment  # 30-bit two's complement
    threshold = _threshold(request.start_hz * divider, request.bandwidth_hz * divider)
    follow = R101_THEN_RAMP1 if request.triangle else 0
    registers = [
        (38, PLL_DEN >> 16), (39, PLL_DEN & 0xFFFF),
        (42, numerator >> 16), (43, numerator & 0xFFFF),
        *_split(_units(threshold), 78)[1:],  # bit 32 is 0, as set_freq leaves it in R78
        *_split(highest, 81),
        *_split((1 << 33) - _units(GUARD_HZ), 84),
        (96, 0),
        (97, R97_RAMP0_RESET),
        (98, increment >> 16 << R98_INC_SHIFT | R98_RAMP0_SLOW), (99, increment & 0xFFFF),
        (100, steps),
        (101, R101_RAMP1_SLOW | R101_RAMP1_RESET * (not request.triangle) | follow),
        (102, down >> 16), (103, down & 0xFFFF), (104, steps),
        (105, R105_PAUSE_COUNT), (106, R106_PAUSE_SCALE),
    ]
    chirp = describe_chirp({78: 0} | dict(registers), request.start_hz, divider)
    return ChirpPlan(chirp, request.start_hz, registers)


def describe_chirp(registers: dict[int, int], start_hz: int, divider: int) -> Chirp:
    """Read a chirp back from its registers.

    Args:
        registers: Values of at least ``RAMP_REGISTERS``.
        start_hz: The frequency the N divider is set to, at the output.
        divider: The channel divider in use.

    Returns:
        The chirp.
    """
    increment = registers[98] >> R98_INC_SHIFT << 16 | registers[99]
    units = increment * registers[100]
    threshold = (bool(registers[78] & R78_THRESHOLD_TOP) << 32
                 | registers[79] << 16 | registers[80])
    return Chirp(start_hz, start_hz + units * STEP_UNIT_HZ / divider, registers[100] * STEP_S,
                 bool(registers[101] & R101_THEN_RAMP1),
                 threshold * STEP_UNIT_HZ / divider if threshold < units else None)
