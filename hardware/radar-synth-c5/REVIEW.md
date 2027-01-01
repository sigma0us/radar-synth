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

## Placement, 2027-01-01, second version (not routed)

Pictures: `placement-rev3.0-top.png` and `placement-rev3.0-bottom.png`. Parts with no 3D model show as bare pads.

- KiCad DRC: no overlaps, clearance, hole or edge errors. The only errors are the 188 connections still to route.
- J3, J4, J6, J7, J8, the mounting holes and the outline did not move.
- The U2 block moved as one piece by +3.6, -10.0 mm, with its close-in copper and both PLL supply areas. Its loop filter is as on Rev 2.0.
- The C5 block turned a quarter turn beside J7. Its radio pins face J7.
- J8's locating holes clear J6's pads by 0.405 mm. Its face is 0.3 mm inside the board edge.
- U3's clearance is set to 0.16 mm: its pads are 0.2 mm apart, and the RF net class asks for 0.25 mm.

| | First version | Now |
|---|---|---|
| Output A, C21 to the J4 pin | 16 mm routed | about 5 mm |
| 5 GHz path, U3 to J7 | 38 mm routed | about 15 mm |
| Its line loss at 5.5 GHz, by formula | 1.1 to 1.3 dB | 0.4 to 0.5 dB |
| 48 MHz trace to the C5 | about 20 mm | about 35 mm |
| USB data to the C5 | about 2 mm | about 20 mm |

| Can | Outside | Openings on the top layer | Inside |
|---|---|---|---|
| SH1 | 16.6 x 20.5 mm | RF output A, clock | U2, loop filter, output terminations, Vtune test point (reach it from the back) |
| SH2 | 22.9 x 13.0 mm | Radio line, clock | U3, its front-side capacitors, U19, all matching parts |

The crystal Y1 (not fitted), the PLL supply filters and R14 are on the back. So are the board title, serial box and logo.
Output B is removed for now: C22, C23, R7 and R58 terminate its pins at 50 ohms.

Not simulated or measured: match, loss, and how much the cans reduce leakage from U2 into the receiver.

**To route again:** the radio line, output A to J4, ground vias beside both, and the supply areas on layer 3. The 3V3_RF area must reach the PLL
filters, and ground vias placed too close together can cut it in two.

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

**Still to do with the routing:** part labels on the silkscreen overlap, and the "NOT COMMON CLOCK" warning is not on the board yet.
The PLL supply labels went with the filters that moved to the back, and need new ones there.
The old 3V3_OSC copper area on layer 3 must be replaced.
