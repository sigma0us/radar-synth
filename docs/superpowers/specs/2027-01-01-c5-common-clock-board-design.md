# Rev 3.0 board: ESP32-C5 and LMX2572 on one 48 MHz clock

Status: approved by Alan, 2027-01-01. Nothing here has been built or measured.

## What and why

Replace the XIAO ESP32-S3 Plus with a bare ESP32-C5, and the 100 MHz reference with one 48 MHz oscillator that clocks
both the C5 and the LMX2572. Everything the processor times is then locked to the synthesizer, with no drift between them.

**Goals**

- One oscillator for both chips, always. No setting or fault may leave them on different clocks unnoticed.
- Phase noise at 5.8 GHz no more than 2 dB worse than a Rev 2.0 board, compared side by side on the same radio.
- Same RF outputs, loop filter, J6 connector, board outline, mounting holes and SMA positions.
- Flash and control over USB-C, as now.
- The C5's 2.4 and 5 GHz radio pins combined onto one new SMA, J7, for use as an RF input.
- J3 can still send the reference out or take one in, as on Rev 2.0.

**Not goals**

- Any wiring from the LMX2572's outputs to the C5's radio (Alan, 2027-01-01). To monitor J4, use a cable and attenuator.
- RF output B (J5), for now (Alan, 2027-01-01, after seeing the placement). C22, C23, R7 and R58 terminate both pins. Firmware keeps it off.
- Joining Wi-Fi, Bluetooth or 802.15.4 networks. The oscillator does not meet the ±10 ppm Espressif asks for.
- Phase SYNC at 5.8 GHz (see "SYNC").
- Firmware and CLI changes. They need their own design; "Software that must follow" lists what this board requires.
- Any change to the Rev 2.0 files or order pack.

**Ends with** a reviewed KiCad project, ready for an order pack. The order pack and the order are a separate step.

## Approaches

| | For | Against |
|---|---|---|
| **A. 48 MHz to both (chosen by Alan, 2027-01-01)** | The only main clock Espressif specifies for the C5. One oscillator, no extra PLL | 5.8 GHz is not a multiple of 48 MHz |
| B. 40 MHz, and a PLL making 48 MHz for the C5 | 5.8 GHz is a multiple of 40 MHz | Another chip, which must run before the C5 can boot |
| C. 40 MHz to both | The original request | Outside the C5 datasheet; may need permanent eFuse changes |

## Block diagram

```
USB-C 5V ──D──┬── 3V3 LDO ─────────── 3V3      C5, LED, reset
J6 5V ──FB─D──┤
              ├── low-noise LDO ───── 3V3_CLK  oscillator, buffer A, J3 squarer   (always on)
              └── LT3045 (rf_en) ──── 3V3_RF   LMX2572, buffer B, SYNC flip-flop  (switched)

48 MHz osc ──0R──┬── buffer A ─┬── attenuator ── DC block ── C5 XTAL_P
J3 ── squarer ─(0R)            ├── buffer B (enable: GPIO24) ─┬── LMX2572 OSCinP
                               │                              └── SYNC flip-flop clock
                               └── 0R ── J3 (reference out)

C5 ANT_5G ── match ──┐
                     ├── diplexer ── match ── J7 SMA (2.4 / 5 GHz in)
C5 ANT_2G ── match ──┘
```

(0R) is not fitted by default.

## Parts

| Function | Part | Notes |
|---|---|---|
| Processor | ESP32-C5HF4 v1.2 first, ESP32-C5NF8R2LA later | See "Processor" |
| Oscillator | Crystek CCHD-575-25-48.000 | 48.000 MHz is a standard frequency. Stock not confirmed |
| Buffers A and B | TI LMK1C1103 (A), LMK1C1102 (B) | 8 fs typical added jitter; inputs may be driven while unpowered |
| J3 squarer | PL133-27, as U7 on Rev 2.0 | Accepts the same J3 signal type as today, at 48 MHz |
| C5 supply | 3.3 V LDO, 1 A, such as TLV75733P | Espressif asks for at least 0.6 A |
| Clock supply | LP5907-3.3 or similar | Load about 60 mA at most |
| RF supply | LT3045, circuit unchanged | Same `rf_en` control and 100k pull-down |
| Reset | Supervision of both 3V3 and 3V3_CLK, with at least 20 ms delay | Two open-drain parts such as TPS3808G33 on one reset line, or one dual part |
| Radio diplexer | 2.4/5 GHz, 50 ohm, 8 pads as in Figure 8-2 | Espressif does not name the part. It must cover 5885 MHz |
| J7 | Edge-launch SMA, same part as J3 and J4 | |
| USB-C | 16-pin receptacle with no legs through the board (see "Layout"), two 5.1k CC resistors, USB ESD array | |

