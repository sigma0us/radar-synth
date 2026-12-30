# radar-synth, RF A monitor version

A separate version of the board in `hardware/`, which it does not change. It adds a -30 dB monitor output for
RF A and removes the RF B connector. **Not built or measured yet.**

![Board](board.png)

## Differences from the original

| | Original | This version |
|---|---|---|
| RF A, J4 | SMA output | Unchanged |
| RF A spare leg | 50 ohm load, R6 | 30 dB attenuator, R28 to R34, then U.FL connector J7 |
| RF B positive leg | SMA connector, J5 | 50 ohm load, R35 |
| Silkscreen | Rev 1.0 | Rev 1.0-MON; logo and serial number box moved |

It started from commit `b390144` on `fix/sma-launch`, so it already has the improved J4 launch. The controller
and firmware are the same. Leave RF B off, as the firmware does by default.

## Using the monitor output

Connect J7 to the U.FL input of a separate XIAO **ESP32-C5** running
[esp-sdr](https://github.com/ESPARGOS/esp-sdr), and use manual gain. An ESP32-S3 cannot receive 5.8 GHz.

J7 can be left unconnected: the attenuator is a 50 ohm load by itself.

## Checks

- Every connection is routed, and the netlist differs from the original only as listed above.
- DRC reports 9 `shorting_items` errors. The original has the same 9: outlines drawn on copper in the XIAO
  footprint overlap that footprint's own pads. No other errors.
- ERC reports warnings only, all present in the original.
- The attenuator is estimated at 29 to 30 dB and about 22 dB return loss at 5.8 GHz. This is a simple
  calculation, not a field simulation.

## Before ordering

- Run the bench test in `docs/superpowers/specs/2026-12-30-rfa-monitor-tap-design.md`. If the C5 clips with 30 dB,
  the attenuator needs to change.
- Confirm the part numbers for R28, R30, R32 and R34 (Panasonic ERJ-2RKF95R3X and ERJ-2RKF47R5X) and J7
  (Hirose U.FL-R-SMT-1(10)). They have not been checked with a supplier.
- Fabrication files have not been generated.
- Check that the U.FL plug and cable fit under the enclosure lid. The cable can leave through the old J5 opening.
