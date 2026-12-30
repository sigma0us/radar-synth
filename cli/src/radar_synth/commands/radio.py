"""The ``radio`` commands: look at and test the receiver itself."""
# ruff: noqa: T201 - printing is how a command answers.

import argparse

from radar_synth.analysis import measure, selftest
from radar_synth.commands.devices import open_receiver
from radar_synth.commands.options import Commands, add_command, frequency, radio_options

SELFTEST_FREQ_HZ = 5.8e9
WARM_UP_S = 0.02


def add_parser(commands: Commands) -> None:
    """Add the ``radio`` commands.

    Args:
        commands: The program's subcommands.
    """
    group = commands.add_parser("radio", help="inspect and test the Pluto or B200",
                                description="Inspect and test the Pluto or B200.")
    actions = group.add_subparsers(dest="action", required=True)
    p = add_command(actions, "info", "show the radio, its range and its sensors",
                    "radar-synth radio info\nradar-synth radio info --radio b200",
                    [radio_options()])
    p.set_defaults(run=info, uses_radio=True)

    p = add_command(
        actions, "selftest", "test the Pluto and cabling with its own transmitter\n\n"
        "Transmits at low power from the Pluto's TX port. Disconnect the synth and cable TX to RX "
        "through 20 to 30 dB of attenuation first. Refit 40 dB before connecting the synth again.",
        "radar-synth radio selftest\n\nExit codes: 0 pass, 1 fail, 2 could not run.")
    p.add_argument("freq", type=frequency, nargs="?", default=SELFTEST_FREQ_HZ,
                   help="where to test (default: 5.8G)")
    p.add_argument("--uri", default="usb:", help="Pluto address (default: the one on USB)")
    p.set_defaults(run=run_selftest, uses_radio=True)


def info(args: argparse.Namespace) -> int:
    """Show what the radio reports about itself."""
    for name, value in open_receiver(args).info().items():
        print(f"{name}: {value}")
    return 0


def run_selftest(args: argparse.Namespace) -> int:
    """Check that known signals get the right verdicts."""
    from radar_synth.radio.pluto import LibiioDevice, PlutoReceiver  # noqa: PLC0415 - optional

    device = LibiioDevice(args.uri)
    rx = PlutoReceiver(device)
    rx.capture(args.freq, measure.RATE_HZ, WARM_UP_S, 0)  # Sets the rate the test tones depend on.
    with device.transmitter() as tx:
        results = selftest.run(rx, tx, args.freq)
    for r in results:
        print(f"  {'ok' if r.ok else 'WRONG':<7}{r.name:<17}{r.detail}")
    ok = all(r.ok for r in results)
    print("Self-test passed" if ok else "Self-test FAILED: do not trust synth results yet")
    return 0 if ok else 1