Parts named "such as" are the builder's choice if they meet the stated need.

## Processor

Follow Figure 8-2 of the MINI-1 datasheet v1.4 (the ESP32-C5NF8R2LA), not Figure 8-1 (the ESP32-C5HF4), for supplies and
decoupling. They differ at pin 25, which is left unconnected so that either chip can be fitted.

- **Fit the ESP32-C5HF4 first.** Datasheet v1.5 says the ESP32-C5NF8R2LA is not yet in mass production. JLCPCB lists
  the HF4 v1.2 as C54951939, in stock when searched. It has 4 MB of flash and no PSRAM, which meets MicroPython's minimum.
- **One footprint for both.** Both are 6 x 6 mm with 0.4 mm pitch and the same pin numbers. The LGA pads lie inside the
  area of the QFN leads, and both centre pads span 4.7 mm; on the LGA it is a 3 x 3 grid, all ground. Draw the lands
  for the QFN and window the centre paste 3 x 3. Check against Espressif's land pattern file before layout.
- At least nine ground vias under the centre pad.

### Pins

| Signal | GPIO | | Signal | GPIO |
|---|---|---|---|---|
| LMX SCK | 6 | | `rf_en` | 23 |
| LMX SDI | 7 | | `lmx_clk_en` (buffer B) | 24 |
| LMX CSB | 10 | | LMX CE, 10k pull-down | 25 |
| LMX MUXout | 5 | | Status LED, lit when low | 27 |
| SYNC | 0 | | Boot button, 10k pull-up | 28 |
| RampClk | 1 | | UART TX, 499R | 11 |
| RampDir | 8 | | UART RX | 12 |
| SysRefReq | 9 | | USB D−, D+ | 13, 14 |

- GPIO3, 4 and 26 go to test pads. GPIO2 (MTMS) goes to its own test pad and nothing else: ESP-IDF says it can take part
  in choosing the clock frequency at boot.
- No LMX2572 line uses a pin with a pull-up at reset (4, 12, 27, 28), which could power the chip while its supply is off.
- GPIO7 and 25 are strapping pins. Neither affects a normal boot with the eFuses as shipped.

## Clock

- **Level at XTAL_P.** Espressif gives no limits for an external clock on the C5. Start at about 1 V peak to peak through
  about 20 pF, with XTAL_N open. That follows its advice for other ESP32 chips: more than 0.5 V, and at most 1.1 V on
  the original ESP32. Use a resistive divider so the level can be changed.
- **Fallback crystal.** Leave room for a 48 MHz crystal and its two capacitors at the C5, not fitted. If the external clock
  does not work, the board can still run, but without a common clock. Silkscreen: "NOT COMMON CLOCK".
- **No gating by accident.** Buffer A's enable is tied high. Only buffer B can be switched off, and only the LMX2572
  loses its clock. The self-test needs this to check loss of lock.
- **Start order.** 3V3_CLK rises, the oscillator and buffer A start, then reset is released once both 3V3 and 3V3_CLK have been good for the delay. The
  oscillator's start-up time is not published, so measure it and set the delay to at least three times that.
- **J3, out or in.** As built, J3 sends the 48 MHz out, so that several boards can share it. To take a 48 MHz reference in, move
  0R links: disconnect the output, choose J3 as the source for the whole tree, and cut the oscillator's supply so that it
  cannot add spurs. This is a soldering change, not a firmware setting. Never fit the output and input links together.
- **OSCin.** One series resistor from buffer B to C16, starting at 0R because the buffer's output is already 50 ohm. The
  18R star on Rev 2.0 goes, as it joined two sources. Keep R5 and C17 as unfitted positions, and TP1.

### Duty cycle

The LMX2572 doubler uses both clock edges, and TI says the input must have a 50% duty cycle. It gives no tolerance. The
oscillator and each buffer are specified only as 45 to 55%, so this is not guaranteed. An error moves every second edge (1 ns for
5%) and should appear mainly as a spur 48 MHz from the output, far outside the loop bandwidth. It may also add noise.

