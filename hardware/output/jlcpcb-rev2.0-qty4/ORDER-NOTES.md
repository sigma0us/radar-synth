# Order notes: radar-synth Rev 2.0, 4 assembled modules, JLCPCB

## Before the assembly order

1. **Get U5, Crystek `CCHD-575-50-100.000` (DigiKey 744-1454-ND), into JLCPCB's parts stock first.** JLCPCB does not
   stock it. Use Global Sourcing, or buy it and consign it. DigiKey showed 357 at $31.67 on 2026-12-31. Get 5 or more:
   four boards plus a spare. The part number must end in `100.000`; `22.5792` and `24.576` parts look the same and will not work.
   In the BOM upload, U5 has no LCSC number: match it by hand to your sourced part.
2. Check stock again for U6/U7 `PL133-27GC-R` (C626276). There were 35, and four boards use 8.

## Files

| File | Use |
|---|---|
| `radar-synth-gerbers.zip` | PCB upload |
| `radar-synth-bom-jlcpcb.csv` | BOM upload: 31 lines, 83 parts per board |
| `radar-synth-cpl-jlcpcb.csv` | Placement upload |
| `placement-check.png` | Compare with JLCPCB's placement preview |
| `assembly-top.pdf`, `assembly-bottom.pdf` | Reference drawings |

## PCB options

| Option | Choose |
|---|---|
| Size, layers | 50 x 56 mm, 4 layers |
| Quantity | 5 |
| Thickness | 1.6 mm (the SMA connectors need it) |
| Finish | ENIG |
| Outer / inner copper | 1 oz / 1 oz |
| Impedance control | Yes, stackup **JLC041611-7628** |
| Via covering | Tented |
| Mask / silkscreen | Green / white |
| Confirm production file | Yes |

The stackup name comes from a third-party copy of JLCPCB's data. Check that the form shows a 1.03 mm core and one
7628 sheet (about 0.2 mm) on each side.

## Assembly options

| Option | Choose |
|---|---|
| Type | **Standard**, both sides. U3 and the SMA connectors are Standard only |
| Quantity | 4. If the form does not offer 4, choose 5 |
| Confirm parts placement | **Yes** |
| Do not fit | C17, C24, C26, R5, R13 (already left out of the BOM and placement file) |

Paste this into the PCBA remark:

> Board is smaller than 70 x 70 mm: please add process rails on the TOP and BOTTOM edges only. SMA connectors J3 (left)
> and J4, J5 (right), and the USB-C of U3 (left), overhang the board edge. Keep the left and right edges clear.
> Please confirm polarity and orientation of U1-U8, D1, D2, J3-J6 with us before production.

## Placement preview

Compare every part in `placement-check.png`. Rotations were worked out from JLCPCB's library footprints but have not been
seen in its preview. If the preview differs, trust the pin 1 positions in the picture and rotate the part there.
Look hardest at the bottom-side parts U1, U8 and J6, and at U3, which was moved 0.5 mm to suit the library part's centre.
FB1 has no library drawing to check; it has no polarity.
U5's rotation was not checked against a library part, because JLCPCB has none. Its dot (pad 1) goes at the lower left,
seen from above, as marked in `placement-check.png`. It uses the four corner pads only.
