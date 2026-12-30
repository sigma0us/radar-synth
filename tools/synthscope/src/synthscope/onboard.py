"""Check output A with nothing but the board: its ESP32-S3 listens for RF that leaks across.

This module only takes the readings. ``onboard_verdict`` decides what they mean.
"""

from dataclasses import dataclass

import numpy as np

from synthscope import dsp
from synthscope.espsdr import CRYSTAL_HZ, EspSdr
from synthscope.measure import CLIP_DBFS, MIN_SNR_DB, Check, Verdict, peak_dbfs, worst
from synthscope.onboard_synth import REFERENCE_HZ, OnboardSynth
from synthscope.onboard_verdict import MIN_CHANGE_DB, Evidence, Reading, judge, ppm_error
from synthscope.radio import Capture

HZ_PER_MHZ = 1_000_000
STEP_HZ = 100 * HZ_PER_MHZ
# Where esp-sdr's authors measured reception on an ESP32-S3.
RECEIVE_MIN_HZ, RECEIVE_MAX_HZ = 2300 * HZ_PER_MHZ, 2650 * HZ_PER_MHZ
# Harmonics of the board's own clocks could pass for a signal.
CLOCKS_HZ = (int(CRYSTAL_HZ), REFERENCE_HZ)
CLOCK_GUARD_HZ = 5 * HZ_PER_MHZ
MIN_ROUNDS = 5
DEFAULT_FREQ_HZ = 2453 * HZ_PER_MHZ

RECEIVER_OFFSET_HZ = 3 * HZ_PER_MHZ  # keeps the signal clear of the receiver's DC offset
RECEIVER_MOVE_HZ = 1 * HZ_PER_MHZ
SEARCH_HZ = 500e3  # either side; wider than the frequency limit, so an error can be seen
TRACK_BLOCK_S = 0.001  # one burst holds one block

BURSTS = 9  # A median of these ignores Wi-Fi and Bluetooth packets in up to four.
GAIN_STEP = 6
POWER_CODES = (10, 25, 50)
# Extra on/off difference wanted at set-up. In simulation the noise level varies by up to
# about 1.5 dB between states; the rest allows for leakage that changes with frequency and
# during the run.
SETUP_MARGIN_DB = 6.0

MEANINGS = {
    Verdict.PASS: "the PLL runs at the commanded frequency and output A switches on and off",
    Verdict.INCONCLUSIVE: "not enough evidence either way",
    Verdict.FAIL: "a line from the synthesizer does not behave as commanded",
}
LIMITS = (
    "This does not show output power, the J4 connector path, lock-detect status or "
    "5.8 GHz operation."
)


@dataclass(frozen=True, slots=True)
class OnboardResult:
    """One run: what was heard, how, and what it means."""

    evidence: Evidence
    checks: list[Check]
    verdict: Verdict
    gain_index: int
    power_code: int
    revision: str
    ppm: float | None  # common frequency error, if a line was found


def step_frequencies(freq_hz: int) -> tuple[int, int, int]:
    """List the synthesizer frequencies a run uses.

    Args:
        freq_hz: Main frequency in Hz.

    Returns:
        The main frequency, then one below and one above it.
    """
    return freq_hz, freq_hz - STEP_HZ, freq_hz + STEP_HZ


def check_request(freq_hz: float, rounds: int) -> int:
    """Check the settings of a run before any hardware is used.

    Args:
        freq_hz: Main frequency in Hz.
        rounds: Number of times to switch output A on and off.

    Returns:
        The frequency as an integer.

    Raises:
        ValueError: If either cannot give a sound result.
    """
    if rounds < MIN_ROUNDS:
        raise ValueError(f"at least {MIN_ROUNDS} rounds are needed")
    if freq_hz % HZ_PER_MHZ:
        raise ValueError("the frequency must be a whole number of MHz")
    for step in step_frequencies(int(freq_hz)):
        if not RECEIVE_MIN_HZ <= step <= RECEIVE_MAX_HZ:
            raise ValueError(
                f"the test also uses {STEP_HZ / 1e6:g} MHz either side, and {step / 1e6:g} MHz is "
                f"outside {RECEIVE_MIN_HZ / 1e6:g} to {RECEIVE_MAX_HZ / 1e6:g} MHz"
            )
        for clock in CLOCKS_HZ:
            if abs(step - round(step / clock) * clock) < CLOCK_GUARD_HZ:
                raise ValueError(
                    f"{step / 1e6:g} MHz is within {CLOCK_GUARD_HZ / 1e6:g} MHz of a harmonic of "
                    f"the board's {clock / 1e6:g} MHz clock; try {DEFAULT_FREQ_HZ / 1e6:g} MHz"
                )
    return int(freq_hz)


