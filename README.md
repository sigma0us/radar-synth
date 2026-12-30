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
