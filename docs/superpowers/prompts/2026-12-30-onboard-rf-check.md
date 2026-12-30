# Task: check RF A on the existing radar-synth board, using only the board itself

Repo: `radar-synth`. Work in your own git worktree and branch from `main`. Leave `hardware/` and `firmware/`
unchanged. Do not commit or push until I ask.

## Goal

Add a `synthscope onboard` command that shows whether the synthesizer produces RF on output A, using the
ESP32-S3 already on the board as the receiver. **Nothing is connected to J4, J5 or the XIAO's antenna
connector.** The only cable is USB. The S3 listens for the small amount of RF that leaks across the board.

This is an experiment: nobody has shown yet that the leakage is strong enough. "Not detectable" is a valid
result. Report it plainly; do not loosen the criteria to get a pass.

## Skills

Load each one before the work it covers, and follow it.

1. `superpowers:using-git-worktrees`: set up the workspace.
2. `superpowers:writing-plans`: write a short plan, then **stop for my approval** before coding.
3. `sigma0-python`: all Python. Its type, docstring, error-handling and ruff rules apply to new code.
4. `sigma0-code-quality`: size and complexity budgets, no hardcoded ports or paths, no unexplained numbers.
5. `superpowers:test-driven-development`: write each test first and see it fail.
6. `sigma0-sdr`: IQ decoding, carrier detection and thresholds.
7. `superpowers:systematic-debugging`: if a test or the hardware misbehaves.
8. `superpowers:verification-before-completion`, then `code-review`: before you report back.

## How it works

The S3 temporarily runs unmodified [esp-sdr](https://github.com/ESPARGOS/esp-sdr) in place of MicroPython.
The computer then does two things over the one USB serial connection:

- **Controls the LMX2572** by setting pins with `GPIO <pin> <0|1>`, one SPI edge at a time.
- **Receives** with `FREQ`, `GAIN MANUAL` and `CAP16` or `CAP20`.

Use about 2.4 GHz. In esp-sdr's tests the S3 received nothing at 2.85 GHz or above, so it cannot check the
board's normal 5.8 GHz output.

## Facts already checked

esp-sdr was read at commit `1e8715f`. Pin it.

- **Pins (S3 GPIO):** CE 3, CSB 5, SCK 10 (idles high, SPI mode 3), SDI 6, MUXout 42, reference enable 7,
  reference select 8 (high = on-board 100 MHz). Hold SYNC 39, RAMPCLK 4, RAMPDIR 40 and SYSREFREQ 41 low.
  `firmware/board.py` is the source. From the source code, esp-sdr should allow all of them; confirm with `GPIO?`.
- **Safe at boot:** esp-sdr leaves pins floating. Pull-downs R14 and R20 then hold CE and the reference off.
- **No readback:** esp-sdr can set pins but not read them, so lock detect is unavailable. Do not report "locked".
  `LMX2572.setup()` turns RF off when it sees no lock, so call its separate steps: `enable`, `reset`,
  `set_output_power`, `set_freq`, `set_output_port`.
- **Reuse `firmware/lmx2572.py`** for register values, through a small adapter for its SPI, pin and MicroPython
  `time` calls. Do not copy the register map, and do not pretend the lock pin is high.
- **Size:** a full setup is 144 register writes and a retune is 15. Each GPIO command needs its reply before the
  next, so setup is roughly 10,000 round trips. Measure it, and skip commands that would not change a pin.
- **Captures:** at most 16,380 samples; S3 rates are 80, 40 and 16 MS/s. Q arrives negated. Check the CRC32.
  Tuning is in whole MHz. Gain is an index, not dB. Protocol: `docs/protocol.md` and `docs/rx-controls.md` in esp-sdr.
- **Licence:** esp-sdr is GPL-3.0. Write the client from its protocol documents and copy none of its code.

## The measurement

- Avoid multiples of 40 MHz (assumed S3 crystal; check) and 100 MHz (synthesizer reference), where the board's
  own clocks could look like a signal. 2453 MHz is a reasonable start.
- Tune the receiver a few MHz away from the signal, clear of its own DC offset.
- Choose one manual gain that does not clip with RF A on, then keep it for every comparison.
- Interleave the states and repeat them, because nearby Wi-Fi and Bluetooth come and go.
- Start at a low output power. Raise it only if there is no signal.

| Check | Pass |
|---|---|
| RF A on, then off, at least 5 times | Carrier at least 10 dB stronger in every on state than in any off state |
| Synthesizer moved to three frequencies | Carrier follows each one, with one ppm error explaining all three |
| Receiver retuned by 1 MHz | The signal's absolute frequency does not move |
| CE low | Carrier disappears |

The 10 dB figure is a starting point. Justify any change from measured noise **before** judging the result.

Use synthscope's existing verdicts and exit codes: PASS, FAIL and INCONCLUSIVE. No carrier in any state is
INCONCLUSIVE, because weak leakage and a dead output look the same here.

A pass shows that the PLL runs at the commanded frequency and that output A switches on and off. It does **not**
show output power, the J4 connector path, lock-detect status or 5.8 GHz operation. Say so in the output and the README.

## Code

- Work in `tools/synthscope`, which uses `pixi`. Read its README, `radio.py`, `measure.py`, `dsp.py` and `cli.py`
  first, and reuse the carrier detection and report types where they fit.
- Keep serial transport, esp-sdr protocol, synthesizer control and pass/fail logic separate. The pass/fail logic
  must need no hardware.
- The serial port is a required option. More than one USB serial device may be attached, so confirm the device with
  `INFO` and expect `S3SDR`.
- Always drive CE low and turn the reference off on exit, including after errors and Ctrl-C.
- Existing external-radio commands require a stated attenuation. Keep that check for them; it does not apply here.
- Test against a simulated serial device: bad CRC, short reads, `ERR` replies, lost connection, clipping, Q sign,
  Wi-Fi-like interference, no carrier, and cleanup on failure. Check the SPI bits against the register model in
  `tests/fake_board.py`.

## Hardware steps: ask me first

Do all of the software before touching the board. Then ask once, listing the port, the esp-sdr build and the
restore command, and wait for a yes. After that:

1. Identify the board's port. Do not probe or flash any other device.
2. Back up the S3's entire flash with `esptool`, read it twice and compare. Do not continue unless they match.
   Keep the backup out of git.
3. Flash esp-sdr's `esp32s3` build and run the test.
4. Restore the backup, verify it, and confirm that MicroPython starts and reports the PLL locked at 5.8 GHz.

`esptool` and ESP-IDF were not on the PATH when this was written. Ask before installing either one or downloading
a firmware image.

If there is no signal, stop and report. Fitting the XIAO's antenna is a possible next step, but it is my decision.

## Done when

- `pixi run test` and `pixi run lint` pass in `tools/synthscope`, and `uv run pytest -q` passes at the repo root.
  Before this work they passed with 86 and 89 tests.
- New files pass `ruff` with the `sigma0-python` ruleset (`assets/ruff.toml` in that skill), and a type check.
- `scripts/check_budgets.py` from `sigma0-code-quality` reports nothing for the new code. It needs `lizard`. List any
  older findings separately; do not fix them here.
- The synthscope README covers the command, its limits, and flashing and restoring.
- Your report gives the measured level in each state, the frequency errors, the gain and power used, and the
  verdict. If the hardware test was not run, say so first.
