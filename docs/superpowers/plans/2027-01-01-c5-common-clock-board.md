# Rev 3.0 ESP32-C5 Common-Clock Board Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A reviewed KiCad project for a board whose ESP32-C5 and LMX2572 share one 48 MHz oscillator, with the C5's radio on a new SMA.

**Architecture:** Copy the Rev 2.0 project into `hardware/radar-synth-c5/`, keep the LMX2572 circuit and its layout, and replace
the controller, clock and supplies around it. Tests on the exported netlist state each connection that matters, and are
written before the sheet they check.

**Tech Stack:** KiCad 10.0.5, `kicad-cli`, the Kelvin KiCad tools, kicad-happy analysers, pytest run with `uv`.

**Spec:** `docs/superpowers/specs/2027-01-01-c5-common-clock-board-design.md`

## Global Constraints

- Do not change Rev 2.0: nothing in `hardware/*.kicad_*`, `hardware/output/` or an existing library file. Adding library files is fine.
- One 48 MHz clock for both chips. Nothing connects an LMX2572 output to the C5's radio.
- Four layers, 1.6 mm, JLC041611-7628. Outline, mounting holes, U2, its loop filter and RF traces, and J3-J6 do not move.
- C24, C26, R5 and C17 stay unfitted. The loop filter values do not change.
- Keep Rev 2.0 reference designators for parts that are kept.
- Work in a git worktree on branch `feat/c5-common-clock`. Do not push: `origin` is a public repository.
- **Ask Alan before** downloading data sheets, footprints or 3D models. Ordering and hardware tests are outside this plan.
- KiCad may be open on Rev 2.0 (`hardware/~radar-synth.kicad_pro.lck`). Do not close it or delete the lock file.

## Review Focus

Each line has a test in the task named.

1. J3's input and output links both fitted: two clock drivers fight. Only the output is fitted as built (Task 4).
2. RF supply off while the C5 runs: no pull-up or always-on driver may power the LMX2572 through a signal pin (Task 5).
3. USB-C and J6 both supplying 5 V: neither may drive the other (Task 3).
4. Slow clock or 3V3 supply: the C5 stays in reset until both are good (Task 3).
5. ESP32-C5HF4 or ESP32-C5NF8R2LA fitted: pin 25 is unconnected, and one footprint suits both (Tasks 2 and 5).

## Files

| File | Holds |
|---|---|
| `hardware/radar-synth-c5/radar-synth-c5.kicad_{pro,sch,pcb}` | Project, root sheet with connectors, board |
| `hardware/radar-synth-c5/power.kicad_sch` | 5 V inputs, three regulators, reset supervisors |
| `hardware/radar-synth-c5/clock.kicad_sch` | Oscillator, buffers, J3 links |
| `hardware/radar-synth-c5/controller.kicad_sch` | C5, USB-C, buttons, LED, J7 radio path |
| `hardware/radar-synth-c5/lmx2572_rf_pll.kicad_sch` | Rev 2.0 sheet plus SYNC re-timing |
| `hardware/lib/radar-synth-c5.kicad_sym` | New symbols |
| `hardware/lib/footprints.pretty/` | New footprints, added beside the existing ones |
| `hardware/radar-synth-c5/PARTS.md` | Chosen parts, data sheet facts used, stock and date |
| `hardware/radar-synth-c5/REVIEW.md` | Check results and open risks |
| `tests/hardware/netlist.py`, `tests/hardware/test_c5_board.py` | Netlist reader and tests |

---

### Task 1: Choose and verify the parts

**Files:** Create `hardware/radar-synth-c5/PARTS.md`

**Interfaces:** Produces an exact part number, LCSC number if any, package and pinout source for every reference below.

- [ ] **Step 1:** Ask Alan for approval to download the data sheets and Espressif's C5 land pattern file, listing each one.
- [ ] **Step 2:** Confirm each part against its data sheet. Record the value found, not just "pass".

| Ref | Part | Must be true |
|---|---|---|
| U3 | ESP32-C5HF4 v1.2 (C54951939) | In stock; both C5 packages fit one land pattern |
| U5 | CCHD-575-25-48.000 | Orderable; note price, lead time and minimum quantity |
| U7 | PL133-27GC-R | Accepts 48 MHz at J3's Rev 2.0 level |
| U10 | TLV75733P | At least 0.6 A at 3.3 V; temperature rise acceptable at 0.5 A from 5 V |
| U11 | LP5907MFX-3.3 | Supplies 60 mA |
| U12, U13 | TPS3808G33 | Open-drain output; CT to VDD gives about 300 ms; manual reset pin |
| U14, U15 | LMK1C1103, LMK1C1102, TSSOP-8 | Inputs may be driven with no supply |
| U16, U17 | 74AUP1G79, 74AUP1G04 | U17 plus U16 worst-case delay at 3.0 to 3.6 V is at most 6.8 ns; inputs tolerate no supply |
| U18 | USBLC6-2SC6 | |
| U19 | 2.4/5 GHz diplexer | Covers 2400-2484 and 5180-5885 MHz; 8 pads; note insertion loss |
| J7 | Samtec SMA part used for J4 | |
| J8 | GCT USB4110 | Shell tabs are surface-mount |
| Y1 | 48 MHz crystal, ±10 ppm | Not fitted |

  The 6.8 ns limit: half a 48 MHz cycle is 9.37 ns at 45% duty cycle, less 2.5 ns set-up at OSCin. SYNC changes after the falling edge, which keeps the 2 ns hold.

