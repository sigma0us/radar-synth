# Two tests: `synth selftest` and `measure chirp`

Status: approved on 2026-12-31. Both commands passed on a working board the same day;
see "Results on the board". Section and table numbers refer to
the LMX2572 datasheet, SNAS740B.

## What and why

Improvements to the chirps cannot be proved yet: `measure` judges only steady tones, and the Chirp
page shows readings without a verdict. A board that does not lock also gives no hint of the cause.

- `synth selftest` checks the board over USB alone, with RF off, and suggests where a fault lies.
- `measure chirp` gives the chirp that is already running a pass or fail, with the radio.

No new waveforms, no firmware change, and no change to what the Chirp page shows.

## `synth selftest`

    radar-synth synth selftest
    radar-synth synth selftest --json

    PASS  registers         118 of 118 read back as written
    PASS  reference         the Si570 answers
    PASS  lock range        locked at 65 of 65 points, 3.2 to 6.4 GHz
    PASS  lock time         slowest 13 ms, at 5203 MHz
    PASS  VCO calibration   used all 6 cores, none at the end of its range
    PASS  loss of lock      reported when the reference was switched off
    Not tested: output power, frequency accuracy, output dividers, ramps, SYNC. These need a radio.
    PASS: back at 5800.000000 MHz, output A on

(The numbers are examples.)

### Checks

| Check | Passes when | Otherwise |
|---|---|---|
| registers | R1-R106 and R114-R125 read back what the driver last wrote | fail: SPI wiring, CE or supply |
| reference | the Si570 answers at 0x55 on I2C | fail if nothing locks: the reference or its supply; not tried if it locks, or if J3 is in use |
| lock range | every point locks | fail, listing the points |
| lock time | the slowest is within 30 ms | marginal up to 100 ms, the driver's own limit |
| VCO calibration | R110-R112 follow the frequency, and no band is 0 or 183, the ends of its range | see below |
| loss of lock | lock detect goes low with the reference off, and returns with it | fail: lock detect cannot be trusted |

- **Points:** 65, about 50 MHz apart from 3.2 to 6.4 GHz, mostly off multiples of 100 MHz so that the
  fractional divider is used. Lower outputs come from the same VCO range through a divider outside the
  loop, so locking there would prove nothing more.
- **Lock is judged twice** at each point, from the lock-detect pin and from the tuning voltage (R110).
  They must agree.
- **A missing clock is named.** With no lock anywhere and R110-R112 the same at every point, calibration
  is not running. If the registers and the Si570 are fine, the command says: "The 100 MHz clock is
  probably not reaching the LMX2572. Check TP1 and both sides of C16." This is how the first board behaves.
  With the external reference selected, it points to J3 instead.
- A band at the end of its range is marginal, not a failure.
- **A board without an Si570 is not failed for it.** The board design now has a Crystek CCHD-575, which has
  no I2C or enable pin. If no Si570 answers but the PLL locks somewhere, some reference is running, so the
  reference and loss-of-lock checks are not tried and the result is inconclusive at best. The cost is that
  an Si570 that runs but does not answer is no longer a failure.

### Safety

1. Refuse if a chirp is running ("run `synth freq` first") or the synthesizer has no power.
2. Switch both outputs off, then **read R44 back from the chip**. If it does not show both off, stop.
3. Run the checks in short scripts of at most 10 points, each well inside the 5 s limit for a reply.
4. Return to the earlier frequency. Restore the outputs that were on, only once both the lock
   pin and the tuning voltage show lock: the pin alone may be stuck.

If the computer, cable or a script fails during the checks, RF stays off. If it fails while the outputs
are being switched, at the start or the end, the message says that RF may be on. The command never calls the firmware's
`rf_on()`, because that always turns output A on.

At the end J4 transmits again if it did before, so whatever is connected must still be safe for that.

Exit codes are those of `measure`: 0 pass, 1 fail, 2 could not run, 3 marginal.

## `measure chirp`

    radar-synth synth chirp 5.8G --bandwidth 10M --time 1ms --center
    radar-synth measure chirp --atten 40
    radar-synth measure chirp --atten 40 --plot chirp.png --json

