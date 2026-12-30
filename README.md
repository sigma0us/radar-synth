# radar-synth
Dual PLL radar transmitter, design for prototyping

## Firmware

`firmware/` runs on MicroPython on the XIAO ESP32-S3 Plus. Copy its files to the board to install it.
The tests run on a computer against a mock of the board:

```bash
uv run pytest
```
