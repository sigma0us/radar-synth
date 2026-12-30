"""The transport, against a pseudo-terminal. No serial hardware is opened."""

import os

import pytest

from synthscope.radio import RadioError
from synthscope.serial_link import LinkTimeout, SerialLink


@pytest.fixture
def terminal():
    device, port = os.openpty()
    link = SerialLink(os.ttyname(port))
    os.close(port)
    yield device, link
    link.close()


def test_lines_and_binary_pass_unchanged(terminal):
    device, link = terminal
    link.write(b"INFO\n")
    assert os.read(device, 100) == b"INFO\n"
    os.write(device, b"DATA 1\n\x00\n\r\x03\xff")
    assert link.read_line(1) == b"DATA 1"
    assert link.read_exact(5, 1) == b"\x00\n\r\x03\xff"


def test_silence_is_a_timeout(terminal):
    device, link = terminal
    os.write(device, b"half")
    with pytest.raises(LinkTimeout):
        link.read_line(0.05)
    with pytest.raises(LinkTimeout):
        link.read_exact(1, 0.05)


def test_an_unplugged_cable_is_a_radio_error(terminal):
    device, link = terminal
    os.close(device)
    with pytest.raises(RadioError):
        for _ in range(3):
            link.write(b"INFO\n")
            link.read_line(0.05)


def test_a_missing_port_is_a_radio_error(tmp_path):
    with pytest.raises(RadioError, match="absent"):
        SerialLink(str(tmp_path / "absent"))