It asks the board over USB what it is sweeping, so nothing is typed twice. It changes nothing on the
board. It refuses if no chirp is running, output A is off, or the live view has the radio.

`--average` (default 64) sets how many sweeps to average, as far as the radio's memory holds them.
`--sim locked` judges a built-in 10 MHz, 1 ms example without hardware.

### Checks

| Check | Pass | Fail | Basis |
|---|---|---|---|
| level | below -3 dBFS | never: a clipped capture is inconclusive, and nothing else is judged | as `measure check` |
| start | within the reference limits, 86.5 ppm for the Pluto | beyond | as `measure check` |
| sweep time | within the reference limits plus 100 ns | 10 times that | the board was within 10 ns |
| rate | within 0.5% | over 2% | the board was within 0.1% |
| straightness | at most 0.1% of the bandwidth, rms | over 0.5% | the board: 0.04% at 1 MHz, 0.004% at 10 MHz |
| settling, after a jump or a turn | within 30 us | over 50 us | the board took 15 to 25 us |

Between pass and fail is marginal. Dip below the start and level across the sweep are printed but not
judged: a dip is normal, and the level includes the receiver's own response.

**What this catches.** The line is fitted to the settled 35 to 97% of a sweep, so straightness reads
less than the true bend: 0.11% for a 1% bend in a sawtooth, and 0.26% in a triangle. In simulation, with
1 and 10 MHz sweeps of 100 us and 1.29 ms, every bend of 0.5% or more was still marginal or a fail on
straightness, rate or settling, and so was a short repeating glitch of 1%. A separate check of the
largest error was tried and changed no verdict there, so it is left out. A fault in the first 35% of a
sweep, where no line is fitted, shows as slow settling, in triangles too. The last 3% is not judged.

**A weak signal is not blamed on the synth.** If the gain was set by hand, the peak is below -20 dBFS and
something looks wrong, the result is inconclusive. With automatic gain it stands.

**A wrong sweep time is not blamed on the radio.** A sweep more than 1% too long and a capture with
samples missing are rejected alike today. The command captures up to three times. If none fits, it
compares the signal with itself one sweep later, which shows how often it really repeats even when
samples are missing. If the captures agree on a wrong time, the synth is at fault: fail. If the time is
right but the sweeps are unevenly spaced, samples were probably lost: could not run. A capture that does
fit is compared in the same way before it is judged, because a short gap can pass for a wrong rate.

A steady tone, or no matching sweep, is a fail with the reason.

### Wide sweeps

Sweeps above about 10 MHz are joined from several captures, which do not measure straightness, settling or
start. The command judges level, reach, rate and, if there are no pauses, sweep time. A failure there is a
fail. Otherwise the result is inconclusive (exit code 3), as `measure analyze` does when it cannot check
everything. Good sawtooths of 650 MHz/ms or more were sometimes lost while joining them in simulation, so
above 500 MHz/ms a sweep that is not found is inconclusive too. Lost samples are not recognized here.

## Approaches

**`synth selftest`**

1. **Short scripts sent over USB (recommended).** This is how `synth freq` and `synth chirp` work already.
   No reflashing.
2. A self-test in the firmware. It could run without a computer, but both boards would need reflashing
   and every new check would too.

**`measure chirp`**

1. **Judge the chirp the board reports (recommended).** It cannot be compared with the wrong settings.
2. Type the chirp's settings again. Useful if the board is on another computer, but easy to get wrong. It
   can be added later.
3. Start a chirp, measure it and stop. One command, but it changes the output and repeats every option of
   `synth chirp`.

## How it is built

- `synth/selftest.py` (new): the points, the board scripts, and the verdicts as plain functions.
- `synth/control.py`: outputs off with confirmation, and restoring an earlier state.
- `analysis/chirp_capture.py` (new): rate, length and gain for a chirp, moved out of `view/chirps.py` so
  that the page and the command share them.
- `analysis/chirp_check.py` (new): the limits and verdicts. `analysis/sweeps.py` gains the
  comparison that shows how often a signal repeats.
