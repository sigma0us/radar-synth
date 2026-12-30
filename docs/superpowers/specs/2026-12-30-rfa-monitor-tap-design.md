# RF A monitor tap

Status: the board change is drawn as a separate KiCad project in `hardware-rfa-monitor/`. The bench test, the
`monitor` command and the hardware itself have not been started. Nothing has been measured.

## Intent

Watch the synthesizer's RF A output with a Seeed XIAO running [esp-sdr](https://github.com/ESPARGOS/esp-sdr),
without giving up J4. RF B is no longer needed as an output, so the tap replaces J5.

**Goals**

- Confirm that RF A is present, at the commanded frequency, and at a steady relative level.
- Leave J4 usable at full power while monitoring.
- Prove the idea on the bench before ordering a board.

**Not goals**

- Receiving radar echoes.
- Calibrated power, phase noise or slow drift. synthscope with the Pluto stays the tool for those.
- Putting the receiver on the board, or replacing the S3 that controls the synthesizer.

## Constraints

- The receiver must be an **ESP32-C5**. esp-sdr's S3 tests received nothing at 2.85 GHz or above; its C5
  tests received tones from 5.18 to 5.8 GHz.
- The C5 datasheet gives a typical maximum receive level of 0 to +5 dBm at 5 GHz. synthscope allows for up to
  +9.3 dBm from the synthesizer, so attenuation is required.
- esp-sdr can transmit during calibration. The attenuation also protects the synthesizer from that.
- A C5 capture is at most 16,380 samples: 4.1 ms at 4 MS/s. `synthscope check` uses 2-second captures.
- The C5 tunes in whole MHz, and its gain setting is an index, not dB.
- The existing design in `hardware/` must not change. The new version is its own project, started from
  `fix/sma-launch` so that it includes the J4 launch fix, which is not yet in `main`.

## Approaches

| Approach | Trade-off |
|---|---|
| **RF A's spare leg, through an attenuator (chosen)** | Takes nothing from J4. Needs a board change. |
| Resistive tap on the J4 line | About 0.4 dB loss at −20 dB coupling (ideal), and disturbs the matched line. |
| RF B at the same frequency | No board change, but monitors a different output buffer. |

RF A is differential. `RFOUTAM` feeds J4. `RFOUTAP` goes through C20 into R6, a 50 ohm load. The tap replaces
R6 with an attenuator that is itself a 50 ohm load, whether or not a cable is fitted.

## Phase 1: bench test

No changes to the synthesizer board or its firmware.

```
S3 (MicroPython) -> LMX2572 -> J4 -> 30 dB + 10 dB -> SMA to U.FL -> XIAO ESP32-C5 (esp-sdr) -> USB -> host
```

RF B stays off. The C5 is a separate module running unmodified esp-sdr.

**Software:** a new `synthscope monitor` command that talks to the C5 over USB serial.

- Written from esp-sdr's published serial protocol, with none of its GPL code copied.
- Uses manual gain. esp-sdr's documentation says its automatic gain clips on strong continuous signals.
- Captures at 20 MS/s with the receiver tuned 3 MHz away, so its own DC leakage is not mistaken for the signal.
- Reports carrier present, frequency error, relative level and clipping. It does not report drift or close-in
  noise, which such short captures cannot support.
- Refuses to run unless at least 30 dB of attenuation is stated, as the other radios do with their own limits.
- Has host-side tests against a simulated serial port.

**Pass criteria**

| Test | Pass |
|---|---|
| Steps at 5.79, 5.80 and 5.81 GHz | Carrier found at each; one ppm error explains all three |
| Frequency error | Within 81.5 ppm (61.5 for the Si570, 20 assumed for the C5) |
| Receiver retuned by 1 MHz | The signal stays put |
| RF A turned off | The carrier disappears |
| Ten repeat captures | Level spread at most 1 dB |
| Cable replaced by a 50 ohm load at the C5 | Level falls at least 20 dB |
| 40 dB, then 30 dB attenuation | No clipping at a usable manual gain |

The 50 ohm load test shows how much signal reaches the C5 through the air rather than the cable. If it fails,
the C5 needs a shield or more distance before Phase 2.

**Gate:** the Phase 2 board is ordered only if every test passes. The 30 dB result confirms the on-board attenuator value;
if 30 dB clips, a fourth 10 dB section is added.

Boards built from the original layout have the unfixed launch at J4, simulated at 3.65 dB loss at 5.8 GHz. The
level seen on the bench will therefore be lower than the tap will give.

## Phase 2: board change

**Add**

- Three 10 dB pi sections (30 dB) in place of R6: series 71.5 ohm (3), end shunts 95.3 ohm (2), shared middle
  shunts 47.5 ohm (2). All 0402, 1 %.
- A Hirose U.FL-R-SMT-1 connector after the attenuator, labelled `RFA MON -30 dB`.
- A 49.9 ohm load on RF B's positive leg after C23, where J5 was.

**Remove:** R6, J5 and the J5 trace.

**Keep:** C20, C22, C23, R7, and the J4 path exactly as it is. RF B stays powered down in firmware.

Three small sections are used rather than one 30 dB section because stray capacitance across the resistors
spoils a large step. Estimated at 5.8 GHz with 0.03 to 0.06 pF of stray capacitance:

| Attenuator | Attenuation | Return loss |
|---|---|---|
| 3 x 10 dB, shared middle shunts | 29.1 to 29.8 dB | about 22 dB |
| 1 x 30 dB | 22.9 to 27.0 dB | 17 to 19 dB |

This is a simple lumped estimate, not a field simulation.

**Placement:** the connector goes north of U2, not at J5's position. The spare leg leaves U2 on the inner side
of the J4 trace, so reaching J5 would mean crossing that trace. The area around x 170 to 174, y 64 to 72 mm has
no top-layer tracks. It does hold a ground via and silkscreen (revision text and serial number box) that must move.
The 50 ohm line keeps solid ground on In1 beneath it and stays inside J4's via fence.

**Enclosure:** J5's opening becomes the exit for the U.FL cable. The lid needs checking for cable height.

**Checks before ordering:** no ERC or DRC errors beyond those in the original, J4 path unchanged against
`fix/sma-launch`, and fabrication files generated. On the first board, repeat the Phase 1 tests at the U.FL connector and confirm that J4's level does
not change by more than 0.5 dB when the monitor cable is connected or removed.

## Left to the builder

- Exact part numbers, trace geometry and silkscreen layout.
- Internal structure of the `monitor` command.
- Whether `monitor` also saves captures.

## Assumptions to correct

- The C5 stays outside the enclosure, connected by cable.
- Monitoring is run on demand from a computer, not continuously by the board itself.
- The C5's crystal is within 20 ppm. This has not been checked in Seeed's documentation.
- RF A stays between 5.18 and 5.8 GHz, the range esp-sdr tested.
