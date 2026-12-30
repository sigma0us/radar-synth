# radar-synth
Dual PLL radar transmitter, design for prototyping

| Folder | Holds |
|---|---|
| `hardware/` | KiCad design, enclosure and fabrication files |
| `firmware/` | MicroPython for the board |
| `cli/` | the `radar-synth` command: control the board, watch its spectrum, measure its output |
| `docs/` | the guide to using it, and design notes |
| `tests/` | firmware tests |

## Command line

```bash
brew install pixi
./radar-synth synth status
./radar-synth view start --atten 40
```

**Fit 40 dB of attenuation before connecting a radio.** See [Using radar-synth](docs/using-radar-synth.md)
to get started, and [cli/README.md](cli/README.md) for the details.

## Firmware

`firmware/` runs on MicroPython on the XIAO ESP32-S3 Plus. Copy its files to the board to install it.
The tests run on a computer against a mock of the board:

```bash
uv run pytest
```

The same firmware runs on boards with and without the switched RF supply (U8, on GPIO13). It turns
RF on at start-up. At the board's prompt:

- `rf_off()` stops the RF output and the reference, and cuts their power on boards that have U8.
- `rf_on()` starts them again as at power-up: 5.8 GHz on output A.

A board with U8 needs this firmware. Earlier versions leave its RF section without power.