- [ ] **Step 3:** If a part fails, choose another that meets the same row and say why in `PARTS.md`. **If no 48 MHz oscillator of the chosen
  family can be ordered, stop and tell Alan**, as the phase noise estimate depends on it.
- [ ] **Step 4:** Commit: `docs: choose parts for the ESP32-C5 board`

### Task 2: Project, libraries and test harness

**Files:** Create the project files, `hardware/lib/radar-synth-c5.kicad_sym`, new footprints, `tests/hardware/netlist.py`, `tests/hardware/test_c5_board.py`

**Interfaces:** Produces, in `netlist.py`:

- `load(sch: Path) -> Netlist`, which exports with `kicad-cli sch export netlist` to a temporary folder
- `Netlist.net(ref: str, pin: str) -> str` and `Netlist.pins(net: str) -> set[tuple[str, str]]`
- `Netlist.value(ref: str) -> str` and `Netlist.fitted(ref: str) -> bool` (false when marked do-not-populate)

- [ ] **Step 1:** Write the failing tests. Skip the module when `kicad-cli` is missing.

```python
def test_rev2_reader():                       # proves the reader on a known board
    n = load(REV2)
    assert n.pins("/controller/lmx2572.ce") == {("R14", "2"), ("U2", "1"), ("U3", "3")}
    assert not n.fitted("C24") and n.fitted("C25")

def test_lmx_circuit_unchanged(n):
    for ref, value in {"C25": "15n", "C27": "2200p", "R15": "330R", "R16": "0R", "R17": "0R"}.items():
        assert n.value(ref) == value and n.fitted(ref)
    assert not any(n.fitted(r) for r in ("C24", "C26", "R5", "C17"))

def test_c5_footprint():                      # parses the .kicad_mod file
    assert pad_numbers == {str(i) for i in range(1, 50)}
    assert pad_pitch == 0.4 and centre_pad_size == 4.7 and centre_paste_windows == 9
```

- [ ] **Step 2:** Run `uv run pytest tests/hardware -v`. Expected: FAIL, files missing.
- [ ] **Step 3:** Write `netlist.py`. Copy the Rev 2.0 project to the new names, without `output/` or lock files. Point its library
  tables at `${KIPRJMOD}/../lib`. Set the title block to Rev 3.0 and keep the drawing sheet.
- [ ] **Step 4:** Draw the symbols missing from KiCad (ESP32-C5, LMK1C1102, LMK1C1103, diplexer) and the C5 and diplexer footprints. Give the C5 symbol all 49
  pins with the names in chip data sheet v1.5. Compare its land pattern with Espressif's file and record any difference.
- [ ] **Step 5:** Run the tests. Expected: PASS. Run `git status hardware/`: no existing file is modified.
- [ ] **Step 6:** Commit: `feat: start the ESP32-C5 board project`

### Task 3: Power and reset

**Files:** Create `power.kicad_sch`; modify the root sheet; extend `test_c5_board.py`

**Interfaces:** Produces nets `5V`, `3V3`, `3V3_CLK`, `3V3_RF` and `mcu_reset_n`. Consumes `rf_en` from Task 5.

- [ ] **Step 1:** Write failing tests:
  - J8 VBUS reaches `5V` only through D3, and J6 pin 1 only through FB1 and D1. Both cathodes are on `5V`.
  - U10 output is `3V3`, U11 output is `3V3_CLK`, and U8 output is `3V3_RF`. U10 and U11 enables are tied to `5V`.
  - U8 pin 3 is `rf_en`, with R31 100k to GND. R32 is 33k.
  - U12 senses `3V3` and U13 senses `3V3_CLK`. Both outputs are on `mcu_reset_n`, which has a 10k pull-up to `3V3` and 1 uF to GND. Both CT pins select 300 ms.
  - SW1 connects U12's manual reset pin to GND.