- `commands/synth.py`, `commands/measure.py`: the two commands. `analysis/plot.py`: the chirp plot.
- `synth/sim.py`: calibration status, and a reference that can be off, for `--sim`. The faults go in the
  tests' own simulated board, `tests/fake_board.py`, which runs the real firmware.
- `docs/using-radar-synth.md` and `cli/README.md`: how to use both, and what they cannot show.

## Checks

Tests first, without hardware:

- Self-test: a good board; a stuck register; no Si570; no clock; one frequency that will not lock; lock
  detect stuck high; a script that fails half-way. In every case RF is off during the test, and comes
  back only if it was on and the PLL locks.
- Chirp: good sweeps of 1, 5 and 10 MHz in 100 us and 1.29 ms, both shapes; then bends, wrong rate, wrong
  time, slow settling, steady tone, no signal, lost samples and a wide sweep. Each fault must fail its check.
- The Chirp page's readings are unchanged.

Then on the board, **asking first**:

1. `selftest` on the working board, with the radio watching 5.8 GHz to confirm that RF really is off.
2. `selftest` on the first board, which should name the missing clock.
3. `measure chirp` on 1 and 10 MHz sweeps, both shapes, compared with the Chirp page.

## Results on the board

2026-12-31, one working board, with J4 through 40 dB to a Pluto.

`synth selftest` passed in 6 s and returned to 5200 MHz with output A on:

- 118 of 118 registers read back, R114-R125 included.
- Locked at 65 of 65 points, in 10 to 14 ms; the slowest was at 6101 MHz.
- Used all 6 VCO cores, with bands from 42 to 180.
- Lock detect dropped when the reference stopped, which the datasheet does not promise.

`measure chirp` passed on five sweeps centred on 5.8 GHz. A sixth, 30 MHz wide, was inconclusive with
nothing wrong found, the best it can get:

| Sweep | Start | Sweep time | Rate | Straightness | Settling | Averaged |
|---|---|---|---|---|---|---|
| 1 MHz sawtooth, 1118 us | +15.2 kHz | -3 ns | +0.01% | 0.014% | 16 us | 64 |
| 10 MHz sawtooth, 987 us | +18.7 kHz | -2 ns | +0.00% | 0.002% | 15 us | 25 |
| 10 MHz sawtooth, 100 us | +55.5 kHz | +0 ns | +0.01% | 0.005% | 14 us | 64 |
| 1 MHz triangle, 1118 us each way | +14.9 kHz | -6 ns | +0.01% | 0.009% | 0 us | 57 |
| 10 MHz triangle, 987 us each way | +14.7 kHz | -5 ns | +0.00% | 0.002% | 0 us | 12 |
| 30 MHz sawtooth, 997 us | - | -3 ns | +0.00% | - | - | 25 |
| Limit | 86.5 ppm, 501 kHz | 109 to 293 ns | 0.5% | 0.1% | 30 us | |

The limits were left as they are. What else the sweeps showed:

- The start of a sawtooth reads about 15 kHz high plus 0.4 us of sweep. Triangles, which are timed from
  their turns, show only the 15 kHz. So the rest is probably how the jump back is timed, not a frequency
  error. It is at most 40 kHz, or 7 ppm, at the fastest rate that one capture can hold.
- 0 us of settling means that a triangle's turns stayed within 0.5% of the bandwidth. Each point is
  averaged over 1% of the sweep, which could hide a shorter error.
- The level rises by about 2.3 dB across 10 MHz. In the 30 MHz sweep that repeats in every capture, so it
  is the receiver's. It is taken out only when at least three whole captures are joined.

Still to do, asking first: confirm with the radio that RF is off during the self-test; run it on the
board with the missing clock, and on one with the Crystek reference; measure sweeps wide enough to pause for recalibration; and compare the
readings with the Chirp page.

## Left out

Chirp idle time, bursts, triggers, longer or smoother sweeps, output B, `measure sweep` and `measure all`.
Averaging hides a fault that happens in only one sweep; finding those is left for later.
