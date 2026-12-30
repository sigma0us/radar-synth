"""Pin definitions for the radar-synth board (XIAO ESP32-S3 Plus).

GPIO numbers match the nets in hardware/radar-synth.kicad_sch. Importing this module puts every
control pin in a safe state: RF supply off, synthesizer disabled and on-board reference off.

The LT3045 that GPIO13 switches powers the synthesizer and the reference. While it is off, every
line to those chips has to stay low, or the pin would power the chip. Older boards have nothing on
GPIO13 and their RF supply is always on, so the same steps work there.
"""

import time

from machine import I2C, SPI, Pin

# Status LED, lit when low.
LED_HEARTBEAT = Pin(1, Pin.OUT)

# RF supply. It is within 1% after 5 time constants of the LT3045's 33k and 1 uF, about 170 ms.
RF_SUPPLY_EN = Pin(13, Pin.OUT, value=0)
RF_SUPPLY_STARTUP_MS = 200

# LMX2572
LMX2572_CE = Pin(3, Pin.OUT, value=0)
LMX2572_CSB = Pin(5, Pin.OUT, value=0)  # Idles high once the RF supply is on.
LMX2572_SCK = Pin(10, Pin.OUT, value=0)  # Idles high once SPI has started: mode 3.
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
REF_CLK_SEL = Pin(8, Pin.OUT, value=0)
REF_CLK_HZ = 100_000_000
REF_CLK_STARTUP_MS = 10

I2C_SCL = Pin(11)
I2C_SDA = Pin(12)
I2C_FREQ_HZ = 400_000
SPI_BAUD_HZ = 20_000_000

RF_CONTROL_PINS = (
    LMX2572_CE,  # First, so that the output stops before anything else changes.
    LMX2572_CSB,
    LMX2572_SCK,
    LMX2572_SDI,
    LMX2572_SYNC,
    LMX2572_RAMPCLK,
    LMX2572_RAMPDIR,
    LMX2572_SYSREFFREQ,
    REF_CLK_EN,
    REF_CLK_SEL,
)


def turn_on_rf_supply() -> None:
    """Power the synthesizer and the reference, unless they are already on.

    Call this before using an external reference on J3 too.
    """
    if RF_SUPPLY_EN.value():
        return
    RF_SUPPLY_EN.value(1)
    time.sleep_ms(RF_SUPPLY_STARTUP_MS)
    LMX2572_CSB.value(1)


def turn_off_rf_supply() -> None:
    """Disable the synthesizer and the reference, then cut their power.

    Stop the SPI bus first: while it is running, it drives its own pins.
    """
    for pin in RF_CONTROL_PINS:
        pin.init(Pin.OUT, value=0)
    RF_SUPPLY_EN.value(0)


def enable_internal_reference() -> None:
    """Turn on the 100 MHz Si570, route it to the synthesizer, and wait until it is stable.

    This turns the RF supply on if necessary.
    """
    turn_on_rf_supply()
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