- [ ] **Step 2:** Run the tests. Expected: the new tests FAIL.
- [ ] **Step 3:** Draw the sheet. D3 is the same PMEG2010ER as D1. Keep U8's Rev 2.0 parts (C43-C45, NT1, R32) and R28, R29. Add the capacitors each data sheet asks for.
- [ ] **Step 4:** Run the tests. Expected: PASS. Commit: `feat: add power and reset`

### Task 4: Clock

**Files:** Create `clock.kicad_sch` from `reference_clock.kicad_sch`, then remove the old sheet; extend the tests

**Interfaces:** Produces nets `clk48_mcu` (C5 XTAL_P side), `clk48_lmx` (buffer B output to C16) and `clk48_sync` (buffer B output to U17). Consumes `lmx_clk_en`.

| Ref | Link | Fitted |
|---|---|---|
| R22 | U5 output to buffer A input | yes |
| R24 | U7 output to buffer A input | no |
| R23 | Buffer A Y2 to J3 side of C31 | yes |
| R21 | J3 side of C31 to U7 input | no |
| R30 | 1R5, `3V3_CLK` to U5's supply; remove to stop U5 | yes |
| R36 | Buffer A Y1 to buffer B input | yes |
| R37 | Buffer A Y1 to `clk48_lmx`, bypassing buffer B | no |
| R38 | Buffer B Y0 to `clk48_lmx` | yes |

- [ ] **Step 1:** Write failing tests for every row above, and:
  - U14 is on `3V3_CLK` with pin 2 (1G) high. U15 is on `3V3_RF` with pin 2 on `lmx_clk_en`.
  - U14 Y0 reaches U3 pin 5 through R40 (180R), then R41 (100R) to GND, then C50 (22p). U3 pin 4 (XTAL_N) connects only to unfitted crystal parts.
  - TP1 is on `clk48_lmx`. U4, U6, R20 and the Si570's I2C parts R18, R19 are gone.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Draw the sheet. 180R and 100R give about 1.0 V peak to peak from a 50 ohm, 3.3 V output; 330R in place of 180R gives about 0.7 V. Put both on the sheet as a note.
  Add Y1 and two capacitors, all unfitted, with the note "NOT COMMON CLOCK".
- [ ] **Step 4:** Run the tests. Expected: PASS. Commit: `feat: add the common 48 MHz clock`

### Task 5: Controller, radio input and SYNC

**Files:** Create `controller.kicad_sch`; modify `lmx2572_rf_pll.kicad_sch` and the root sheet; remove `xia0_esp32s3p_controller.kicad_sch`; extend the tests

**Interfaces:** Consumes all nets above. Produces `rf_en`, `lmx_clk_en` and the `lmx2572.*` signals.

- [ ] **Step 1:** Write failing tests:

```python
C5_PINS = {  # U3 pin: signal
    "9": "lmx2572.sync_gpio", "10": "lmx2572.rampclk", "14": "lmx2572.muxout", "15": "lmx2572.sck",
    "16": "lmx2572.sdi", "17": "lmx2572.rampdir", "18": "lmx2572.sysrefreq", "19": "lmx2572.csb",
    "33": "rf_en", "34": "lmx_clk_en", "35": "lmx2572.ce", "37": "led_n", "38": "boot_n",
}
```

  - Each pin above is on its net. U3 pin 7 is `mcu_reset_n`. Pins 20 and 21 reach J6 pins 3 and 4, with 499R on pin 20. Pins 22 and 23 reach J8 D- and D+ through 22R and U18.
  - Pins 25-28 and 30-32 (flash) are unconnected. Pin 29 (VDD_SPI) connects only to an unfitted 1 uF to GND, as in Figure 8-2. Pins 11, 12, 13 and 36 reach only test pads.
  - No `lmx2572.*` net has a resistor to `3V3` or `3V3_CLK`. CE has R14, 10k, to GND. `lmx_clk_en` has 100k to GND.
  - Every U3 supply pin has the capacitors in Figure 8-2. J8's CC1 and CC2 have separate 5.1k resistors to GND.
  - Radio: pin 48 to U19's high port, pin 42 to its low port, and its common port to J7, each through its own three-part network. No radio net touches U2.
  - SYNC: R12 (fitted, GPIO) and R13 (unfitted, J6 pin 6 through U1) meet at `sync_raw`, with 100k to GND. `sync_raw` is U16's D input; U17 inverts `clk48_sync`
    into U16's clock; U16's output reaches U2 pin 5 through R33 (0R, fitted). R34 (0R, unfitted) bypasses U16. U16 and U17 are on `3V3_RF`.
- [ ] **Step 2:** Run the tests. Expected: FAIL.
- [ ] **Step 3:** Draw the sheets. Radio networks start as 0R in series with both shunts unfitted. Add a note beside J7: maximum 0 dBm, no DC, may transmit.
- [ ] **Step 4:** Run the tests. Expected: PASS, and the Rev 2.0 reader test still passes.
- [ ] **Step 5:** Run ERC with `kicad-cli sch erc --severity-all`. Expected: 0 errors. Rev 2.0 has 9 library warnings; explain any other kind in `REVIEW.md`.
- [ ] **Step 6:** Commit: `feat: add the ESP32-C5, radio input and SYNC re-timing`

