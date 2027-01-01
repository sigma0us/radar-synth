# Review of the ESP32-C5 common-clock board

Nothing here has been built or measured.

## Schematic, 2027-01-01

- ERC: no errors or warnings.
- Wiring tests (`uv run pytest tests/hardware`): 23 passed.

### kicad-happy `analyze_schematic.py`

83 findings, of which 64 only describe the circuit. The other 19:

| Finding | Count | Decision |
|---|---|---|
| `rf_en` crosses from 3.3 V to 5 V (VM-001) | 1 | No change. It drives U8's enable pin, which switches near 1.24 V. Same circuit as Rev 2.0 |
| Single-pin nets on the LMX2572 lines (NT-001) | 15 | False. The tool does not follow KiCad buses. KiCad's netlist joins all eight lines, and a test checks each pin |
| CE has no pull-up (PU-001) | 1 | Intended. R14 pulls CE down, so that it cannot power U2 while 3V3_RF is off |
| `usb_vbus` and `vdd_spi` have no source (RS-001) | 2 | `usb_vbus` comes from J8. `vdd_spi` is unused on these chips; its capacitor is not fitted |

### Fresh reviewer

Compared the drawings and netlist with the design, Figure 8-2 and the data sheets. No wrong pin and no swapped net found.

| Finding | Severity | Decision |
|---|---|---|
| Nothing tells the C5 that its clock is 48 MHz | Important, **open** | R55 and R56 added on MTMS, unfitted. See below |
| C53 (1 uF) overloads U12 and U13, limited to 5 mA | Important | Fixed: 1 nF |
| With R37 fitted, the clock drives U2 while its supply is off | Important, test link only | Warning added to the clock sheet |
| R34 lets J6 pin 6 drive U2 while its supply is off | Minor | Warning added |
| Y1's capacitors too large, no series part at XTAL_P | Minor | Fixed: 10 pF, and R57 added (0R) |
| 3V3_CLK has 12.3 uF, above U11's 10 uF limit | Minor | Accepted: 10 uF of it is a 0402 part that loses much of its value at 3.3 V, behind R30. Check the rail for ringing |
| About 22 uF on the USB supply | Minor | C55 cut to 1 uF, leaving 13 uF. Rev 2.0's C43 is unchanged |
| Notes and fields: LCSC claim, C43 and C45, R22 with R24, J3 to J3 | Minor | Fixed |

Not checked by the reviewer: TI's limits for U16 and U17 (no data sheet on disk; the figures in `PARTS.md` were read from TI's web pages),
D1 and D3 forward drop, and live stock.

### Open: 40 or 48 MHz

From Espressif's `efuse_reg.h` for the C5:

- **Normal boot:** the eFuse `XTAL_48M_SEL` decides. Its default, 0, means 40 MHz.
- **Download mode:** the level on MTMS (GPIO2) decides, unless `XTAL_48M_SEL_MODE` is set.

Espressif's module leaves MTMS open in Figure 8-2, and its hardware guide says the firmware supports only 48 MHz. That suggests the
chips are programmed at the factory, but no source read here says so. Before ordering boards, read both eFuses on a bare
ESP32-C5HF4, or get Espressif's answer, and find which MTMS level means 48 MHz in the Technical Reference Manual.
