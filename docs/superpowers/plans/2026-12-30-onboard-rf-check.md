# On-board RF Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Status:** Tasks 1 to 5 are approved and done, tested only against a simulated board. Task 6, the hardware test, has not been run or approved.

**Goal:** Add `synthscope onboard`, which uses the board's own ESP32-S3 as a receiver to show whether the synthesizer makes RF on output A.

**Architecture:** The computer talks to unmodified esp-sdr over one USB serial port. It clocks the LMX2572 registers out with `GPIO` commands, driven by the existing `firmware/lmx2572.py`, and records IQ bursts with `CAP20`. The run produces plain measurements; a separate module with no I/O turns them into a verdict.

**Tech Stack:** Python 3.13, NumPy, SciPy, pyserial (new), pytest, pixi.

**Spec:** `docs/superpowers/prompts/2026-12-30-onboard-rf-check.md`. It is on branch `feat/rfa-monitor-tap`.

## Global Constraints

- Leave `hardware/` and `firmware/` unchanged. Commit and push only when the user asks. Tasks therefore end with a check, not a commit. The user asked on 2026-12-30, after Task 5.
- Do not open, probe or flash any serial port until the user has said yes (Task 6).
- esp-sdr is pinned to commit `1e8715f04a7776cadf5767db8613c9cd23200b75`. It is GPL-3.0: work from its documents and copy no code.
- The serial port is a required option. `INFO` must answer `S3SDR`.
- Never report "locked". The output and README state that a pass does not show output power, the J4 path, lock-detect status or 5.8 GHz operation.
- CE goes low and the reference goes off on every exit, including errors and Ctrl-C.
- On/off limit: 10 dB. Any change must be justified from measured noise before the result is judged.
- New files pass `sigma0-python`'s `ruff.toml`, a type check, and `check_budgets.py`. Its `T20` rule bans `print`, so new modules return text and `cli.py` prints it.
- External-radio commands keep their `--atten` check. `onboard` does not have one.

## Decisions for the user

Tasks below assume the recommended answers.

1. **When is a poor on/off ratio a FAIL?** The brief's table reads as FAIL below 10 dB. The datasheet (section 7.3.6) says the divider stays powered "regardless of whether the RF output buffers are turned on or not". At 2453 MHz the divider runs, so the chip itself may leak the same frequency with output A off. A working board could then miss 10 dB.
   *Recommended:* keep the 10 dB limit for a PASS. If it is missed, report INCONCLUSIVE, because leakage from the divider and a dead output look the same. Report FAIL only when the line disappears with CE low, so it is the synthesizer's, and it is at the wrong frequency, stays at the old frequency after a retune, or moves with the receiver. A line that is merely missing at one of the other two frequencies is INCONCLUSIVE, because leakage varies with frequency. A line that stays with CE low is background, and also INCONCLUSIVE.
2. **Three frequencies: 2353, 2453 and 2553 MHz.** *Recommended.* All avoid multiples of 40 and 100 MHz and sit inside the range where esp-sdr measured S3 reception (2300 to 2650 MHz). The outer two are outside the Wi-Fi band.
3. **Frequency tolerance: 86.5 ppm.** This is 61.5 ppm for the Si570 plus an assumed 25 ppm for the S3 crystal, whose rating is not in the repo. *Recommended;* a value from the XIAO's crystal datasheet would be better.
4. **Add `pyserial` to `pixi.toml`** (3.5, on conda-forge). *Recommended.* For the type check, run `uvx pyright`, which downloads to uv's cache and installs nothing permanently.
5. **Refuse any esp-sdr build whose `VERSION?` revision is not the pinned commit.** *Recommended.* A prebuilt image from the esp-sdr website may be a different revision.

Later, for the hardware step: see Task 6.

## What was checked while planning