- Keep the path short, and add 0R links that can feed the LMX2572 from buffer A directly, without buffer B.
- Measure the duty cycle at TP1, and the spur and noise with the doubler on and off.
- **Way out:** turn the doubler off and set the charge pump gain to 8. The loop stays the same and the 48 MHz error goes, but the PLL noise
  rises by a calculated 2.1 dB at 100 kHz, slightly over the goal.
- **For a later revision:** a 96 MHz oscillator, direct to the LMX2572 and divided by two for the C5, avoids the doubler. It was not
  chosen because 96 MHz is not a standard frequency for this oscillator.

### Expected noise

The LMX2572 doubles 48 MHz to a 96 MHz phase detector. Calculated at 5.8 GHz, in dBc/Hz:

| Offset | PLL, Rev 2.0 (100 MHz) | PLL, Rev 3.0 (96 MHz) | Oscillator, Rev 3.0 |
|---|---|---|---|
| 10 kHz | −107.7 | −107.6 | −118.8 |
| 100 kHz | −114.4 | −114.3 | −123.6 |

The PLL figures come from TI's noise model. The oscillator figures come from Crystek's plot of its 49.152 MHz part, as it
publishes none for 48 MHz, plus 41.6 dB. Buffer, supply and VCO noise are not included.

The loop filter stays. With charge pump gain 4, the calculated bandwidth is 104 to 135 kHz with 48 to 50 degrees of
phase margin, against 108 to 140 kHz and 48 to 50 degrees at 100 MHz. C24 and C26 are not fitted, as on Rev 2.0.

New places to look for spurs: multiples of 48 MHz from the output, and harmonics of 48 MHz and the C5's 240 MHz, such as
5760 and 5808 MHz.

## SYNC

A flip-flop clocked from buffer B re-times SYNC, so its edge has a fixed position against OSCin. R12 and R13 still choose
GPIO or J6 pin 6, now ahead of the flip-flop. TI needs 2.5 ns set-up and 2 ns hold at the OSCin pin. The flip-flop uses the
rising edge; a buffer, 220R and 33 pF after it delay SYNC past the hold time. (Changed 2027-01-01: the falling edge first
proposed failed worst-case timing. See `PARTS.md`.) Every gate's inputs tolerate being driven while unpowered. Include a 0R bypass.

At 5.8 GHz with the doubler on, TI's Figure 170 puts the chip in category 4, which cannot use SYNC reliably. It works at
outputs that are multiples of 96 MHz, such as 5760 MHz. With the doubler off, 5.8 GHz is category 3, where this
flip-flop matters, at a cost of about 2 dB more PLL noise at 100 kHz.

## Power

- USB and J6 each feed the 5 V rail through a Schottky diode, so neither can drive the other. Rev 2.0 had only J6's.
- The LT3045, its filters and the 1.5 ohm supply resistors are unchanged. The oscillator moves from 3V3_RF to 3V3_CLK.
- While 3V3_RF is off, firmware holds every line to the LMX2572, buffer B and the flip-flop low, as `board.py` does now.

## Radio input

Follow the radio half of Figure 8-2 and fit it: ANT_5G and ANT_2G each go through a matching network to the diplexer (5 GHz
to the high port, 2.4 GHz to the low port), and its common port goes through a third matching network to J7. Nothing connects to the LMX2572.

- **Matching values are not known yet.** Each network is a shunt capacitor, series inductor and shunt capacitor. Espressif marks all nine
  values "TBD" because they depend on the board. Start with 0R in series and no shunts, then tune with a network analyser.
  Keep the stubs Espressif asks for at the ground pads of C24 (5 GHz shunt) and C11 (supply, not fitted), and its two unfitted
  positions at the connector.
- **Level.** The C5's typical maximum receive level at 5 GHz is 0 to +5 dBm. The synthesizer can give up to about +9 dBm, so never
  cable J4 straight to J7. Use at least 30 dB. Apply no DC to J7: the reference circuit does not block it.
- **J7 can also transmit.** The chip can send up to 20 dBm, and esp-sdr can transmit during calibration. Silkscreen: "RF IN,
  MAX 0 dBm" and "MAY TRANSMIT". Check what is connected can take it.
