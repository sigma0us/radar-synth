"""Pin definitions for the radar-synth board (XIAO ESP32-S3 Plus).

GPIO numbers match the nets in hardware/radar-synth.kicad_sch. Importing this module puts every
control pin in a safe state: synthesizer disabled and on-board reference off.
"""

import time

from machine import I2C, SPI, Pin

# Status LED, lit when low.
LED_HEARTBEAT = Pin(1, Pin.OUT)

# LMX2572
LMX2572_CE = Pin(3, Pin.OUT, value=0)
LMX2572_CSB = Pin(5, Pin.OUT, value=1)
LMX2572_SCK = Pin(10, Pin.OUT, value=1)  # Idles high: SPI mode 3.
LMX2572_SDO = Pin(42, Pin.IN)  # MUXout: register readback or lock detect.
LMX2572_SDI = Pin(6, Pin.OUT, value=0)
LMX2572_SYNC = Pin(39, Pin.OUT, value=0)
LMX2572_RAMPCLK = Pin(4, Pin.OUT, value=0)
LMX2572_RAMPDIR = Pin(40, Pin.OUT, value=0)
LMX2572_SYSREFFREQ = Pin(41, Pin.OUT, value=0)

# UART0 on J6. No mode is given, so the pins stay as the UART peripheral left them.
UART0_TX = Pin(43)
UART0_RX = Pin(44)

# Reference clock. REF_CLK_EN is the Si570 OE pin, active high on the fitted 570CAC000121DG.
# REF_CLK_SEL high selects the Si570 and low selects the external input on J3.
REF_CLK_EN = Pin(7, Pin.OUT, value=0)
REF_CLK_SEL = Pin(8, Pin.OUT, value=1)
REF_CLK_HZ = 100_000_000
REF_CLK_STARTUP_MS = 10

I2C_SCL = Pin(11)
I2C_SDA = Pin(12)
I2C_FREQ_HZ = 400_000
SPI_BAUD_HZ = 20_000_000


def enable_internal_reference() -> None:
    """Turn on the 100 MHz Si570, route it to the synthesizer, and wait until it is stable."""
    REF_CLK_SEL.value(1)
    REF_CLK_EN.value(1)
    time.sleep_ms(REF_CLK_STARTUP_MS)


def create_default_i2c() -> I2C:
    """Create the I2C bus that carries the Si570."""
    return I2C(0, scl=I2C_SCL, sda=I2C_SDA, freq=I2C_FREQ_HZ)


def create_lmx2572_spi() -> SPI:
    """Create the SPI bus for the LMX2572."""
    return SPI(
        1,
        baudrate=SPI_BAUD_HZ,
        polarity=1,
        phase=1,
        sck=LMX2572_SCK,
        mosi=LMX2572_SDI,
        miso=LMX2572_SDO,
    )