- Baseline: 86 synthscope tests and 89 root tests pass; lint passes.
- `check_budgets.py` already reports five findings, in `cli.py` (`build_parser`, `open_receiver`) and `measure.py` (`assess`, `check`, `steps`).
- Running the real driver against a pin counter gives 144 writes and 8,163 `GPIO` commands for setup, 15 writes and 884 for a retune, and 62 to turn output A off. Commands that would not change a pin are already excluded. esp-sdr polls for commands on a 1 ms tick, so setup should take very roughly 10 to 20 s.
- `set_output_port([])` raises `ValueError`, so it cannot turn RF off. Use `set_bit(44, 6, True)`: `R44` bit 6 is `OUTA_PD`.
- `measure.check`, `assess` and `steps` need 2 MS/s and at least 10 ms of samples. An S3 burst is 1.02 ms at 16 MS/s. The verdict, check and capture types can be reused, but these three functions cannot.
- `dsp.find_carrier` returns the strongest line in the whole band, which here may be the receiver's DC offset or Wi-Fi. It needs an optional search band.

## Measurement design

| Item | Value | Reason |
|---|---|---|
| Capture | `CAP20 16380 6` (16 MS/s, 10 bits) | Longest burst, so the finest resolution: about 1 kHz bins |
| Receiver frequency | synthesizer minus 3 MHz | Clear of DC; the synthesizer appears at +3 MHz |
| Search band | expected offset +/- 500 kHz | Wider than the 86.5 ppm limit (212 kHz), so a wrong frequency can be seen and not just missed. Excludes DC |
| Level of a state | median over 9 bursts of the peak level in the search band | One Wi-Fi or Bluetooth burst cannot set it |
| Carrier present | 20 dB above the median noise in the search band (`measure.MIN_SNR_DB`) | A noise peak in about 1,000 bins is typically 10 dB up |
| Output power codes | 10, then 25, then 50 | Start low; raise until set-up on and off differ by 16 dB. 50 is the firmware default |
| Gain | highest index, stepping down by 6, at which no more than 4 bursts in 9 clip with RF A on | Chosen once per power code, then fixed for every comparison |
| On/off rounds | 5 (`--rounds`, minimum 5) | From the brief |
| Frequency agreement | `measure.STEP_RESIDUAL_HZ`, 3 kHz | Existing limit. The S3's tuning error is unknown, so report the residual |

A burst is clipped when its peak exceeds `measure.CLIP_DBFS`. A state with 5 or more clipped bursts makes the run INCONCLUSIVE.

Sequence: safe pins, reference on, CE high, load and tune with output A off, output A on, choose power and gain, on/off rounds, receiver moved by -1 MHz, the other two frequencies (after the first, also listening at 2453 MHz for a line left behind), back to 2453 MHz with a final on state, CE low, safe pins. After every state, `GPIO?` must match the pins we set. If it does not, the S3 rebooted and the run stops, because a reboot releases CE and would look like "RF off".

## File Structure

All paths are under `tools/synthscope/`.

| File | Responsibility |
|---|---|
| `src/synthscope/serial_link.py` (new) | Bytes and lines over pyserial, with timeouts |
| `src/synthscope/espsdr.py` (new) | esp-sdr commands, replies, CRC and IQ decoding |
| `src/synthscope/onboard_synth.py` (new) | Pin map, GPIO-to-SPI adapter, loading the driver, safe shutdown |
| `src/synthscope/onboard_verdict.py` (new) | Measurements in, checks and verdict out. No I/O |
| `src/synthscope/onboard.py` (new) | The measurement sequence |
| `src/synthscope/dsp.py` (change) | Optional `band` on `find_carrier` and `frequency_track` |
| `src/synthscope/measure.py` (change) | Move the ppm fit out of `steps` into `fit_ppm`; no change in behaviour |
| `src/synthscope/cli.py` (change) | The `onboard` command |
| `pixi.toml`, `pixi.lock`, `README.md` (change) | pyserial; documentation |
| `tests/fake_espsdr.py` (new) | Simulated device: pins drive the LMX2572 model in the repo root's `tests/fake_board.py`, loaded by path, and its output becomes IQ |
| `tests/test_espsdr.py`, `test_onboard_synth.py`, `test_onboard_verdict.py`, `test_onboard.py` (new) | Tests |

## Changes made during the work

- `Evidence.chip_off` is a list: CE-low readings at all three frequencies, not only the main one. Otherwise an outside signal at 2353 or 2553 MHz could FAIL a working board, against decision 1. A step whose line does not drop 10 dB with CE low does not count as found.
- A line left behind counts only if it is within 10 dB of the weakest on state and at least 10 dB above the CE-low reading, for the same reason.
- When the receiver moves, a line that falls below 20 dB SNR but drops less than 10 dB is INCONCLUSIVE. It faded; it did not go away.
- The gain is checked for clipping at all three frequencies.
- SIGHUP (closing the terminal) shuts down like SIGTERM, and a failure while starting also shuts down.
- `tests/test_serial_link.py` was added. It uses a pseudo-terminal.
- `selftest`'s arguments moved into a helper with `onboard`'s, so that `build_parser` did not grow. It is now within its budget.

