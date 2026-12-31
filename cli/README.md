# radar-synth command line

One tool to control the radar-synth board, watch its spectrum and measure its output. It uses an
ADALM-PLUTO (default) or an Ettus USRP B200 to listen.

**New here? Start with [Using radar-synth](../docs/using-radar-synth.md).** This page is the reference.

| Group | Commands | Needs |
|---|---|---|
| `synth` | `status`, `freq`, `chirp`, `power`, `on`, `off`, `registers`, `selftest` | the board on USB |
| `view` | `start`, `stop`, `status` | a radio |
| `measure` | `check`, `steps`, `chirp`, `scan`, `capture`, `analyze` | a radio; `steps` and `chirp` also need the board, `analyze` neither |
| `radio` | `info`, `selftest` | a radio |

Run `./radar-synth` from the top of the repository, or by its path from any other folder. Add
`--help` to any command for its options, examples and exit codes.

```bash
brew install pixi                               # once
./radar-synth synth freq 5.8G                   # control
./radar-synth view start --atten 40             # watch, in a browser
./radar-synth view stop                         # release the radio
./radar-synth measure steps 5.7G 5.8G 5.87G --atten 40  # judge
```

## Before connecting

**Fit 40 dB of attenuation (for example 30 dB + 10 dB, DC to 6 GHz) between the synth and the
radio's receive port** (RX on the Pluto, RX2 on the B200). The LMX2572 can deliver about +9 dBm.
The Pluto is damaged above +2.5 dBm and the B200 above -15 dBm. The tool refuses to run with
less than 25 dB stated, but it cannot check what is fitted. Leave the radio's transmit port
unconnected except during `radio selftest`.

Output A is J4. Its unused half is already terminated on the board. If output B is enabled,
put a 50 ohm load on whichever of J4 and J5 is not in use.

## Set up the radio

```bash
./radar-synth radio info                 # Pluto
(cd cli && pixi run images)              # B200 only, once: firmware and FPGA image
./radar-synth radio info --radio b200
```

The Pluto is reached over USB, not its network address, so a LAN on 192.168.2.x does not matter.
It must be set to tune to 6 GHz; `radio info` shows its range. Stock units stop at 3.8 GHz. The tool
turns the Pluto's transmitter off (except during `radio selftest`), and it stays off until the Pluto restarts or another
program turns it on.

UHD comes from conda-forge because the Homebrew build has no Python API.

## Check the Pluto first

```bash
./radar-synth radio selftest
```

**Disconnect the synth**, then cable the Pluto's TX to its RX through 20 to 30 dB of attenuation.
The Pluto sends low-power tones, clean and deliberately faulty, and the command confirms that
each gets the right verdict. It takes about 25 seconds and always turns the transmitter off.
TX and RX share a crystal, so it does not test absolute frequency accuracy, and phase noise
looks better than it will with the synth.

**Refit 40 dB before connecting the synth.** The self-test attenuation is not enough.

## Control the synth

With the board on USB and running this repository's firmware:

```bash
./radar-synth synth status            # lock, frequency, power code and outputs
./radar-synth synth freq 5.8G         # 12.5 MHz to 6.4 GHz, in whole Hz
./radar-synth synth power 20          # output A's power code, 0 to 63
./radar-synth synth off               # output A; "on" needs lock
./radar-synth synth registers 36-46   # read from the chip
```

- `freq` turns RF off, tunes, and restores the outputs only once the PLL locks. If it does not
  lock, RF stays off: run `freq` again, then `on`.
- `freq` also moves a live view that is running on this computer, so the page's synth frequency,
  error and lock check match. Add `--no-view` to leave it. A measurement in progress there, or a
  frequency beyond the radio's range, leaves the view where it is and says so.
- The power code is not in dBm, and has little effect above 35. Keep the attenuation fitted.
- Settings last until the board restarts. It then returns to 5.8 GHz with output A on.
- `off` switches only output A off. To cut the RF supply on boards that can, run `rf_off()` at the
  board's own prompt. `freq` and `on` then need `rf_on()` first.
- `registers` interrupts lock and RF for a moment, except during a chirp. The other commands,
  except `freq` and `chirp`, do not.
- `--board` chooses between several boards, `--json` suits scripts, and `--sim` needs no board.
- Close anything else that uses the board's serial port, such as Thonny. The command interrupts
  any program running on the board, but does not restart it.
