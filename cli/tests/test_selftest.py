import numpy as np
import pytest

from radar_synth import cli
from radar_synth.analysis import selftest
from radar_synth.radio import pluto
from radar_synth.radio.base import RadioError
from radar_synth.radio.pluto import PlutoReceiver

F0 = 5.8e9


class Loop:
    """A Pluto whose transmitter reaches its receiver, as both device and transmitter."""

    rf_range = (70e6, 6e9)
    clock_hz = 39_999_890
    max_bandwidth_hz = 56e6

    def __init__(self, amplitude=0.1, spur_error=1.0, ignore_side=False):
        self.amplitude, self.spur_error, self.ignore_side = amplitude, spur_error, ignore_side
        self.carrier, self.side = F0, (0.0, 0.0)

    def configure(self, lo_hz, raw_rate, gain_db):
        self.lo, self.rate, self.gain = round(lo_hz), raw_rate, gain_db
        return self.lo, raw_rate, gain_db

    def read(self, count):
        t = np.arange(count) / self.rate
        offset, ratio = (0.0, 0.0) if self.ignore_side else self.side
        tone = np.exp(2j * np.pi * (self.carrier - self.lo) * t)
        tone *= 1 + ratio * self.spur_error * np.exp(2j * np.pi * offset * t)
        tone *= 2048 * self.amplitude * 0.1 * 10 ** (self.gain / 20)
        noise = np.random.default_rng(0).standard_normal((count, 2))
        iq = np.stack([tone.real, tone.imag], axis=1) + noise
        return np.clip(iq.round(), -2048, 2047).astype(np.int16), False

    def tune(self, freq):
        self.carrier = freq

    def tone(self, side_offset_hz=0.0, side_ratio=0.0):
        self.side = side_offset_hz, side_ratio


def outcomes(loop):
    return {r.name: r.ok for r in selftest.run(PlutoReceiver(loop), loop, F0)}


def test_a_working_loop_passes_every_case():
    results = outcomes(Loop())
    assert len(results) == 5
    assert all(results.values()), results


def test_a_wrong_spur_level_is_caught():
    assert not outcomes(Loop(spur_error=2))["spur level"]


def test_a_fault_that_goes_undetected_fails_the_selftest():
    assert not outcomes(Loop(ignore_side=True))["modulated tone"]


def test_a_missing_cable_is_reported_as_such():
    loop = Loop(amplitude=1e-4)
    with pytest.raises(RadioError, match="cable"):
        selftest.run(PlutoReceiver(loop), loop, F0)


class FakeChannel:
    def __init__(self, log, name):
        self.attrs = FakeAttrs(log, name)


class FakeAttrs(dict):
    def __init__(self, log, name):
        super().__init__()
        self.log, self.name = log, name

    def __missing__(self, key):
        self[key] = FakeAttr(self.log, f"{self.name}.{key}")
        return self[key]


class FakeAttr:
    def __init__(self, log, name):
        self.__dict__.update(log=log, name=name, stored="0")

    @property
    def value(self):
        return self.stored

    @value.setter
    def value(self, text):
        self.stored = text
        self.log.append((self.name, text))


class FakeIio:
    def __init__(self):
        self.log, self.channels = [], {}

    def find_channel(self, name, output):
        return self.channels.setdefault(name, FakeChannel(self.log, name))


@pytest.mark.parametrize("error", [None, RuntimeError, KeyboardInterrupt])
def test_the_transmitter_is_always_left_off(error):
    phy, dds = FakeIio(), FakeIio()
    try:
        with pluto.PlutoTransmitter(phy, dds) as tx:
            tx.tune(F0)
            tx.tone()
            assert phy.find_channel("altvoltage1", True).attrs["powerdown"].value == "0"
            if error:
                raise error
    except (RuntimeError, KeyboardInterrupt):
        pass
    assert phy.find_channel("altvoltage1", True).attrs["powerdown"].value == "1"
    assert phy.find_channel("voltage0", True).attrs["hardwaregain"].value == "-89.75"
    assert all(c.attrs["scale"].value == "0" for c in dds.channels.values())
    gains = [float(v) for name, v in phy.log if name == "voltage0.hardwaregain"]
    assert max(gains) <= -10


def test_selftest_is_pluto_only():
    with pytest.raises(SystemExit):
        cli.main(["radio", "selftest", "--radio", "b200"])
