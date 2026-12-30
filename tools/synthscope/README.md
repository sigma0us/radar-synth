# synthscope

Checks the radar-synth board with an ADALM-PLUTO (default) or an Ettus USRP B200: is the output
present, on frequency, stable and clean?

## Before connecting

**Fit 40 dB of attenuation (for example 30 dB + 10 dB, DC to 6 GHz) between the synth and the
radio's receive port** (RX on the Pluto, RX2 on the B200). The LMX2572 can deliver about +9 dBm.
The Pluto is damaged above +2.5 dBm and the B200 above -15 dBm. The tool refuses to run with
less than 25 dB stated, but it cannot check what is fitted. Leave the radio's transmit port
unconnected except during `selftest`.

Output A is J4. Its unused half is already terminated on the board. If output B is enabled,
put a 50 ohm load on whichever of J4 and J5 is not in use.

## Setup

```bash
brew install pixi
pixi run synthscope info                 # Pluto
pixi run images                          # B200 only, once: firmware and FPGA image
pixi run synthscope info --radio b200
```

The Pluto is reached over USB, not its network address, so a LAN on 192.168.2.x does not matter.
It must be set to tune to 6 GHz; `info` shows its range. Stock units stop at 3.8 GHz. The tool
turns the Pluto's transmitter off (except during `selftest`), and it stays off until the Pluto restarts or another program
turns it on.

UHD comes from conda-forge because the Homebrew build has no Python API.

## Check the Pluto first

```bash
pixi run synthscope selftest
```

**Disconnect the synth**, then cable the Pluto's TX to its RX through 20 to 30 dB of attenuation.
The Pluto sends low-power tones, clean and deliberately faulty, and the command confirms that
each gets the right verdict. It takes about 25 seconds and always turns the transmitter off.
TX and RX share a crystal, so it does not test absolute frequency accuracy, and phase noise
looks better than it will with the synth.

**Refit 40 dB before connecting the synth.** The self-test attenuation is not enough.

## Use

```bash
pixi run synthscope check 5.8G --atten 40 --plot lock.png
pixi run synthscope steps 5.79G 5.8G 5.81G --atten 40
pixi run synthscope scan 5.5G 6G --atten 40
pixi run synthscope capture 5.8G --atten 40 --seconds 5 -o captures/run1
pixi run synthscope analyze captures/run1 --plot run1.png
```

`steps` asks you to tune the board by hand, or runs a command for you. With the board on USB
(not yet tried on the board):

```bash
pixi run synthscope steps 5.79G 5.8G 5.81G --atten 40 \
  --tune-cmd "uvx mpremote resume exec pll.set_freq({hz})"
```

Let the Pluto warm up for 20 minutes before trusting drift or small frequency differences.

Add `--sim locked` (or `unlocked`, `wrong`, `absent`, `sdr-spur`) in place of `--atten` to try
any command without hardware.

Exit codes: 0 pass, 1 fail, 2 could not run, 3 marginal or inconclusive.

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

- A carrier alone does not show lock: an unlocked VCO can still radiate. `steps` is the
  strongest evidence.
- The Pluto hears its own 40 MHz crystal at 5.8 GHz (145 x 40 MHz), about 80 dB below a synth
  connected through 40 dB. The tool recognises such harmonics and does not count them.
- `analyze` never passes a recording outright, because it cannot repeat the retune check.
- The limits are estimates. Check them against a known-good source before trusting a
  marginal result.
- Phase noise and spurs include the receiver's own. Treat them as upper bounds on the synth.
- Levels are in dBFS, not dBm.
- Harmonics above 6 GHz, and spurs outside the 2 MHz capture such as the 100 MHz reference
  spurs, need `scan` or are out of reach.
- Spurs are listed but do not change the verdict unless they add up to a phase jitter failure.

## Check the board on its own

`onboard` needs no radio, cable or attenuator. The board's own ESP32-S3 listens for the small
amount of RF that leaks across from the synthesizer. **Connect USB and nothing else**: leave
J4, J5 and the XIAO's antenna connector empty.

```bash
pixi run synthscope onboard --port /dev/cu.usbmodemXXXX
```

The ESP32-S3 must be running [esp-sdr](https://github.com/ESPARGOS/esp-sdr) commit `1e8715f` in
place of MicroPython (see below). The command refuses any other device or build. It has been
tested only against a simulated board: nobody has shown yet that the leakage is strong enough.

It tests at 2453 MHz, and at 100 MHz either side. An ESP32-S3 cannot receive 5.8 GHz.

| Check | Passes when |
|---|---|
| chip off | the line drops at least 10 dB when CE goes low |
| output switch | over 5 rounds, every on state is at least 10 dB above every off state |
| frequency | one error of at most 86.5 ppm explains all three frequencies to within 3 kHz |
| receiver moved | the line stays within 3 kHz when the receiver moves 1 MHz |

- **PASS** shows that the PLL runs at the commanded frequency and that output A switches on and
  off. It does not show output power, the J4 connector path, lock-detect status or 5.8 GHz
  operation.
- **INCONCLUSIVE** is a normal result. Weak leakage and a dead output look the same here. So does
  leakage from the synthesizer's divider, which keeps running with output A off.
- **FAIL** means a line that goes away with CE low, so it is the synthesizer's, is at the wrong
  frequency, stays behind after a retune, or moves with the receiver.
- The 86.5 ppm is 61.5 for the Si570 plus an assumed 25 for the ESP32-S3's crystal.
- The gain is a table index, not dB. Levels can be compared only within one run.

The command first chooses its settings. It raises the output power (codes 10, 25 and 50) until the
line is at least 16 dB stronger with output A on than off: the 10 dB limit plus a 6 dB margin. If
no code reaches that, it uses the highest that does not overload the receiver. It lowers the gain
only if most bursts clip, so passing Wi-Fi packets do not. Those readings are not counted: every
result comes from new ones.

The synthesizer and its reference are switched off when the command ends, including after an
error, Ctrl-C or closing the terminal. **That cannot happen if you unplug USB data while the
board stays powered, or stop the command with `kill -9`. Remove power from the board if either
happens.** esp-sdr can also transmit briefly while it calibrates itself, with no antenna to
transmit into.

### Fit and remove esp-sdr

These steps have not been tried on the board. They use `esptool` 5, and `PORT` is the board's port;
check it first, because another ESP32 may be attached. Keep the backup out of git: it may hold Wi-Fi
passwords.

1. Back up the whole flash twice. Stop if `cmp` reports a difference.

   ```bash
   esptool --chip esp32s3 --port PORT flash-id        # expect 16MB
   esptool --chip esp32s3 --port PORT read-flash 0 0x1000000 backup-1.bin
   esptool --chip esp32s3 --port PORT read-flash 0 0x1000000 backup-2.bin
   cmp backup-1.bin backup-2.bin && echo match
   ```

2. Build esp-sdr's `esp32s3` target from a clean checkout of `1e8715f`, as its README describes,
   and flash it with `idf.py -B build-s3 -p PORT flash`.
3. Run `synthscope onboard`.
4. Put MicroPython and the board's files back:

   ```bash
   esptool --chip esp32s3 --port PORT write-flash 0 backup-1.bin
   esptool --chip esp32s3 --port PORT verify-flash 0 backup-1.bin
   uvx mpremote connect PORT resume exec "print(pll.is_locked())"
   ```

## Development

`pixi run test` and `pixi run lint`. Tests need no hardware. The Pluto path has been run on a
real Pluto (Rev.B, firmware v0.39); the B200 path has not been run on a real B200, and
`onboard` has not been run on a real board.