- Exit codes: 0 locked, 1 not locked, 2 could not run.

### Chirps

```bash
./radar-synth synth chirp 5.8G --bandwidth 10M --rate 10M/ms            # starts at 5.8 GHz
./radar-synth synth chirp 5.8G --bandwidth 10M --time 1ms --center      # centred on 5.8 GHz
./radar-synth synth chirp 5.8G --bandwidth 10M --time 1ms --triangle    # up, then down
./radar-synth synth freq 5.8G                                           # back to a steady tone
```

- The chip repeats the sweep by itself until `freq`, `off` or a restart.
- Bandwidth: up to 10 MHz from 3.2 GHz up, 5 MHz from 1.6 GHz, 2.5 MHz from 800 MHz, and so on.
- `--wide` allows 20 times that: 200 MHz from 3.2 GHz up. Beyond what the oscillator can reach in one
  go, the chip pauses to recalibrate, for at least 50 us each time, and the output wanders as it
  does. The reply says how often. See
  [Sweep wider than 10 MHz](../docs/using-radar-synth.md#sweep-wider-than-10-mhz).
- One sweep takes 100 us to 1.31 ms. Give either that or the rate. The longest that fits depends on
  the bandwidth: 1.29 ms at 10 MHz, 1.12 ms at 1 MHz.
- Rates come in steps of about 0.3 MHz/ms from 3.2 GHz up. The bandwidth is kept and the time
  moves, so 10 MHz in 1 ms takes 986.90 us. The command prints what the chip really does.
- A sawtooth needs about 25 us to settle after each jump back, and dips below its start for a few
  microseconds: by up to 3 MHz for a 10 MHz sweep. Keep that far from a band edge. A triangle does
  neither.
- The live view switches to Chirp mode, and back to CW after `synth freq`. `measure chirp` judges a
  chirp; the other `measure` commands need a steady tone.

### Self-test

```bash
./radar-synth synth selftest
```

It tests the board over USB in a few seconds, without a radio. Both outputs are off, confirmed by
reading the chip, until it returns to the earlier frequency. Then the outputs that were on come back,
so whatever is connected to J4 must still be safe for that.

| Check | Passes when |
|---|---|
| registers | R1 to R106 and R114 to R125 read back what was last written |
| reference | the Si570 answers on its I2C bus. Not tried if the external reference on J3 is selected, or if the PLL locks without an Si570 |
| lock range | the PLL locks at 65 points from 3.2 to 6.4 GHz, by both the lock pin and the tuning voltage |
| lock time | the slowest takes at most 30 ms; more is marginal |
| VCO calibration | its result follows the frequency and never sits at the end of its range |
| loss of lock | lock detect goes low while the Si570 is switched off, and recovers. Not tried without an Si570 |

- If the registers and the Si570 are fine but nothing locks or calibrates, it says that the 100 MHz
  clock is probably missing, and where to look.
- A board with the Crystek CCHD-575 as its reference is INCONCLUSIVE at best, because that part has no
  I2C and cannot be switched off. An Si570 that runs but does not answer looks the same. This has been
  tried only in simulation.
- It does not test output power, frequency accuracy, the output dividers (so nothing below 3.2 GHz),
  ramps or SYNC.
- A register bit that is stuck shows only if the present settings need its other value.
- It refuses while a chirp is running. If it stops part-way, the message says
  whether RF is off or may be on. The outputs come back only if the lock pin and the tuning voltage agree
  that it locked.
- Exit codes: 0 pass, 1 fail, 2 could not run, 3 marginal or inconclusive.
- On 2026-12-31 a working board passed every check in 6 s. Its slowest lock took 14 ms, and lock detect
  dropped when the reference stopped. That RF is off was read from the chip, not checked with a radio, and
  no faulty board has been tried.

## Live view in a browser

```bash
./radar-synth view start --atten 40              # opens at 5.8 GHz, this computer only
./radar-synth view start --atten 40 --external   # the local network can watch too
./radar-synth view status
./radar-synth view stop
```

`start` prints the address to open. Add a frequency (`view start 5.7G`), `--port`, or
`--sim locked` to try it without a radio.

| Part | Shows |
|---|---|
| Spectrum | the carrier, the allowed frequency error, spurs, a marker, average and max hold |
| Run lock check | the same checks and limits as `measure check` |
| Phase noise | averaged over up to 100 captures; it restarts if the signal jumps or relocks |
| Frequency over time, Waterfall | updated with every capture |
| Wide sweep | signals up to 1 GHz apart, including spurs at multiples of the 100 MHz reference |
| Step test | the same test as `measure steps`; the page says when to tune the board |

- With `--external`, other computers can watch but not change anything. There is no login and no
  encryption, so use it only on a network you trust. Open the 127.0.0.1 address to keep control.
- The server holds the radio while it runs. Stop it before using `measure` or `radio`. `synth` works alongside it.
- **Follow signal** centres the spectrum on the synth and retunes the radio as needed. The error,
  lock check and step test still use the frequency you entered. It holds its place if the signal
  goes, and ignores lines outside the allowed error.
- Averaging steadies the phase noise curve but cannot remove the receiver's own noise.
- It rests while no page is open. The log is in `~/.local/state/radar-synth`.
- In a wide sweep, the Pluto adds lines of its own: harmonics of its clock, and faint
  copies of the synth about 30 dB down. Both are labelled. The saw-tooth noise floor is also the Pluto's.
- Live readings come from 30 ms captures. Use the lock check, which records 2 s, for a verdict.

### Chirp mode

`synth chirp` switches the page to **Chirp**, or press it and enter the chirp by hand. The view then
shows one complete sweep at a time instead of a spectrum.

| Part | Shows |
|---|---|
| One sweep | level against frequency, across, and time into the sweep, down |
| Frequency error | how far the sweep strays from a straight line, and when it settles |
| Level across the sweep | flatness, including the receiver's own response |
| Past sweeps | one row for each sweep captured |

- **Run** shows the newest sweep, several times a second. **Single** takes the next one and holds it.
- **Average** lines up 4, 16 or 64 sweeps from one capture. What repeats stays, and noise falls with
  the square root of the number. It hides differences between sweeps. Slow, wide sweeps may not all
  fit in the receiver's memory; the page says how many were used.
- **Time detail** resolves the frequency error and the sweep plot 2 or 4 times finer in time. That
  makes the error noisier, which averaging makes up for, and blurs the sweep plot in frequency.
- **Range** sets how far below the peak the colours reach: 20 dB shows only the sweep, 100 dB shows
  the noise. **Colours** offers Blue, Viridis, Magma and Turbo, for every waterfall. Both change only
  this browser, and work on a held sweep.
- At 100 us there are 10,000 sweeps a second, so most are not shown. With **Average** off, each one
  shown is a single real sweep.
- A longer sweep of the same bandwidth draws a thinner line. The guide
  [explains why](../docs/using-radar-synth.md#why-the-line-has-a-thickness).
- No wire joins the synth to the receiver. The start is found in the signal, from the jump back or
  the turn. That can put the start frequency out by about 50 kHz on the fastest sawtooth, and less
  on slower ones.
- The Pluto captures sweeps up to 10 MHz wide at once if its receive filter opens to 40 MHz or more,
  and joins wider ones from several captures, which takes a few seconds. An unmodified one, and the
  B200, stop at about 3.8 MHz.

## Measure

```bash
./radar-synth measure check 5.8G --atten 40 --plot lock.png
./radar-synth measure steps 5.79G 5.8G 5.81G --atten 40
./radar-synth measure chirp --atten 40 --plot chirp.png
./radar-synth measure scan 5.5G 6G --atten 40
./radar-synth measure capture 5.8G --atten 40 --seconds 5 -o captures/run1
./radar-synth measure analyze captures/run1 --plot run1.png
```

- `steps` tunes the board over USB, then returns it to its earlier frequency. Output A must be on.
  Use `--by-hand` to tune it yourself.
- Steps must not all be multiples of 100 MHz apart. The synth leaks faint spurs at that
  spacing, so a stuck synth would seem to follow. The tool refuses such a set.
- `chirp` judges the chirp that is already running. It asks the board over USB what that is, and
  changes nothing there. `--average` sets how many sweeps to average (64 if they fit).
- Let the Pluto warm up for 20 minutes before trusting drift or small frequency differences.
- Add `--sim locked` (or `unlocked`, `wrong`, `absent`, `sdr-spur`) in place of `--atten` to try a
  command without hardware. `chirp` offers `locked`, `wrong` and `absent`.
- Exit codes: 0 pass, 1 fail, 2 could not run, 3 marginal or inconclusive.

## What the results mean

| Check | Passes when |
|---|---|
| carrier | a line stands 20 dB above the noise |
| frequency | within the reference limits: 61.5 ppm for the Si570 plus 25 for the Pluto or 2 for the B200 |
| drift | at most 1 kHz peak to peak; above 20 kHz fails |
| close-in noise | below -70 dBc/Hz at 1 to 3 kHz; above -64 fails |
| phase jitter | at most 5 degrees rms from 1 to 500 kHz; above 15 fails |
| retune | the line stays put when the receiver's own LO moves |
| steps | one ppm error explains every step to within 3 kHz |

For `measure chirp`:

| Check | Passes when | Fails when |
|---|---|---|
| start | within the same reference limits as frequency | beyond them |
| sweep time | within the reference limits plus 100 ns | 10 times that |
| rate | within 0.5% | over 2% |
| straightness | at most 0.1% of the bandwidth, rms, once settled | over 0.5% |
| settling | on its line within 30 us of the jump back, or of either turn of a triangle | over 50 us |

- Between the two is marginal. The dip below the start, and the level across the sweep, are printed
  but not judged.
- A sweep over about 10 MHz is joined from several captures, which do not show its start, straightness
  or settling. It can fail, but the best it can get is INCONCLUSIVE.
- If every capture has sweeps out of step, the command blames the receiver and exits with 2. If they
  all repeat at the same wrong interval, the synth fails. A sweep joined from several captures has no
  such test, so samples lost there may read as a fail.
- A fault seen in a weak signal (below -20 dBFS) at a gain you set with `--gain` is INCONCLUSIVE, because
  it may be noise. Leave `--gain` out to have it chosen.
- A joined sawtooth faster than 500 MHz/ms may not be found even if it is good, so that is INCONCLUSIVE.
- The last 3% of each sweep is not judged, so a sweep that stops slightly short can pass.
- A 100 kHz sweep with `--average 1` may read as marginal from noise alone.
- Averaging hides a fault that happens in only one sweep.
- The level across the sweep includes the receiver's own slope, about 2.3 dB over 10 MHz on the Pluto.
  That is taken out only when at least three whole captures are joined, so not at 30 MHz.
- A sawtooth's start reads high by about 0.4 us of sweep: 40 kHz, or 7 ppm, at 100 MHz/ms.
- On 2026-12-31 a working board passed at 5.8 GHz with 1 and 10 MHz sawtooths and triangles of about 1 ms,
  and with 10 MHz in 100 us: sweep time within 6 ns, rate within 0.01%, at most 0.014% off the line, and
  settled within 16 us. A 30 MHz sawtooth was INCONCLUSIVE with nothing wrong, the best it can get. Sweeps
  that pause to recalibrate, and faulty chirps, have been tried only in simulation.

For the others:

- A carrier alone does not show lock: an unlocked VCO can still radiate. `measure steps` is the
  strongest evidence.
- The Pluto hears its own 40 MHz crystal at 5.8 GHz (145 x 40 MHz), about 80 dB below a synth
  connected through 40 dB. The tool recognises such harmonics and does not count them.
- `measure analyze` never passes a recording outright, because it cannot repeat the retune check.
- The limits are estimates. Check them against a known-good source before trusting a
  marginal result.
- Phase noise and spurs include the receiver's own. Treat them as upper bounds on the synth.
- Levels are in dBFS, not dBm.
- Harmonics above 6 GHz, and spurs outside the 2 MHz capture such as the 100 MHz reference
  spurs, need `measure scan` or are out of reach.
- Spurs are listed but do not change the verdict unless they add up to a phase jitter failure.

## Development

Run these in `cli/`: `pixi run test` and `pixi run lint`. Tests need no hardware.

| Folder in `src/radar_synth/` | Holds |
|---|---|
| `commands/` | the command line, one module for each group |
| `synth/` | control of the LMX2572 through the board's MicroPython prompt |
| `radio/` | the Pluto, the B200 and a simulated receiver |
| `analysis/` | signal processing, verdicts, recordings and plots |
| `view/` | the web server and its page |

The Pluto path has been run on a real Pluto (Rev.B, firmware v0.39); the B200 path has not been
run on a real B200.
