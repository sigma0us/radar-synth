import importlib.util
import os
import signal
import sys
import time
import types

import pytest
from fake_espsdr import PIN_CE, PIN_REF_EN, REPO, FakeEspSdr

from synthscope import onboard_synth
from synthscope.espsdr import EspSdr
from synthscope.onboard_synth import OnboardSynth
from synthscope.radio import RadioError

F0 = 2_453_000_000


@pytest.fixture
def device():
    return FakeEspSdr()


def running(device, output=True):
    synth = OnboardSynth(EspSdr(device))
    synth.__enter__()
    synth.start(F0, power=10)
    synth.set_output(output)
    return synth


def is_safe(device):
    return device.pins[PIN_CE] == "0" and device.pins[PIN_REF_EN] == "0"


def load_firmware_board(monkeypatch):
    """Import firmware/board.py with a machine module that records how it sets each pin."""
    pins = {}

    class Pin:
        OUT, IN = "out", "in"

        def __init__(self, number, mode=None, value=None):
            self.number = number
            pins[number] = value if mode == self.OUT else None

    machine = types.ModuleType("machine")
    machine.Pin, machine.SPI, machine.I2C = Pin, object, object
    monkeypatch.setitem(sys.modules, "machine", machine)
    spec = importlib.util.spec_from_file_location("firmware_board", REPO / "firmware/board.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module, pins


def test_pin_map_matches_the_firmware(monkeypatch):
    board, levels = load_firmware_board(monkeypatch)
    names = {
        "PIN_CE": "LMX2572_CE",
        "PIN_CSB": "LMX2572_CSB",
        "PIN_SCK": "LMX2572_SCK",
        "PIN_SDI": "LMX2572_SDI",
        "PIN_REF_EN": "REF_CLK_EN",
        "PIN_REF_SEL": "REF_CLK_SEL",
    }
    for ours, theirs in names.items():
        assert getattr(onboard_synth, ours) == getattr(board, theirs).number, ours
    driven = {p: v for p, v in levels.items() if v is not None}
    assert driven == onboard_synth.SAFE_LEVELS
    assert board.REF_CLK_HZ == onboard_synth.REFERENCE_HZ
    assert board.REF_CLK_STARTUP_MS == onboard_synth.REFERENCE_STARTUP_MS


def test_every_pin_starts_at_its_safe_level(device):
    with OnboardSynth(EspSdr(device)):
        driven = {pin: int(s) for pin, s in device.pins.items() if s != "Z"}
        assert driven == onboard_synth.SAFE_LEVELS
    first_pin = device.commands("GPIO ")[0]
    assert first_pin == f"GPIO {PIN_CE} 0"  # an earlier run may have left the chip on


def test_registers_arrive_intact(device):
    synth = running(device)
    model = device.board.synth
    assert model.rf_out_hz("A") == F0
    assert model.rf_out_hz("B") is None
    assert model.violations == []
    assert model.registers == synth._driver.registers
    assert model.field(44, 13, 8) == 10


def test_start_leaves_output_a_off(device):
    with OnboardSynth(EspSdr(device)) as synth:
        synth.start(F0, power=10)
        synth.check_pins()  # The model's clock moves only with commands.
        assert device.board.synth.locked()
        assert device.board.synth.rf_out_hz("A") is None


def test_output_off_keeps_the_pll_running(device):
    synth = running(device)
    calibrations = device.board.synth.calibrations
    synth.set_output(False)
    assert device.board.synth.rf_out_hz("A") is None
    assert device.board.synth.locked()
    assert device.board.synth.calibrations == calibrations


def test_retune_and_power(device):
    synth = running(device)
    synth.set_freq(2_553_000_000)
    synth.set_power(25)
    assert device.board.synth.rf_out_hz("A") == 2_553_000_000
    assert device.board.synth.field(44, 13, 8) == 25


def test_chip_off_lowers_ce(device):
    running(device).chip_off()
    assert device.pins[PIN_CE] == "0"
    assert device.board.synth.rf_out_hz("A") is None


def test_unchanged_pins_are_not_sent(device):
    running(device)
    commands = device.commands("GPIO ")
    assert 5_000 < len(commands) < 8_500
    states = {}
    for command in commands[len(onboard_synth.SAFE_LEVELS) :]:
        _, pin, state = command.split()
        assert states.get(pin) != state, command
        states[pin] = state


def test_asking_for_lock_is_an_error(device):
    driver = running(device)._driver
    for ask in (driver.is_locked, driver.wait_for_lock, lambda: driver.read_register(0)):
        with pytest.raises(NotImplementedError, match="lock"):
            ask()


def test_loading_the_driver_leaves_time_alone(device):
    running(device)
    assert not hasattr(time, "sleep_ms")


def test_check_pins_notices_a_reboot(device):
    synth = running(device)
    synth.check_pins()
    device.reboot()
    with pytest.raises(RadioError, match="restarted"):
        synth.check_pins()


@pytest.mark.parametrize("error", [None, RadioError, KeyboardInterrupt])
def test_exit_is_safe(device, error):
    radio = EspSdr(device)

    def use():
        with OnboardSynth(radio) as synth:
            synth.start(F0, power=10)
            synth.set_output(True)
            if error is RadioError:
                raise RadioError("something broke")
            if error is KeyboardInterrupt:
                device.interrupt_payload = True
                radio.capture()

    if error is None:
        use()
    else:
        with pytest.raises(error):
            use()
    assert is_safe(device)
    assert device.log[-1] == "RELEASE"


@pytest.mark.parametrize("ending", [signal.SIGTERM, signal.SIGHUP])
def test_terminate_and_hangup_are_safe_too(device, ending):
    before = signal.getsignal(ending)
    with pytest.raises(SystemExit), OnboardSynth(EspSdr(device)) as synth:
        synth.start(F0, power=10)
        os.kill(os.getpid(), ending)
        time.sleep(1)
    assert is_safe(device)
    assert signal.getsignal(ending) is before


def leave_running(device):
    """As if an earlier run had been killed."""
    synth = running(device)
    for ending in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(ending, signal.SIG_DFL)
    device.log.clear()
    return synth


def test_a_failed_start_still_switches_off(device):
    leave_running(device)
    radio = EspSdr(device)
    set_pin = radio.set_pin
    failures = [RadioError("no reply")]

    def fail_once(pin, level):
        if failures:
            raise failures.pop()
        set_pin(pin, level)

    radio.set_pin = fail_once
    with pytest.raises(RadioError, match="no reply"), OnboardSynth(radio):
        pass
    assert is_safe(device)


def test_a_failed_start_says_if_rf_may_still_be_on(device):
    leave_running(device)
    device.refuse = f"GPIO {PIN_CE} 0"
    with pytest.raises(RadioError) as caught, OnboardSynth(EspSdr(device)):
        pass
    assert device.pins[PIN_REF_EN] == "0"
    assert any("remove power" in note for note in caught.value.__notes__)


def test_a_second_ctrl_c_does_not_stop_the_shutdown(device):
    before = signal.getsignal(signal.SIGINT)
    respond = device._reply

    def interrupt_then_respond(line):
        if line == f"GPIO {PIN_CE} 0" and device.pins[PIN_CE] == "1":
            os.kill(os.getpid(), signal.SIGINT)
        return respond(line)

    device._reply = interrupt_then_respond
    with pytest.raises(KeyboardInterrupt, match="first"), OnboardSynth(EspSdr(device)) as synth:
        synth.start(F0, power=10)
        raise KeyboardInterrupt("first")
    assert is_safe(device)
    assert signal.getsignal(signal.SIGINT) is before


def test_reference_goes_off_even_if_ce_fails(device):
    with pytest.raises(RadioError, match="remove power"), OnboardSynth(EspSdr(device)) as synth:
        synth.start(F0, power=10)
        device.refuse = f"GPIO {PIN_CE} 0"
    assert device.pins[PIN_REF_EN] == "0"


def test_lost_connection_warns_that_rf_may_be_on(device):
    radio = EspSdr(device)
    lost = pytest.raises(RadioError, match="connection was lost")
    with lost as caught, OnboardSynth(radio) as synth:
        synth.start(F0, power=10)
        device.lost = True
        radio.capture()
    assert any("remove power" in note for note in caught.value.__notes__)
