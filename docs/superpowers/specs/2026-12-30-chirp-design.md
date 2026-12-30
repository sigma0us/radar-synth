# Frequency chirps from the LMX2572's ramp generator

Status: approved and built. Section and table numbers refer to the datasheet, SNAS740B.

## What and why

The radar needs a repeating linear frequency sweep. The user sets the frequency (as the start or
the centre), the bandwidth and the sweep rate. The tool refuses anything the chip cannot do.
A smooth sweep of up to 10 MHz is enough.

## Command

    radar-synth synth chirp 5.8G --bandwidth 10M --rate 10M/ms            # starts at 5.8 GHz
    radar-synth synth chirp 5.8G --bandwidth 10M --time 1ms --center      # 5.795 to 5.805 GHz
    radar-synth synth chirp 5.8G --bandwidth 10M --time 1ms --triangle    # up, then down

- Give exactly one of `--rate` (per s, ms or us) and `--time` (one sweep, start to end).
- The default is a rising sawtooth that repeats until stopped. It runs without the computer.
- `synth freq` returns to a steady tone. `synth off` turns RF off, and `synth on` turns it back on.
- `--json`, `--board`, `--sim` and `--no-view` work as they do for `synth freq`.
- The command prints what the chip will really do, for example:
  `Chirp 5800.000000 to 5810.000050 MHz, sawtooth, 986.90 us, 10.133 MHz/ms, RF on`

## Limits, checked before anything is sent

| Limit | Value | Source |
|---|---|---|
| Whole sweep | 12.5 MHz to 6.4 GHz, on one channel divider setting | sections 7.3.5, 7.3.6 |
| Bandwidth | 10 MHz at the VCO | about 10 MHz needs no calibration break, section 7.3.13 |
| Longest sweep | 1.31 ms (65,535 steps of two 10 ns cycles) | table 139 |
| Shortest sweep | 100 us | measured: settled within 25 us of the jump back |
| Phase detector | 125 MHz or less; ours is 100 MHz | section 7.3.13 |

Below 3.2 GHz the output is divided down from the VCO, and so is the bandwidth: 5 MHz between
1.6 and 3.2 GHz, 2.5 MHz between 800 MHz and 1.6 GHz, and so on. The error says which limit was
broken and the nearest value that fits.

The chip steps by a whole number of 5.96 Hz units, so rates come in steps of about 0.3 MHz/ms at
the VCO. The tool keeps the bandwidth right and lets the time move: 10 MHz in 1 ms becomes
986.90 us. The error grows for slow sweeps: 1 MHz in 1 ms becomes 1118 us.

## Approaches

1. **The chip's automatic ramp, planned on the computer (recommended).** The CLI works out the
   registers and writes them through the driver already on the board. No reflashing.
2. The same ramp, planned in the firmware driver. Useful once the board makes chirps by itself,
   but it needs the board reflashed, which has not been approved.
3. Manual ramp mode, stepped by the ESP32 on RampClk. Limited to 250 kHz, so 10 MHz in 1 ms would
   be at most 250 coarse steps.

## How it works

- `synth/chirp.py` (new): turns a request into a plan holding the registers and the true
  bandwidth, time and rate. Pure arithmetic, no input or output.
- `synth/control.py`: starts and stops a chirp, and reports it in `State`.
- `commands/synth.py`: the `chirp` command.

Starting: outputs off, tune to the start frequency, wait for lock, write the ramp registers, start
the ramp, then restore the outputs. Without lock, RF stays off. The ramp limits in the chip are set
just outside the sweep as a second guard, and the calibration threshold is set above the bandwidth
so that no calibration happens mid-sweep.

Stopping: `synth freq` clears the ramp and restores the registers it changed before it tunes. This
matters because the driver's own `set_freq` leaves the ramp enable bit as it was.

While chirping:

- `synth status` shows the chirp.
- `synth registers` works without disturbing the ramp.
- A running live view moves to the middle of the sweep. It shows 6.4 MHz at most, so a 10 MHz
  sweep does not fit, and its lock check and phase noise do not apply to a chirp.

## Checks

- Tests first: planner limits and rounding, start and centre, triangle, divided outputs, RF off
  without lock, and a clean return to a steady tone.
- On the board, with the Pluto: start and end frequency, sweep time, straightness, and how long the
  frequency takes to settle after each jump back. A 10 MHz sweep is measured as two halves. This
  sets the shortest sweep. Then the synth goes back to a steady tone.

## Found on the board

- The lock-detect pin stays low in ramp mode, even with a zero-size ramp. The tool switches that
  pin to readback for the length of the chirp and judges lock from the tuning voltage (R110).
- RAMP_LIMIT_HIGH counts the fraction of N at the start frequency as well as the ramp. With the
  datasheet's formula, a chirp that starts off a multiple of 100 MHz never leaves its start.
- Sweep periods matched the plan to within 10 ns and rates to within 0.1 % where the loop had
  settled, at 2.4, 5.7 and 5.8 GHz, for sawtooth and triangle, from 100 us to 1.29 ms.
- A sawtooth overshoots to as much as 1.1 MHz below its start after the jump back.

## Added later: sweeps up to 200 MHz

`--wide` lifts the 10 MHz limit to 200 MHz at the VCO, to see the effect. Without it nothing changes.

The board was mapped in 12 MHz slices with the Pluto:

- With calibration only at the start, a sweep from 5.79 GHz stayed straight for 86 MHz, then stuck there.
  From 3.3 GHz it stopped before 40 MHz. The chip still reported lock while stuck.
- So the reach is set for each VCO band, at about 1 V of tuning at the band's lowest gain (table 135)
  and at most the 50 MHz that table 139 suggests: 30, 35, 45 or 50 MHz.
- A wider sweep sets RAMP_THRESH to that reach, with a 50 us pause (table 139). It covered all 200 MHz,
  as a sawtooth and a triangle, with the right rate between pauses, and 100 MHz from 3.21 GHz.
- The chip resets its pause to about 350 us, so both pause registers are now written.

Not built: calibrating at the middle of the sweep instead of its start, which may nearly double the
smooth range.

The Chirp page joins wide sweeps from captures 10 MHz apart or less (`analysis/stitch.py`). Neighbours
overlap, and each is timed from the moment the rising sweep crosses their boundary. Boundaries keep
clear of the pauses on the way up. A sweep that cannot be followed to its end is reported, since lock
does not show that.

## Left out for now

Sweeps longer than 1.31 ms, bursts, an external trigger, a sync output
for a receiver, and chirp controls on the web page.
