# Design review: radar-synth Rev 2.0

2026-12-31, board at commit 359b449 plus the U5 change below. Method: kicad-happy schematic, PCB, EMC, thermal and Gerber analysers, KiCad 10.0.5
ERC and DRC, the LMX2572 data sheet, and JLCPCB/LCSC part data.

**Result: no fault found that needs a board change. The earlier placement file had wrong rotations; this pack corrects them.**

## Fixed in this pack

The placement file in `lmx2572evm-bom-01.zip` should not be used. Eight parts did not line up with JLCPCB's library parts:

| Part | Old | New |
|---|---|---|
| U1 | 0 | 90 |
| U3 (XIAO) | 180 | 90, and X moved from 145.620 to 145.112 |
| U6, U7 | 90 | 180 |
| J3 | 180 | 90 |
| J4, J5 | 0 | 270 |
| J6 | 270 | 90, and X moved from 138.150 to 138.400 |

## U5 changed to a Crystek CCHD-575

U5 is now `CCHD-575-50-100.000` in place of the Si570. Its four pads sit on U5 pads 1, 3, 4 and 6 with the right nets.
Copper, mask, silkscreen and drills are unchanged; only the solder paste on pads 2, 5, 7 and 8 was removed.

- It has no enable pin. It runs whenever 3V3_RF is on, also with an external reference on J3, which could add a spur.
- `ref_clk_en` and the I2C bus no longer do anything. The firmware still works, but any test that expects the Si570 to
  answer on I2C will fail on these boards.
- Rated 0 to 70 C, 50 ppm. The Si570 was rated -40 to 85 C.
- At its largest tolerance the body comes within 0.23 mm of C33's pads (0.67 mm nominal). It is 2.5 mm tall at most; the
  enclosure clears 5.75 mm.
- Its data sheet gives no start-up time that was found. The firmware waits 10 ms after the supply is up.
- Phase noise has not been measured on this board.

## Checks

| Check | Result |
|---|---|
| ERC | 0 errors, 9 library warnings |
| DRC, zones refilled | 0 errors, 0 unconnected, 71 library warnings |
| Schematic against board | No net differences. 9 text-field warnings |
| Gerbers | All 11 layers and both drill files present and aligned. Copper matches the committed set within 1 nm. Only the top paste layer differs from the Si570 version |
| BOM | Same 83 parts, values and LCSC numbers as the schematic |
| Placement | 81 of 83 parts compared with JLCPCB library pads. FB1 has no drawing and U5 is not a library part |
| Firmware pins | `firmware/board.py` matches the U3 nets |
| 3V3_RF | 100 uA x 33k = 3.30 V. About 3.1 V or more at U2 after 1.5 ohm, against 3.0 V minimum |
| RF trace, 0.31 mm | About 50 ohm on the board's stackup, about 53 ohm on JLCPCB's figures (calculated) |

## Risks to accept or watch

1. **First build of several changes.** The LT3045 supply, the XIAO surface-mount pads, the SMA launch and the 1.5 ohm
   filters have not been built or measured. All four modules carry them.
2. **C20-C23** are ordinary 10 nF capacitors in the RF outputs. Commit 87074aa estimates 0.3-0.5 dB loss at 6.4 GHz.
3. **U6 and U7** are rated 0 to 70 C. The `PL133-27GI-R` version is the -40 to 85 C option.
4. **U8's ground pad** has six open 0.3 mm vias that can draw solder. Filled and capped vias would avoid it, at extra cost.
5. **Control lines SCK and MUXout** cross the split between the 3V3_RF and ground areas on In2. Low speed; not a blocker.
6. **Test points:** only the reference clock and Vtune have one.

## Analyser results set aside

- The release gate reports FAIL for 88 schematic nets against 78 on the board. It splits nets at sheet boundaries.
  KiCad's netlist agrees with the board on every pad.
- "No fiducials": JLCPCB adds them on the rails.
- "Courtyard overhangs board edge": J3, J4 and J5 are edge-mount connectors.
- The EMC score of 16/100 is a rule-of-thumb screen, not a compliance result.

## Not checked

SPICE simulation, thermal rise, a real XIAO module on its pads, and JLCPCB's own preview and design check.