- **Shared clock.** The receiver and synthesizer do not drift apart, but the C5 cannot see an error in the clock, as it moves both.
- **Leakage.** The LMX2572 is on the same board and may be at the same frequency. Measure how much reaches the receiver with
  J7 terminated: it limits how weak a signal can be seen.

## Layout

- New project in `hardware/radar-synth-c5/`, using the shared symbol and footprint libraries. Rev 2.0 stays as it is.
- Four layers, 1.6 mm, JLC041611-7628, as Rev 2.0.
- **J7** takes J5's place on the right-hand edge (y = 91.5 mm), so the enclosure opening already exists (changed by Alan, 2027-01-01).
- **Two shielded blocks (Alan, 2027-01-01).** The LMX2572 with its loop filter sits beside J4 under can SH1. The C5, diplexer and
  matching parts sit beside J7 under can SH2. Each can is a soldered custom part on a grounded land, with openings for its clock and RF traces.
- **Radio.** 50 ohm lines on the top layer over unbroken ground, short, with a via fence. Keep them and J7 away from the
  LMX2572, its outputs and the clock traces.
- **If space runs out**, drop the fallback crystal first. Move the LMX2572's RF section only as one rigid piece.
- **USB-C above J6.** J6 is on the bottom, directly under the XIAO's connector. A receptacle with through-board legs would
  hit J6's pads, so use one with surface-mount shell tabs only. If none is strong enough, stop and ask before moving J6,
  because both share one enclosure window.
- Keep J3, J4, J6, mounting holes and outline where they are. Keep the layout within the U2 block as on Rev 2.0.
- USB-C and the two buttons go where the XIAO's were, to suit the enclosure. Check the connector's height against the
  enclosure's window, as the XIAO's sat higher.
- C5 bottom right, LMX2572 top right, oscillator and buffers top left. Unbroken ground under all clock traces.
- Oscillator, buffers and XTAL_P on one layer, without vias. USB as a 90 ohm pair.

## Software that must follow

- New `board.py` for these pins, and a 48 MHz reference with the doubler on.
- The CLI assumes 100 MHz in `synth/chirp.py`, `analysis/measure.py` and `view/frames.py`. Both boards must keep working.
- The CLI finds boards by the S3's USB ID. The C5's will differ, and its reset behaviour over USB needs checking.
- The self-test must not expect an Si570.
- Using J7 needs firmware that returns raw receiver samples. esp-sdr does this on a C5, but would have to be combined with
  control of the LMX2572 on the same chip. It is GPL-licensed, and a capture is at most 16,380 samples. Until
  then the board works as a synthesizer and J7 does nothing.

## Checks

**Before ordering boards**

1. On a C5 development board, remove the crystal and drive XTAL_P with 48 MHz. Pass: 50 of 50 cold starts boot and
   connect over USB, at both 0.7 and 1.0 V peak to peak. This sets the attenuator. Then try 1.2 V as a margin test only, as it is above
   the limit for the original ESP32 and could damage the board. This needs Alan's bench. The schematic and layout can go ahead
   meanwhile, but **if it fails, do not order**: return to approach B.
2. ERC and DRC without errors, and the kicad-happy review used for Rev 2.0.
3. Oscillator and processor in hand or confirmed in stock.
4. Confirm that a bare ESP32-C5HF4 starts at 48 MHz, not 40 MHz: see "Open: 40 or 48 MHz" in `REVIEW.md`. (Added 2027-01-01.)

**On the first board**

1. Rails, start order and oscillator start-up time, before connecting anything to J7.
2. A square wave from a C5 timer, viewed against TP1 on an oscilloscope, does not drift over 10 minutes.
3. `measure` passes at 5.8 GHz and a 10 MHz chirp passes. Phase noise is no more than 2 dB worse than a Rev 2.0 board on the same
   radio. The radio adds its own noise, which can hide a difference; a real figure needs a phase noise analyser.
4. Duty cycle at TP1, and the spur 48 MHz from the output, with the doubler on and off.
5. J7: tune the match, aiming for at least 10 dB return loss at 2400 to 2484 and 5180 to 5885 MHz. With receiver firmware, a 5.8 GHz
   tone through 40 dB is found, and measure the leakage with J7 terminated.
6. With `rf_en` low, 3V3_RF falls below 0.3 V with the clock still running.

## Left to the builder

Passive values not given here, exact parts where "such as" is used, reference designators, and placement within the limits above.
