# Using radar-synth

How to control the board, watch its output in a browser, and check that it is working. For every
option, add `--help` to a command. For what the results mean and their limits, see
[cli/README.md](../cli/README.md).

- [Connect it safely](#connect-it-safely)
- [Set up once](#set-up-once)
- [Make a steady tone](#make-a-steady-tone)
- [Watch it in a browser](#watch-it-in-a-browser)
- [Make a chirp](#make-a-chirp)
- [Read the Chirp page](#read-the-chirp-page)
- [Check the synth](#check-the-synth)
- [When something is wrong](#when-something-is-wrong)
- [All the commands](#all-the-commands)

## Connect it safely

    board J4 (output A) --- 30 dB --- 10 dB --- Pluto RX
    board USB ------------- computer ---------- Pluto USB

**Fit 40 dB of attenuation before anything is switched on.** The board turns output A on by itself
at power-up, and can damage a radio connected directly. Leave the Pluto's TX port unconnected.

`--atten 40` tells the tool what you fitted. It cannot check, so state it truthfully.

## Set up once

```bash
brew install pixi
./radar-synth synth status      # finds the board
./radar-synth radio info        # finds the Pluto and shows its range
```

The first command takes longer, because it installs what the tool needs. To run `radar-synth` from
any folder, link it from the top of the repository:

```bash
ln -s "$PWD/radar-synth" "$(brew --prefix)/bin/radar-synth"
```

The rest of this guide assumes you have. If not, type `./radar-synth` from that folder.

No hardware to hand? `radar-synth view start --sim locked` shows the page with a simulated synth.

## Make a steady tone

```bash
radar-synth synth freq 5.8G         # 12.5 MHz to 6.4 GHz
radar-synth synth power 20          # 0 to 63; not dBm
radar-synth synth off               # output A
radar-synth synth on
radar-synth synth status
```

Look for `locked` in the reply. If it says `NOT locked`, RF stays off; run `freq` again, then `on`.
Settings last until the board restarts, which returns it to 5.8 GHz with output A on.

## Watch it in a browser

```bash
radar-synth view start --atten 40
```

Open the address it prints, normally http://127.0.0.1:8765. The page has two modes:

| Mode | For | Shows |
|---|---|---|
| **CW** | a steady tone | spectrum, frequency error, spurs, phase noise, waterfall, lock check |
| **Chirp** | a repeating sweep | one sweep at a time, and how straight it is |

You rarely need to switch by hand: `synth freq` moves the page to CW at the new frequency, and
`synth chirp` moves it to Chirp with the right settings.

In CW mode, press **Run lock check** for a verdict. **Follow signal** keeps the tone centred.

```bash
radar-synth view status                          # is it running, and where?
radar-synth view stop                            # release the radio
radar-synth view start --atten 40 --external     # let others on the network watch
```

With `--external`, others can watch but not change anything. There is no login, so use it only on a
network you trust.

## Make a chirp

```bash
radar-synth synth chirp 5.8G --bandwidth 10M --time 1.31ms --center
```

The reply says what the chip really does:

    Chirp 5795.000000 to 5805.000038 MHz, sawtooth, 1290.56 us, 7.749 MHz/ms, locked, ...

- Give the speed as a time (`--time 1ms`) or a rate (`--rate 10M/ms`), not both.
- `--center` puts the frequency in the middle of the sweep. Without it, the sweep starts there.
- `--triangle` sweeps up and then down. Without it, the frequency jumps back after each sweep.
- `radar-synth synth freq 5.8G` ends the chirp and returns to a steady tone.

| Limit | Value |
|---|---|
| Bandwidth | 10 MHz from 3.2 GHz up, 5 MHz from 1.6 GHz, 2.5 MHz from 800 MHz, and so on |
| Shortest sweep | 100 us |
| Longest sweep | 1.31 ms at most. The chip climbs in whole steps, so it is 1.29 ms at 10 MHz and 1.12 ms at 1 MHz |

After each jump back, a sawtooth dips below its start and takes about 15 to 25 us to settle. For a
10 MHz sweep the dip is about 3 MHz, so keep that far from a band edge. A triangle does not dip.

## Read the Chirp page

The main plot is one sweep: frequency across, time downwards. A good chirp is a straight slanted line.

| Reading or tab | Tells you |
|---|---|
| Start error | how far the start is from what you asked, mostly from the two references |
| Off a straight line | how straight the sweep is, once settled |
| Settles to | how long after the start the error stays within the limit shown |
| Dips below start by | the overshoot after the jump back |
| **Frequency error** | the error at each moment of the sweep |
| **Level across the sweep** | flatness, including the receiver's own response |
| **Past sweeps** | whether sweeps change over time |

### Choose the settings

| To | Do this |
|---|---|
| Study one sweep | press **Single**; **Run** goes live again |
| Reduce noise | set **Average** to 16 or 64 sweeps |
| See fast changes in the frequency error | set **Time detail** to 4x finer, with **Average** at 64 |
| Keep the line in the main plot thin | leave **Time detail** at Usual, and use a longer sweep |
| See faint signals | raise **Range** to 80 or 100 dB |
| Change the colours | pick Blue, Viridis, Magma or Turbo under **Colours** |

Averaging lines up sweeps from one capture. What repeats in every sweep stays; noise, and anything
that happens in only one sweep, fades. Turn it off to look for occasional faults.

### Why the line has a thickness

The line is thicker than the signal really is. Each row of the plot looks at a short slice of time,
and the shorter the slice, the less exactly its frequency can be known. A longer slice blurs too,
because the chirp moves during it. **Usual** balances the two, so finer settings thicken the line.

A slower sweep allows longer slices. Measured on this board:

| Chirp | Line thickness, 10 dB down | Share of the bandwidth |
|---|---|---|
| 1 MHz in 98.68 us | 180 kHz | 18% |
| 1 MHz in 1.12 ms | 55 kHz | 5.5% |
| 10 MHz in 1.29 ms | 156 kHz | 1.6% |

A faster sample rate does not help, and neither does averaging. The tool picks the sample rate from
the bandwidth.

## Check the synth

These need a steady tone, and the radio to themselves, so stop the live view first.

```bash
radar-synth view stop
radar-synth synth freq 5.8G
radar-synth measure check 5.8G --atten 40 --plot lock.png    # does it look locked?
radar-synth measure steps 5.79G 5.8G 5.81G --atten 40        # does it go where it is told?
radar-synth measure scan 5.5G 6G --atten 40                  # what else is there?
```

`steps` is the strongest evidence of lock. To keep a recording and measure it later:

```bash
radar-synth measure capture 5.8G --atten 40 --seconds 5 -o captures/run1
radar-synth measure analyze captures/run1 --plot run1.png
```

If you doubt the radio itself, **disconnect the synth**, cable the Pluto's TX to its RX through 20 to
30 dB, and run the test below. Refit 40 dB before connecting the synth again.

```bash
radar-synth radio selftest
```

## When something is wrong

| You see | Likely cause | Do this |
|---|---|---|
| "No signal" in CW mode | the page is tuned away from the synth, RF is off, or it is chirping | run `synth status`, then `synth freq` with the frequency you want |
| "No matching sweep found" | the page's chirp settings differ from the synth's, or RF is off | run the `synth chirp` command again; it sets the page |
| A chirp shows as a flat block | the page is in CW mode | press **Chirp** |
| "The live view may be using it" | `measure` and `radio` cannot share the radio with the page | `radar-synth view stop` |
| The board is not found, or is busy | another program, such as Thonny, has its serial port | close it; with several boards, use `--board` |
| `NOT locked` | the synth did not settle | run `synth freq` again, then `synth on` |
| Fewer sweeps averaged than you asked | long sweeps fill the receiver's memory | nothing; the page shows how many it used |
| Faint slanted lines beside a 10 MHz sweep | not yet explained; possibly made by the receiver | do not count them as synth spurs |

The live view's log is in `~/.local/state/radar-synth`; `view status` prints its exact place.

## All the commands

| Command | Does |
|---|---|
| `radar-synth synth status` | show lock, frequency, power and outputs |
| `radar-synth synth freq` | tune to a steady tone |
| `radar-synth synth chirp` | sweep repeatedly |
| `radar-synth synth power` | set output A's power code |
| `radar-synth synth on`, `radar-synth synth off` | switch output A |
| `radar-synth synth registers` | read the chip's registers |
| `radar-synth view start` | start the browser view |
| `radar-synth view stop` | stop it and release the radio |
| `radar-synth view status` | show whether it is running |
| `radar-synth measure check` | judge one frequency |
| `radar-synth measure steps` | judge whether the output follows the synth's commands |
| `radar-synth measure scan` | find signals in a range |
| `radar-synth measure capture` | record IQ |
| `radar-synth measure analyze` | measure a recording |
| `radar-synth radio info` | show the radio and its range |
| `radar-synth radio selftest` | test the Pluto and cabling |

For scripts, `synth` commands and `measure check` accept `--json`. `synth` exits with 0 if locked, 1
if not, and 2 if it could not run. `measure check`, `steps` and `analyze` exit with 0 for pass, 1 for
fail, 2 if they could not run, and 3 for marginal or inconclusive.
