"""Start the synthesizer at 5.8 GHz on output A, using the on-board 100 MHz reference.

Afterwards the board's prompt offers ``rf_off()`` and ``rf_on()``.
"""

import board as pins
from lmx2572 import LMX2572
from machine import Timer

OUTPUT_FREQ_HZ = 5_800_000_000
HEARTBEAT_PERIOD_MS = 250


def heartbeat_callback(_timer: Timer) -> None:
    """Toggle the status LED."""
    pins.LED_HEARTBEAT.value(not pins.LED_HEARTBEAT.value())


def start_synthesizer() -> LMX2572:
    """Bring up the reference, then tune the PLL and report whether it locked."""
    pins.enable_internal_reference()
    synth = LMX2572(
        spi=pins.create_lmx2572_spi(),
        cs=pins.LMX2572_CSB,
        en=pins.LMX2572_CE,
        lock_pin=pins.LMX2572_SDO,
        ref_freq=pins.REF_CLK_HZ,
    )
    synth.enable()
    if synth.setup(port="A", freq=OUTPUT_FREQ_HZ):
        print(f"LMX2572 locked at {OUTPUT_FREQ_HZ} Hz")  # noqa: T201
    else:
        print("LMX2572 NOT locked: check the 100 MHz reference at TP1. RF is off.")  # noqa: T201
    return synth


def rf_off() -> None:
    """Stop the RF output and the reference, and cut their power on boards that can."""
    if pll.is_enabled:
        pll.set_output(enable_a=False, enable_b=False)
        pll.disable()
        pll.spi.deinit()
    pins.turn_off_rf_supply()


def rf_on() -> bool:
    """Start again as at power-up, or do nothing if RF is already on.

    Returns:
        True if the PLL is locked. If it is not, the output is off.
    """
    if pll.is_enabled:
        return pll.is_locked()
    pins.enable_internal_reference()
    pll.spi = pins.create_lmx2572_spi()
    pll.enable()
    return pll.setup(port="A", freq=OUTPUT_FREQ_HZ)


if __name__ == "__main__":
    heartbeat_timer = Timer(0)
    heartbeat_timer.init(
        period=HEARTBEAT_PERIOD_MS, mode=Timer.PERIODIC, callback=heartbeat_callback
    )
    pll = start_synthesizer()