Three settings changed on 2026-12-30, with the user's approval. The verdict rules and limits are the same:

- **Power:** accept a code only when a set-up on/off pair differs by 16 dB, which is the 10 dB limit plus a 6 dB margin. This one rule also requires the line to drop when output A is off. In simulation, noise readings vary by up to about 1.5 dB between states; the rest of the margin allows for leakage that changes with frequency and during the run.
- **No code qualifies:** use the highest one that does not clip at the lowest gain.
- **Gain:** lower it only when more than half of the bursts clip (5 of 9). Set-up and readings share one function for this.

Set-up readings are never judged. The five rounds and all other states are read afresh.

## Review Focus

- The S3 reboots mid-run (a radio current spike can brown it out): stop with an error, never read it as "RF off". Task 5.
- Ctrl-C during a binary transfer: resynchronize first, then drive CE low. Task 3.
- USB unplugged: the pins stay as last set, so say plainly that RF may still be on and to remove power. Task 3.
- A steady outside signal at 2453 MHz: INCONCLUSIVE, not PASS or FAIL. Task 4.
- The board still runs MicroPython, or the port is another device: exit 2 with a clear message, having sent only `SYNC` and `INFO`. Task 2.

---

### Task 1: Search band and ppm fit

**Files:** Modify `src/synthscope/dsp.py`, `src/synthscope/measure.py`; test `tests/test_dsp.py`, `tests/test_measure.py`

**Interfaces produced:**
- `dsp.find_carrier(iq, rate, band: tuple[float, float] | None = None) -> Carrier`: peak and median noise taken only from offsets inside `band`
- `dsp.frequency_track(iq, rate, block_s=0.01, band: tuple[float, float] | None = None)`
- `measure.fit_ppm(measured: Sequence[tuple[float, float]]) -> tuple[float, float]`: ppm error and worst residual in Hz

- [x] Write failing tests, using 16,380 samples at 16 MS/s with a tone at +3.1 MHz and a 20 dB stronger one at 0 Hz:
  - `test_band_ignores_a_stronger_line_outside_it`: with `band=(2.8e6, 3.2e6)`, `freq_hz` is within 1 kHz of 3.1 MHz
  - `test_band_frequency_track_works_on_one_burst`: with `block_s=0.001`, within 50 Hz at 30 dB SNR
  - `test_empty_band_is_an_error`: `ValueError`
  - `test_fit_ppm_recovers_a_common_error`: 12 ppm at 2353, 2453 and 2553 MHz gives 12 within 0.001, residual below 1 Hz
- [x] Run `pixi run pytest -q tests/test_dsp.py tests/test_measure.py`; expect the new tests to fail.
- [x] Implement, with `steps` calling `fit_ppm`.
- [x] Run `pixi run test`; expect all to pass, the original 86 unchanged.

### Task 2: esp-sdr client

**Files:** Create `serial_link.py`, `espsdr.py`, `tests/fake_espsdr.py`, `tests/test_espsdr.py`; modify `pixi.toml`

**Interfaces produced:**
- `class Link(Protocol)`: `write(data: bytes) -> None`, `read_line(timeout_s: float) -> bytes`, `read_exact(count: int, timeout_s: float) -> bytes`, `close() -> None`
- `serial_link.SerialLink(port: str)` implements `Link`. Every pyserial or OS error becomes `RadioError`
- `espsdr.EspSdr(link: Link)`: `connect() -> str` (returns the revision), `resync()`, `set_pin(pin: int, level: int)`, `pin_states() -> dict[int, str]`, `tune(mhz: int)`, `gain_range() -> tuple[int, int]`, `set_gain(index: int)`, `capture() -> Capture`, `release()`
- `espsdr.decode_iq20(payload: bytes, samples: int) -> NDArray[np.complex64]`, full scale 1.0, Q sign corrected
- `fake_espsdr.FakeEspSdr` implements `Link`, with one switch per fault

