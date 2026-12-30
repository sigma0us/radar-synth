"""Opens the board and the radio that a command names."""

import argparse
import contextlib
from collections.abc import Generator

from serial.tools import list_ports

from radar_synth.radio.base import SPECS, Receiver
from radar_synth.radio.sim import SimReceiver
from radar_synth.synth.control import Synth
from radar_synth.synth.micropython import MicroPython
from radar_synth.synth.serial_link import BoardError, SerialLink

MICROPYTHON_USB_ID = (0x303A, 0x4001)  # MicroPython on an ESP32-S3
RECOMMENDED_ATTEN_DB = 40


def find_board() -> str:
    """Find the only MicroPython board on USB.

    Returns:
        Its serial port.

    Raises:
        BoardError: If there is none, or more than one.
    """
    found = [p.device for p in list_ports.comports() if (p.vid, p.pid) == MICROPYTHON_USB_ID]
    if len(found) == 1:
        return str(found[0])
    problem = f"several boards are attached ({', '.join(found)})" if found else "no board found"
    raise BoardError(f"{problem}; choose its serial port with --board")


@contextlib.contextmanager
def open_synth(port: str | None) -> Generator[Synth]:
    """Connect to the board's synthesizer, without restarting it.

    Args:
        port: The board's serial port, or None for the only board attached.

    Yields:
        The synthesizer.
    """
    with MicroPython(SerialLink(port or find_board())) as python:
        yield Synth(python)


def require_attenuation(args: argparse.Namespace) -> None:
    """Refuse to connect a radio to the synth without enough stated attenuation.

    Args:
        args: The parsed radio options.

    Raises:
        ValueError: If ``--atten`` is missing or too small.
    """
    spec = SPECS[args.radio]
    if args.sim or "atten" not in args:
        return
    if args.atten is None or args.atten < spec.min_atten_db:
        raise ValueError(
            f"state the fitted attenuation with --atten; at least {spec.min_atten_db} dB is needed "
            f"to protect the {spec.title} (damage limit {spec.max_input_dbm:+g} dBm), and "
            f"{RECOMMENDED_ATTEN_DB} dB is recommended"
        )


def open_receiver(args: argparse.Namespace) -> Receiver:
    """Open the radio, or its simulation.

    Args:
        args: The parsed radio options.

    Returns:
        The receiver.

    Raises:
        ValueError: If the options do not suit the radio.
    """
    if args.sim:
        return SimReceiver(args.sim, spec=SPECS[args.radio])
    require_attenuation(args)
    if args.radio == "pluto":
        if args.serial or args.ref:
            raise ValueError("--serial and --ref apply only to --radio b200")
        from radar_synth.radio.pluto import LibiioDevice, PlutoReceiver  # noqa: PLC0415 - optional

        return PlutoReceiver(LibiioDevice(args.uri or "usb:"))
    if args.uri:
        raise ValueError("--uri applies only to --radio pluto")
    from radar_synth.radio.b200 import B200Receiver  # noqa: PLC0415 - optional

    return B200Receiver(args.ref or "internal", args.serial)
