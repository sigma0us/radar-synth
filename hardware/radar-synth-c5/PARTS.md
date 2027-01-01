# Parts for the ESP32-C5 common-clock board

Checked 2027-01-01 against data sheets. Stock is LCSC's live figure that day and will change.

| Ref | Part | LCSC | Stock | Facts that matter |
|---|---|---|---|---|
| U3 | ESP32-C5HF4-V1.2, QFN48 6 x 6 | C54951939 | 889 | One land pattern suits this and the ESP32-C5NF8R2LA (see below) |
| U5 | Crystek CCHD-575-25-48.000 | none | **no seller found** | A standard frequency. Alan to ask for price, lead time and minimum order |
| U7 | PL133-27GC-R | C626276 | 35 | Input 1 to 150 MHz, 0.8 V minimum amplitude, internally AC-coupled. 0 to 70 C |
| U8 | LT3045EDD | as Rev 2.0 | | Unchanged |
| U10 | TLV75733PDBVR, SOT-23-5 | C485517 | 15,751 | 1 A. About 100 C/W: near 85 C rise at 0.5 A from 5 V, so 0.5 A is for peaks only |
| U11 | LP5907MFX-3.3/NOPB, SOT-23-5 | C80670 | 26,489 | 250 mA, 1 uF in and out |
| U12, U13 | TPS3808G33DBVR, SOT-23-6 | C43698 | 26,756 | Trips at 3.07 V, open drain. CT to VDD through 40k to 200k gives 180 to 420 ms. Manual reset has its own 90k pull-up |
| U14 | LMK1C1103PWR, TSSOP-8 | C2873274 | 224 | Pins: 1 in, 2 enable, 3 Y0, 4 GND, 5 Y2, 6 VDD, 7 NC, 8 Y1. Input may be driven while unpowered |
| U15 | LMK1C1102PWR, TSSOP-8 | C2859546 | 8,706 | As U14, without Y2 |
| U16 | SN74AUP1G79DCKR, SC-70-5 | C206015 | 1,255 | Pins: 1 D, 2 CLK, 3 GND, 4 Q, 5 VCC. Inputs may be driven while unpowered |
| U17 | SN74AUP1G34DCKR, SC-70-5 | C2675656 | as U1 | Already used as U1. Inputs may be driven while unpowered |
| U18 | USBLC6-2SC6, SOT-23-6 | C2687116 | 142,823 | |
| U19 | Mini-Circuits DPGE-252-492R+, 0805 | C6807623 | **0** | 2400-2500 and 4900-5950 MHz, 0.5 dB loss. Pins: 2 common, 4 high, 6 low, 1/3/5 GND. Buy from Mini-Circuits or a distributor |
| J3, J4, J7 | Samtec SMA-J-P-H-ST-EM1 | C5199907 | 1,021 | |
| J8 | GCT USB4110-GF-A | C5143397 | 14,741 | Surface-mount shell tabs, two 0.65 mm locating holes |
| SH1, SH2 | Custom cans, 16.6 x 20.5 mm and 22.9 x 13.0 mm outside | none | **to be made** | No stock size found. Land 0.9 mm wide. Notch the wall at each opening. Solder by hand |

## C5 land pattern

Espressif's `ESP32-C5.asc`: 48 pads, 0.6 x 0.2 mm, centred 2.95 mm from the middle, 0.4 mm pitch. The centre is nine 1.3 mm squares
at 1.7 mm pitch, 4.7 mm overall. The pads run from 2.65 to 3.25 mm, which covers the QFN leads (2.65 to 3.00 mm) and the LGA lands (2.65 to about 2.93 mm).

## SYNC timing

The falling-edge circuit first planned fails at worst case: inverter 3.9 ns plus flip-flop 4.0 ns is 7.9 ns, against 6.8 ns allowed.
U16 therefore uses the **rising** edge, and U17 (a buffer), then 220R and 33 pF, delay its output past the hold time.

| At U2, -40 to 85 C, 3.0 to 3.45 V | Needed | Worst case |
|---|---|---|
| Hold after the clock edge | 2.0 ns | 2.4 ns |
| Set-up before the next edge | 2.5 ns | 6.4 ns |

Calculated from TI's limits for both gates, U2's 0.4 V and 1.4 V input levels, 5 % capacitor and 1 % resistor tolerance, and 3 to 6 pF of stray capacitance. For SYNC's rising edge only.