`Capture.receiver` is `"esp32-s3"`, `clock_hz` is 40 MHz and `gain_db` holds the gain index. Do not add the S3 to `radio.SPECS`: that would offer it to `--radio`.

- [x] Add `pyserial = "3.5.*"` to `pixi.toml` and update the lock file.
- [x] Write failing tests:
  - `test_decode_known_bytes`: samples written by hand from the protocol's bit table, including -512 and 511, with Q negated
  - `test_tone_above_the_receiver_has_positive_offset`
  - `test_bad_crc_is_refused`, `test_short_read_is_refused`, `test_err_reply_is_refused`, `test_lost_connection_is_refused`: each raises `RadioError`
  - `test_connect_discards_old_bytes_up_to_the_nonce`
  - `test_connect_refuses_another_device`: `RadioError`; only `SYNC` and `INFO` were sent
  - `test_connect_refuses_another_revision`: another hash, and the pinned hash with `-dirty`
  - `test_each_command_waits_for_its_reply`
- [x] Run and see them fail; implement; run `pixi run test` and expect a pass.

pyserial's default DTR and RTS are kept. Changing one before the other could reset the S3's USB port; this is unverified until Task 6. `connect` retries `SYNC` for 5 s in case opening the port does cause a reset.

### Task 3: Synthesizer control and safe shutdown

**Files:** Create `onboard_synth.py`, `tests/test_onboard_synth.py`; extend `tests/fake_espsdr.py`

**Interfaces consumed:** `EspSdr.set_pin`, `pin_states`, `resync`, `release`
**Interfaces produced:**
- `OnboardSynth(radio: EspSdr)`, a context manager with `start(freq_hz: int, power: int)` (leaves output A off), `set_output(on: bool)`, `set_power(power: int)`, `set_freq(freq_hz: int)`, `chip_off()` (CE low) and `check_pins()` (raises `RadioError` if `GPIO?` differs from what was set)

The driver is loaded from `firmware/lmx2572.py` by path, found relative to the package. Its module-level `time` is replaced on that private copy only. The lock pin and SPI read raise an error if used, so nothing can report a lock. SPI is mode 3: change SDI while SCK is low; the chip samples on the rising edge.

- [x] Write failing tests:
  - `test_pin_map_matches_the_firmware`: runs `firmware/board.py` with a recording `machine` module and compares numbers and safe levels
  - `test_registers_arrive_intact`: the fake decodes SPI on rising SCK edges into `FakeLmx2572`; after `start` and `set_output(True)`, `rf_out_hz("A") == 2_453_000_000`, `violations == []`, `rf_out_hz("B") is None`
  - `test_start_leaves_output_a_off`
  - `test_output_off_keeps_the_pll_running`
  - `test_unchanged_pins_are_not_sent`: setup sends fewer than 8,500 GPIO commands
  - `test_asking_for_lock_is_an_error`
  - `test_exit_is_safe` for normal exit, `RadioError`, and `KeyboardInterrupt` during a capture payload: CE and reference are both 0
  - `test_reference_goes_off_even_if_ce_fails`
  - `test_lost_connection_warns_that_rf_may_be_on`: the original error is kept, with a note to remove power
- [x] Run and see them fail; implement; run `pixi run test` and expect a pass.

Shutdown ignores a second Ctrl-C until it finishes. SIGTERM takes the same path. Nothing can clean up after `kill -9`; the README says so.

### Task 4: Verdict

**Files:** Create `onboard_verdict.py`, `tests/test_onboard_verdict.py`

**Interfaces produced:**
- `Reading(level_dbfs: float, snr_db: float, freq_hz: float | None, clipped: bool)`, frozen; `freq_hz` is absolute, and `None` with no carrier
- `Evidence(rounds: list[tuple[Reading, Reading]], steps: list[tuple[int, Reading]], left_behind: Reading, moved: Reading, before_chip_off: Reading, chip_off: list[Reading])`, frozen; each round is (on, off), `steps` holds the commanded Hz for all three frequencies, `left_behind` is 2453 MHz after the synthesizer has moved away, and `moved` is after the receiver moved
- `judge(evidence: Evidence) -> list[Check]`; the overall result is `measure.worst`

- [x] Write failing tests, one per row:

