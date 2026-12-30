"""The ``view`` commands: a live spectrum analyzer in the browser."""
# ruff: noqa: T201 - printing is how a command answers.

import argparse
import sys

import structlog
import uvicorn

from radar_synth.commands.devices import open_receiver, require_attenuation
from radar_synth.commands.options import Commands, add_command, frequency, receive_options
from radar_synth.radio.base import SPECS
from radar_synth.radio.sim import SimReceiver
from radar_synth.view import daemon
from radar_synth.view.app import create_app
from radar_synth.view.engine import Engine
from radar_synth.view.hub import Hub
from radar_synth.view.schema import ViewSettings

DEFAULT_FREQ_HZ = 5.8e9  # what the firmware tunes at power-on
DEFAULT_PORT = 8765
DRAIN_S = 3
NOT_RUNNING = 1


def add_parser(commands: Commands) -> None:
    """Add the ``view`` commands.

    Args:
        commands: The program's subcommands.
    """
    group = commands.add_parser(
        "view", help="watch the live spectrum or chirps in a web browser",
        description="Watch the live spectrum or chirps in a web browser.")
    actions = group.add_subparsers(dest="action", required=True, metavar="{start,stop,status}")
    p = add_command(
        actions, "start", "start the viewer in the background\n\n"
        "It prints the address to open, and holds the radio until 'view stop'.",
        "radar-synth view start --atten 40\nradar-synth view start 5.7G --atten 40 --external\n"
        "radar-synth view start --sim locked    # try it without hardware", [receive_options()])
    p.add_argument("freq", type=frequency, nargs="?", default=DEFAULT_FREQ_HZ,
                   help="frequency the synth should produce (default: 5.8G)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="web port (default: 8765)")
    p.add_argument("--external", action="store_true",
                   help="let other computers on the local network watch; there is no login")
    p.set_defaults(run=start)
    p = add_command(actions, "stop", "stop the viewer and release the radio",
                    "radar-synth view stop")
    p.set_defaults(run=stop)
    p = add_command(actions, "status", "show whether the viewer is running, and where",
                    "radar-synth view status\n\nExit codes: 0 running, 1 not running.")
    p.set_defaults(run=status)
    p = actions.add_parser("run")  # used by start; left out of the help
    p.add_argument("options")
    p.set_defaults(run=run)


def is_running() -> bool:
    """Whether a viewer is running, and so holds a radio."""
    return daemon.running() is not None


def start(args: argparse.Namespace) -> int:
    """Start the server in the background and say where it is."""
    require_attenuation(args)
    fields = {k: v for k, v in vars(args).items() if k in daemon.ServeOptions.model_fields}
    record = daemon.start(daemon.ServeOptions(**fields))
    print(f"Spectrum analyzer: {record.urls[0]}")
    if args.external:
        print(f"On the local network (view only, no login): {record.urls[1]}")
    print("Stop it with: radar-synth view stop")
    return 0


def stop(_args: argparse.Namespace) -> int:
    """Stop the server."""
    print("Stopped" if daemon.stop() else "The server is not running")
    return 0


def status(_args: argparse.Namespace) -> int:
    """Say whether the server is running, and where."""
    record = daemon.running()
    if record is None:
        print("Not running")
        return NOT_RUNNING
    print(f"Running at {' and '.join(record.urls)} (process {record.pid})")
    print(f"Log: {daemon.log_path()}")
    return 0


def run(args: argparse.Namespace) -> int:
    """Serve until told to stop. `start` runs this in the background process."""
    options = daemon.ServeOptions.model_validate_json(args.options)
    structlog.configure(logger_factory=structlog.PrintLoggerFactory(sys.stderr))
    radio_args = argparse.Namespace(**options.model_dump())
    hub = Hub()
    settings = ViewSettings(centre_hz=options.freq, gain_db=options.gain)
    if options.sim:
        simulated = SimReceiver(options.sim, spec=SPECS[options.radio])
        engine = Engine(lambda: simulated, hub, settings, tune=simulated.command)
    else:
        engine = Engine(lambda: open_receiver(radio_args), hub, settings)
    app = create_app(engine, hub, options.instance)
    uvicorn.run(
        app,
        host=options.host,
        port=options.port,
        log_level="warning",
        timeout_graceful_shutdown=DRAIN_S,
        ws_max_size=1 << 16,
        proxy_headers=False,  # The access rules rely on the real address.
    )
    return 0
