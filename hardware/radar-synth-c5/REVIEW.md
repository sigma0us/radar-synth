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

## Placement, 2027-01-01 (only the radio line is routed)

Pictures: `placement-rev3.0-top.png` and `placement-rev3.0-bottom.png`. Parts with no 3D model show as bare pads.

- KiCad DRC: no overlaps, clearance, hole or edge errors. The only errors are the 163 connections still to route.
- U2, J3, J4, J6, the mounting holes and the outline are where they were on Rev 2.0. The copper of output A and the loop filter
  matches Rev 2.0. The Vtune test point moved 1.2 mm away from the radio line.
- J8's locating holes clear J6's pads by 0.405 mm. Its face is 0.3 mm inside the board edge.
- U3's clearance is set to 0.16 mm: its pads are 0.2 mm apart, and the RF net class asks for 0.25 mm.

### Radio line to J7

Output B is removed for now, and J7 has its place. C22, C23, R7 and R58 terminate the unused pins at 50 ohms.

| Check | Result |
|---|---|
| Line | 0.31 mm wide on the top layer, no vias, 29 mm from R54 to J7; 38 mm from U3 to J7 at 5 GHz |
| Impedance, by formula | 50 to 52 ohm |
| Line loss at 5.5 GHz, by formula | 1.1 to 1.3 dB, about 0.7 to 0.9 dB more than with J7 on the bottom edge. The diplexer adds 0.5 dB |
| Ground on layer 2 | Unbroken under the line, up to the cut-out at the connector pin that Rev 2.0 already has |
| Ground vias beside the line | 1.0 to 1.44 mm apart, 2.2 mm where two supply tracks pass. 1.34 mm is a twentieth of a wavelength at 5.95 GHz |
| Nearest other circuits | Vtune 4.1 mm, output A 16 mm |
| Crossing below | 3V3_PLL and 3V3_PLL_RF on the back and the 3V3_RF area on layer 3, all below the layer 2 ground |

R28, R29, C3, C4 and C40 to C42 moved to the back. U13 moved on the front, into the space J7 left. The first via spacing cut the 3V3_RF area in two.
Wider spacing and 0.2 mm clearance, in place of 0.3 mm, joined it again.

Not simulated or measured: match, loss, and leakage from U2 into the receiver.

**Enclosure** (from `radar-synth-enclosure.scad`; the data sheet gives J8's height as 3.16 mm):

| Item | Enclosure now | Board now | Result |
|---|---|---|---|
| USB-C centre, along the edge | y 85.10 | y 85.275 | About 1.9 mm clear at each side of the shell |
| USB-C centre, height | 4.15 | about 3.1 | 1 mm lower. The shell top is 3.2 mm below the top of the window |
| Boot hole | 136.7, 79.08 | 138.95, 75.60 | Must move |
| Reset hole | 136.7, 90.94 | 138.95, 94.90 | Must move |
| LED hole | 138.5, 96.80 | 144.30, 97.00 | Must move |
| J7 | J5 opening, y 91.5, "RFB" | Same place | Opening fits. Change the label to "RF IN" |

J8 covers 78.5 to 92.0 mm along the edge, so the buttons cannot sit where the XIAO's were.

**Left out:** shield pads. The parts around U3 and the radio leave no room for a frame.

**Still to do with the routing:** part labels on the silkscreen overlap, and the "NOT COMMON CLOCK" warning is not on the board yet.
The PLL supply labels went with the filters that moved to the back, and need new ones there.
The old 3V3_OSC copper area on layer 3 must be replaced.