class _Listener:
    """Takes readings with the ESP32-S3, and confirms after each that it has not restarted."""

    def __init__(self, radio: EspSdr, synth: OnboardSynth) -> None:
        self._radio, self._synth = radio, synth

    def choose_gain(self, freq_hz: int) -> tuple[int, bool]:
        """Set the highest gain that clips at none of the steps. Ends at the main frequency.

        Returns the gain, and whether it is free of clipping. The lowest gain may not be.
        """
        lowest, index = self._limits(freq_hz)
        clear = True
        for step in reversed(step_frequencies(freq_hz)):
            self._synth.set_freq(step)
            self._tune(step - RECEIVER_OFFSET_HZ)
            index, step_clear = self._lower_until_clear(index, lowest)
            clear = clear and step_clear
        return index, clear

    def _lower_until_clear(self, index: int, lowest: int) -> tuple[int, bool]:
        while True:
            self._radio.set_gain(index)
            clear = not _mostly_clipped([self._radio.capture() for _ in range(BURSTS)])
            if clear or index == lowest:
                return index, clear
            index = max(index - GAIN_STEP, lowest)

    def read(self, expected_hz: int, receiver_shift_hz: int = 0) -> Reading:
        """Listen near one frequency, with the receiver tuned below it."""
        self._tune(expected_hz - RECEIVER_OFFSET_HZ + receiver_shift_hz)
        reading = summarize([self._radio.capture() for _ in range(BURSTS)], expected_hz)
        self._synth.check_pins()
        return reading

    def _limits(self, freq_hz: int) -> tuple[int, int]:
        """Find the gain range common to all steps. The device lowers a gain that is too high."""
        ranges = []
        for step in step_frequencies(freq_hz):
            self._tune(step - RECEIVER_OFFSET_HZ)
            ranges.append(self._radio.gain_range())
        return max(low for low, _ in ranges), min(high for _, high in ranges)

    def _tune(self, hz: int) -> None:
        self._radio.tune(hz // HZ_PER_MHZ)


def _mostly_clipped(bursts: list[Capture]) -> bool:
    """Whether so many bursts clip that their median cannot be trusted."""
    return 2 * sum(peak_dbfs(cap) > CLIP_DBFS for cap in bursts) > len(bursts)


def summarize(bursts: list[Capture], expected_hz: float) -> Reading:
    """Combine bursts taken in one state.

    Args:
        bursts: The captures, all at one receiver frequency.
        expected_hz: Where the synthesizer was told to be.

    Returns:
        Median level and frequency of the strongest line near ``expected_hz``.
    """
    offset = expected_hz - bursts[0].freq_hz
    band = (offset - SEARCH_HZ, offset + SEARCH_HZ)
    carriers = [dsp.find_carrier(cap.iq, cap.rate, band) for cap in bursts]
    snr = float(np.median([c.snr_db for c in carriers]))
    freq = None
    if snr >= MIN_SNR_DB:
        freq = float(
            np.median(
                [
                    cap.freq_hz + dsp.frequency_track(cap.iq, cap.rate, TRACK_BLOCK_S, band)[1][0]
                    for cap, carrier in zip(bursts, carriers, strict=True)
                    if carrier.snr_db >= MIN_SNR_DB
                ]
            )
        )
    return Reading(
        level_dbfs=float(np.median([c.level_dbfs for c in carriers])),
        snr_db=snr,
        freq_hz=freq,
        clipped=_mostly_clipped(bursts),
    )


def _stands_out(on: Reading, off: Reading) -> bool:
    """Whether a set-up pair leaves room for the on/off limit in every later round."""
    change = on.level_dbfs - off.level_dbfs
    return on.freq_hz is not None and change >= MIN_CHANGE_DB + SETUP_MARGIN_DB


def _choose_settings(
    radio: EspSdr, listener: _Listener, synth: OnboardSynth, freq_hz: int
) -> tuple[int, int]:
    """Set the lowest output power at which the line clearly follows output A.

    If none does, use the highest that does not clip at the lowest gain. The readings taken
    here only choose the settings; they are not evidence. Returns the power code and gain index.
    """
    chosen = None
    for power in POWER_CODES:
        synth.set_power(power)
        synth.set_output(True)
        gain, clear = listener.choose_gain(freq_hz)
        if clear or chosen is None:
            chosen = power, gain
        if not clear:
            break  # More power would only clip more.
        on = listener.read(freq_hz)
        synth.set_output(False)
        if _stands_out(on, listener.read(freq_hz)):
            break
    assert chosen is not None
    synth.set_power(chosen[0])
    radio.set_gain(chosen[1])
    return chosen


def _collect(listener: _Listener, synth: OnboardSynth, freq_hz: int, rounds: int) -> Evidence:
    """Take every reading, starting with output A on and ending with the chip disabled."""
    switched = []
    for _ in range(rounds):
        synth.set_output(True)
        on = listener.read(freq_hz)
        synth.set_output(False)
        switched.append((on, listener.read(freq_hz)))
    synth.set_output(True)
    main, below, above = step_frequencies(freq_hz)
    steps = [(main, listener.read(main))]
    moved = listener.read(main, receiver_shift_hz=-RECEIVER_MOVE_HZ)
    synth.set_freq(below)
    steps.append((below, listener.read(below)))
    left_behind = listener.read(main)
    synth.set_freq(above)
    steps.append((above, listener.read(above)))
    synth.set_freq(main)
    before_chip_off = listener.read(main)
    synth.chip_off()
    chip_off = [listener.read(step) for step in step_frequencies(freq_hz)]
    return Evidence(switched, steps, left_behind, moved, before_chip_off, chip_off)


def run(radio: EspSdr, freq_hz: int, rounds: int) -> OnboardResult:
    """Run the whole check, and switch the synthesizer off afterwards.

    Args:
        radio: The board's ESP32-S3.
        freq_hz: Main frequency in Hz, from ``check_request``.
        rounds: Number of times to switch output A on and off.

    Returns:
        The readings and what they mean.

    Raises:
        RadioError: If the device is wrong, fails or restarts.
    """
    revision = radio.connect()
    with OnboardSynth(radio) as synth:
        listener = _Listener(radio, synth)
        synth.start(freq_hz, POWER_CODES[0])
        power, gain = _choose_settings(radio, listener, synth, freq_hz)
        evidence = _collect(listener, synth, freq_hz, rounds)
    checks = judge(evidence)
    return OnboardResult(
        evidence=evidence,
        checks=checks,
        verdict=worst(check.verdict for check in checks),
        gain_index=gain,
        power_code=power,
        revision=revision,
        ppm=ppm_error(evidence),
    )


def _describe(name: str, reading: Reading, commanded_hz: int) -> str:
    if reading.freq_hz is None:
        found = "no line"
    else:
        found = f"line {(reading.freq_hz - commanded_hz) / 1e3:+.2f} kHz from commanded"
    clipped = ", clipping" if reading.clipped else ""
    return (
        f"  {name:<28}{reading.level_dbfs:7.1f} dBFS  {reading.snr_db:5.1f} dB over noise  "
        f"{found}{clipped}"
    )


def format_result(result: OnboardResult) -> list[str]:
    """Describe a run for a person.

    Args:
        result: The run.

    Returns:
        Lines of text.
    """
    evidence = result.evidence
    main = evidence.steps[0][0]
    lines = [
        f"esp-sdr {result.revision}",
        f"Receiver gain index {result.gain_index}, synthesizer power code {result.power_code}",
        "Strongest line or noise near the commanded frequency:",
    ]
    for number, (on, off) in enumerate(evidence.rounds, start=1):
        lines.append(_describe(f"round {number}, output A on", on, main))
        lines.append(_describe(f"round {number}, output A off", off, main))
    lines.extend(_describe(f"tuned to {hz / 1e6:g} MHz", r, hz) for hz, r in evidence.steps)
    others = {
        f"{main / 1e6:g} MHz after moving away": evidence.left_behind,
        "receiver moved 1 MHz": evidence.moved,
        "before CE low": evidence.before_chip_off,
    }
    lines.extend(_describe(name, reading, main) for name, reading in others.items())
    lines.extend(
        _describe(f"CE low, at {hz / 1e6:g} MHz", off, hz)
        for (hz, _), off in zip(evidence.steps, evidence.chip_off, strict=True)
    )
    if result.ppm is not None:
        lines.append(f"Common frequency error {result.ppm:+.2f} ppm")
    lines.extend(f"  {c.verdict:<14}{c.name:<16}{c.detail}" for c in result.checks)
    lines.append(f"{result.verdict}: {MEANINGS[result.verdict]}")
    lines.append(LIMITS)
    return lines
