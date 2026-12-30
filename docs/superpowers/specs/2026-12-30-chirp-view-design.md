# CW and Chirp modes in the live view

Status: approved and built. Checked on the board with 1, 5 and 10 MHz sweeps, 100 us to 1.29 ms.
See "Added after the first build" for what changed since.

## Why

The live view captures 30 ms at a random moment and shows its spectrum. For a chirp that blends 30
to 300 sweeps into one flat trace, each waterfall row is the same plateau, and a sweep wider than
6.4 MHz does not fit. The user wants to see one sweep at a time, including fast ones.

## Review of today's view

| Finding | Effect on a chirp |
|---|---|
| 30 ms captures, no trigger | many sweeps blended; the start of a sweep is unknown |
| At most 8 MS/s | 6.4 MHz shown; a 10 MHz sweep is cut off |
| 200 Hz to 5 kHz resolution | far finer than a sweep allows, so time detail is lost |
| Error, jitter, spurs and lock check assume one steady line | the readings are meaningless |
| `synth chirp` tells the view only a frequency | the view cannot know it is a chirp |

Steady tones are measured well, so CW mode keeps today's behaviour unchanged.

## What the user sees

A **CW | Chirp** switch at the top. `synth chirp` switches the page to Chirp with the right
settings, and `synth freq` switches it back. It can also be switched by hand; Chirp mode then asks
for the start, bandwidth, sweep time and shape.

    [ CW | Chirp ]  Start 5800  Bandwidth 10  Sweep 99.86 us  Sawtooth   [ Run | Single ]  Gain
    +--------------------------------------------------+  One sweep
    | 0 us   \                                         |  Start      5800.00 MHz
    |          \        time into the sweep, down      |  Stop       5810.00 MHz
    |            \      frequency, across              |  Sweep      99.86 us
    | 100 us       \                                   |  Rate       100.1 MHz/ms
    +--------------------------------------------------+  Straightness, settling, overshoot
    [ Frequency error | Level across the sweep | Past sweeps ]

- **The waterfall becomes one sweep**: frequency across, time into the sweep downwards, filling the
  main plot. This replaces the spectrum while in Chirp mode.
- Below it: frequency error from a straight line, level against frequency, and past sweeps, with one
  row for each captured sweep.
- **Run** shows the newest whole sweep, up to about 10 a second. **Single** captures one and holds it.
- Lock check, phase noise, spurs, step test and Follow signal are hidden, as they need a steady tone.

At 100 us per sweep there are 10,000 sweeps a second, so the page shows a sample of them. Each one
shown is a complete, real sweep, not an average.

## Triggering

No wire links the synth to the Pluto, so the trigger is found in the signal:

1. Capture one continuous block a little over two sweeps long.
2. Measure frequency against time, and fit the known rate to find where each sweep starts.
3. Cut out the first whole sweep. A triangle is cut from its lowest point, up and down.
4. Check the spacing of the starts. If samples were lost, or no sweep is found, say so and try again.

Tested on saved captures of this board: starts were spaced correctly to within 35 ns, in under 4 ms.

## Capturing faster sweeps

The Pluto on this bench takes 61 MS/s over 56 MHz. Chirp mode captures one block into the Pluto's
own memory at up to 40 MS/s, where a 10 MHz sweep fits whole and level stays within 2 dB across it.
The rate is chosen from the bandwidth. The present "samples lost" flag also counts gaps between
blocks, so for a single block it is replaced by the spacing check above.

The time window for the map is matched to the sweep rate: about 5 us at 100 MHz/ms and 15 us at
10 MHz/ms, giving about 250 rows for each sweep.

A Pluto limited to 20 MHz, or a B200 (8 MS/s here), shows what fits and refuses wider sweeps with
the reason.

## Approaches

1. **Find the sweep in the signal (recommended).** No wiring, and works with the board as it is.
2. A trigger wire from the board to the Pluto. The standard Pluto firmware has no trigger input, so
   it would need custom firmware.
3. Make the synth sweep once on command. The delay from USB to capture varies by milliseconds, so
   the sweep still has to be found in the signal, and it no longer sweeps continuously.

## How it is built

- `analysis/sweeps.py` (new): find sweeps, cut one out, make the map, and measure it.
- `view/chirps.py` (new): choose the rate, capture, and describe a sweep for the page.
- `radio/pluto.py`: a single-block wide capture beside the present one.
- `view/schema.py`, `engine.py`, `frames.py`: the mode, chirp settings, Run and Single, and a `chirp`
  message. The command line sends the chirp instead of only its middle.
- `view/static/chirp.js` (new): the Chirp page, to keep `app.js` within its size limit.
- `radio/sim.py`: a simulated chirp, so that `--sim` and the tests cover all of this.

## Checks

Tests first: starts found at any alignment, sawtooth and triangle, noise, no signal, lost samples,
switching modes, and Single. Then on the board: 1 MHz and 10 MHz, 100 us and 1 ms, both shapes,
compared with the measurements in the chirp design, and that CW readings have not changed.

## Added after the first build

- **Colours and Range**: Blue, Viridis, Magma and Turbo, and 20 to 100 dB. They change only the browser.
- **Average** (1, 4, 16 or 64 sweeps) and **Time detail** (usual, 2 or 4 times finer). Saved captures
  at 20, 40 and 60 MS/s showed that a faster rate does not lower the noise in the frequency error,
  while averaging aligned sweeps lowers it as the square root of their number. The rate therefore
  stays automatic.
- Averaging needs the sweep time to about one part in 100,000, so it is learned from the first few
  sweeps and then refined over the whole capture.

Frequency error on the board, in kHz rms once settled:

| Chirp | 1 sweep, 1 us a point | 64 sweeps, 1 us | 64 sweeps, 0.25 us |
|---|---|---|---|
| 10 MHz in 100 us, sawtooth | 3.9 | 0.44 | 1.6 |
| 10 MHz in 100 us, triangle | 4.2 | 0.50 | 1.1 |
| 1 MHz in 100 us, sawtooth | 3.1 | 0.38 | 0.76 |

## Left out for now

Sweeps beyond the synth's present 10 MHz and 100 us limits, saving sweeps to a file, and a
`measure chirp` command.
