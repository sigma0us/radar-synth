import sys
import time

import pytest
from fake_board import (
    PIN_CE,
    PIN_CSB,
    PIN_MUXOUT,
    PIN_REF_EN,
    PIN_REF_SEL,
    PIN_RF_SUPPLY,
    RF_SUPPLY_STARTUP_MS,
    SI570_STARTUP_MS,
    FakeBoard,
)


@pytest.fixture(params=[False, True], ids=["older_board", "switched_supply"])
def board(monkeypatch, request):
    """Each kind of board, with ``machine`` and MicroPython's ``time`` functions replaced."""
    fake = FakeBoard(switched_supply=request.param)
    monkeypatch.setitem(sys.modules, "machine", fake.machine)
    for name in ("sleep_ms", "sleep", "ticks_ms", "ticks_diff"):
        monkeypatch.setattr(time, name, getattr(fake.clock, name), raising=False)
    for module in ("board", "si570", "lmx2572"):
        monkeypatch.delitem(sys.modules, module, raising=False)
    return fake


@pytest.fixture
def pll(board):
    """An enabled driver with a running 100 MHz reference, before setup()."""
    from lmx2572 import LMX2572  # noqa: PLC0415 - needs the fake machine module first

    board.drive(PIN_RF_SUPPLY, 1)
    board.clock.sleep_ms(RF_SUPPLY_STARTUP_MS)
    board.drive(PIN_REF_EN, 1)
    board.drive(PIN_REF_SEL, 1)
    board.clock.sleep_ms(SI570_STARTUP_MS)
    pin = board.machine.Pin
    driver = LMX2572(
        spi=board.machine.SPI(),
        cs=pin(PIN_CSB, pin.OUT, value=1),
        en=pin(PIN_CE, pin.OUT, value=0),
        lock_pin=pin(PIN_MUXOUT, pin.IN),
        ref_freq=100_000_000,
    )
    driver.enable()
    return driver


@pytest.fixture
def running(pll):
    """A driver that has completed setup() at the default frequency."""
    pll.setup()
    return pll