### Task 6: Schematic review

**Files:** Create `hardware/radar-synth-c5/REVIEW.md`

- [ ] **Step 1:** Run kicad-happy's `analyze_schematic.py`. Settle every finding: fix it, or record why not.
- [ ] **Step 2:** Have a fresh reviewer compare the schematic PDF and netlist with the design, Figure 8-2 and the data sheets. Do not tell it what was found before.
- [ ] **Step 3:** Fix what it finds, adding a test for each wiring fault. Run all tests and ERC again.
- [ ] **Step 4:** Commit, then **show Alan the schematic PDF and wait for approval before layout**.

### Task 7: Placement

**Files:** Modify `radar-synth-c5.kicad_pcb`

- [ ] **Step 1:** Update the board from the schematic. Delete only the copper of removed circuits. Keep the U2, J4 and J5 copper unchanged.
- [ ] **Step 2:** Place parts in this order:
  1. J8 at the XIAO's USB position: y = 85.275 mm, with its mating face 0.3 mm inside the left edge. Flush with the edge, its locating holes would be about
     0.1 mm from J6's pads; 0.3 mm inside gives about 0.4 mm (calculated).
  2. J7 on the bottom edge, y = 99 mm, x about 155 mm.
  3. U3 near x 150, y 84, turned so that pins 42 and 48 face J7 and pins 4 and 5 face the oscillator.
  4. Radio parts in a short line from U3 to J7. Supply capacitors at U3's pins.
  5. U5, U14 and U15 between U3 and U2. U16 and U17 beside U2 pin 5.
  6. Regulators near J8. SW1 and SW2 at the XIAO's button positions. Shield pads around U3 and the radio parts.
- [ ] **Step 3:** Run DRC. Expected: no courtyard overlaps and no hole or edge clearance errors. Check J8 against the enclosure's window and record the gap.
- [ ] **Step 4:** If it does not fit, remove the shield pads, then Y1 and its parts. **If it still does not fit, stop and ask Alan.**
- [ ] **Step 5:** Commit, then show Alan a picture of the placement before routing.

### Task 8: Routing

**Files:** Modify `radar-synth-c5.kicad_pcb` and the net classes in `radar-synth-c5.kicad_pro`

- [ ] **Step 1:** Set net classes: radio nets in `RF` (0.31 mm, 0.25 mm clearance, about 50 ohm); `clk48_*` in a new `CLOCK` class; USB as a 90 ohm pair calculated for this stackup.
- [ ] **Step 2:** Route in this order: radio, clock, USB, supplies, control lines. Radio and clock stay on the top layer, without vias, over unbroken In1 ground.
  Put the ground stubs of C24 and C11 in Figure 8-2 as Espressif asks. Those are Espressif's references, not this board's.
- [ ] **Step 3:** Put at least nine ground vias under U3. Add a via fence beside the radio line. Refill the zones.
- [ ] **Step 4:** Add silkscreen: "Rev 3.0", "RF IN, MAX 0 dBm", "MAY TRANSMIT", "48 MHz" at J3, and "NOT COMMON CLOCK" at Y1.
- [ ] **Step 5:** Run DRC with `--schematic-parity --refill-zones --severity-all`. Expected: 0 errors, 0 unconnected, and no net differences. Compare with Rev 2.0's 71 library and 9 text warnings.
- [ ] **Step 6:** Check by script that U2, J3-J6, H1-H4, the outline and the J4 and J5 traces match Rev 2.0 exactly. Commit: `feat: route the ESP32-C5 board`

### Task 9: Board review and handover

**Files:** Modify `REVIEW.md`; modify `README.md` to list the new folder

- [ ] **Step 1:** Run the kicad-happy PCB, EMC and thermal analysers. Settle each finding.
- [ ] **Step 2:** Export Gerbers to the scratch folder and run `analyze_gerbers.py` on them. They are not an order pack, so do not commit them.
- [ ] **Step 3:** Have a fresh reviewer check the board against the design's Layout, Clock and Radio input sections.
- [ ] **Step 4:** Update `REVIEW.md` with results, risks, part stock and the date, and these items that must be done before ordering: the C5 external clock test
  (50 of 50 cold starts at 0.7 and 1.0 V), and the oscillator and C5 in hand or confirmed in stock. List the enclosure changes: a J7 opening, J8's window and the buttons.
- [ ] **Step 5:** Run all tests, ERC and DRC once more, and commit. Show Alan the board and the open risks.