| Test | Evidence | Verdict |
|---|---|---|
| `test_all_good` | on -40, off -70, follows, stays, CE low -70 dBFS | PASS |
| `test_no_carrier_anywhere` | noise only | INCONCLUSIVE |
| `test_clipping` | one clipped state | INCONCLUSIVE |
| `test_worst_round_decides` | one round of five separated by 9.9 dB | INCONCLUSIVE |
| `test_limit_is_inclusive` | weakest on exactly 10 dB above strongest off | PASS |
| `test_line_survives_chip_off` | same level with CE low | INCONCLUSIVE |
| `test_ignores_frequency_commands` | gone with CE low, still at 2453 MHz after a retune | FAIL |
| `test_missing_at_one_step` | no carrier at 2353 MHz, nothing left behind | INCONCLUSIVE |
| `test_wrong_frequency` | common error of 100 ppm | FAIL |
| `test_moves_with_the_receiver` | gone from the expected frequency once the receiver moves | FAIL |

- [x] Run and see them fail; implement; run `pixi run test` and expect a pass.

### Task 5: Sequence, command and README

**Files:** Create `onboard.py`, `tests/test_onboard.py`; modify `cli.py`, `README.md`, `tests/test_cli.py`

**Interfaces produced:**
- `onboard.run(radio: EspSdr, freq_hz: int, rounds: int) -> OnboardResult`, frozen, holding `evidence`, `checks`, `verdict`, `gain_index`, `power_code`, `revision`, `ppm`
- `onboard.format_result(result: OnboardResult) -> list[str]`: the level in each state, frequency errors, gain, power, verdict and limits
- CLI: `synthscope onboard --port PORT [--freq 2453M] [--rounds 5]`

Validate `--freq` before opening the port: whole MHz, all three steps (the frequency and 100 MHz either side) within 2300 to 2650 MHz, and none within 5 MHz of a multiple of 40 or 100 MHz.

- [x] Write failing tests against the fake:
  - `test_working_board_passes` with -12 ppm error; the reported ppm is within 1
  - `test_silent_board_is_inconclusive`, and it tried all three power codes
  - `test_wifi_bursts_do_not_change_a_pass`: 20 MHz wide noise in 3 of every 9 bursts
  - `test_wifi_alone_is_inconclusive`
  - `test_gain_is_fixed_after_selection`
  - `test_strong_leakage_steps_the_gain_down`
  - `test_reboot_mid_run_is_an_error`
  - `test_states_are_interleaved`: on, off, on, off in the command log
  - CLI: `--port` is required; `--atten` is rejected; exit codes 0, 1, 2 and 3; the output contains the limits and never the word "locked"
  - `test_bad_frequency_never_opens_the_port`: 2440M, 2500M and 5.8G
- [x] Run and see them fail; implement; run `pixi run test` and expect a pass.
- [x] README: the command, what a pass does and does not show, INCONCLUSIVE, backup, flash and restore, and that `kill -9` or unplugging mid-run can leave RF on.
- [x] Final checks: `pixi run test`, `pixi run lint`, root `uv run pytest -q`, `ruff` with the sigma0 config and `uvx pyright` on the new files, and `uvx --with lizard python <skill>/scripts/check_budgets.py tools/synthscope/src`, expecting no finding beyond the original five.
- [x] Load `superpowers:verification-before-completion`, then `code-review`. Report back.

### Task 6: Hardware, only after a separate yes

- [ ] Report the port, the esp-sdr build and the restore command, then stop.

The firmware must come from one of these:
- **Build the pinned commit (recommended).** An existing local ESP-IDF checkout contains the required commit `25fe69f`. That commit is ESP-IDF 6.2, which needs compiler `esp-16.1.0_20260609` (14.2 and 15.2 are installed), its own Python environment, its submodules in the new worktree, and esp-sdr's `esp-dsp` submodule. All are downloads that need approval. Use a separate ESP-IDF worktree; that checkout is the user's.
- **Download a prebuilt image.** Quicker, but the revision check fails unless it was built from `1e8715f`.

`esptool` is already in the local ESP-IDF Python environments, so it need not be installed.

- [ ] After a yes: identify the port, read the whole flash twice and compare, flash, run, restore, verify, and confirm that MicroPython reports the PLL locked at 5.8 GHz. Follow the brief's order, and stop on any mismatch.
