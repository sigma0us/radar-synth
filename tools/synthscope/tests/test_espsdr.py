import numpy as np
import pytest
from fake_espsdr import FakeEspSdr

from synthscope import dsp, measure
from synthscope.espsdr import PINNED_REVISION, EspSdr, decode_iq20
from synthscope.radio import RadioError


@pytest.fixture
def device():
    return FakeEspSdr()


def test_decode_known_bytes():
    # I = 511 and -Q = -512 give 0b1000000000_0111111111 = 0x801FF.
    # I = -1 and -Q = 1 give 0b0000000001_1111111111 = 0x007FF.
    # Sent least significant bit first: FF 01 8, then the low half byte of the second: F 7F 00.
    iq = decode_iq20(bytes([0xFF, 0x01, 0xF8, 0x7F, 0x00]), 2)
    assert iq.dtype == np.complex64
    assert iq * 512 == pytest.approx([511 + 512j, -1 - 1j])


def test_decode_an_odd_number_of_samples():
    assert decode_iq20(bytes([0x00, 0x04, 0x00]), 1) * 512 == pytest.approx([-1j])


def test_decode_refuses_the_wrong_length():
    with pytest.raises(ValueError, match="bytes"):
        decode_iq20(bytes(4), 2)


def test_tone_above_the_receiver_has_positive_offset(device):
    device.background_hz = 2453e6
    radio = EspSdr(device)
    radio.connect()
    radio.tune(2450)
    cap = radio.capture()
    assert (cap.freq_hz, cap.rate, cap.clock_hz) == (2450e6, 16e6, 40e6)
    assert len(cap.iq) == 16_380
    assert dsp.find_carrier(cap.iq, cap.rate).freq_hz == pytest.approx(3e6, abs=2e3)


def test_gain_is_recorded_with_the_capture(device):
    radio = EspSdr(device)
    radio.connect()
    assert radio.gain_range() == (0, 60)
    radio.set_gain(42)
    assert radio.capture().gain_db == 42


def test_a_rail_to_rail_signal_reads_as_clipping(device):
    device.background_hz, device.leak_dbfs = 2453e6, 10
    radio = EspSdr(device)
    radio.tune(2450)
    assert measure.peak_dbfs(radio.capture()) > measure.CLIP_DBFS


@pytest.mark.parametrize("fault", ["bad_crc", "short_read", "lost"])
def test_a_damaged_capture_is_refused(device, fault):
    radio = EspSdr(device)
    radio.connect()
    setattr(device, fault, True)
    with pytest.raises(RadioError):
        radio.capture()


def test_err_reply_is_refused(device):
    device.refuse = "FREQ"
    with pytest.raises(RadioError, match="FREQ 2450.*ERR"):
        EspSdr(device).tune(2450)


def test_an_unexpected_reply_is_refused(device):
    device.queue(b"OK\n")
    with pytest.raises(RadioError, match="GPIO 3 0"):
        EspSdr(device).set_pin(3, 0)


def test_connect_discards_old_bytes_up_to_the_nonce(device):
    device.queue(b"DATA 16380 0 0\n\x00\x01\n\xffSYNC 1\nleftover")
    radio = EspSdr(device)
    assert radio.connect() == PINNED_REVISION
    radio.set_pin(3, 0)
    assert radio.pin_states()[3] == "0"


def test_resync_clears_a_half_sent_command(device):
    device.write(b"GPIO 3 ")
    device.refuse = "GPIO 3 "
    EspSdr(device).resync()
    assert not device._out


@pytest.mark.parametrize("info", ["C3SDR 6 burst 16380", "OK"])
def test_connect_refuses_another_device(device, info):
    device.info = info
    with pytest.raises(RadioError, match="S3SDR"):
        EspSdr(device).connect()
    assert [line.split()[0] for line in device.log] == ["SYNC", "INFO"]


def test_connect_names_micropython_as_a_likely_cause(device):
    device.micropython = True
    with pytest.raises(RadioError, match="MicroPython"):
        EspSdr(device).connect()
    assert {line.split()[0] for line in device.log} == {"SYNC", "INFO"}


@pytest.mark.parametrize("revision", ["0" * 40, f"{PINNED_REVISION}-dirty", "unknown"])
def test_connect_refuses_another_revision(device, revision):
    device.revision = revision
    with pytest.raises(RadioError, match="1e8715f"):
        EspSdr(device).connect()


def test_each_command_waits_for_its_reply(device):
    radio = EspSdr(device)
    radio.connect()
    radio.tune(2450)
    radio.capture()
    radio.set_pin(3, 1)
    radio.pin_states()
    radio.release()
    assert not device.overlapped


@pytest.mark.parametrize("reply", [b"LIMITS nonsense\n", b'LIMITS {"rates":[]}\n'])
def test_malformed_limits_are_refused(device, reply):
    device.queue(reply)
    with pytest.raises(RadioError, match="LIMITS"):
        EspSdr(device).gain_range()


def test_malformed_pin_states_are_refused(device):
    device.queue(b"GPIO 3:0 x\n")
    with pytest.raises(RadioError, match="GPIO"):
        EspSdr(device).pin_states()


def test_malformed_capture_header_is_refused(device):
    device.queue(b"DATA 16380 nothex 5\n")
    with pytest.raises(RadioError, match="DATA"):
        EspSdr(device).capture()
