"""The `serve` commands."""
# ruff: noqa: T201 - printing is how a command answers.

import argparse
import sys
from collections.abc import Callable

import structlog
import uvicorn

from synthscope.radio import SPECS, Receiver
from synthscope.sim import SimReceiver
from synthscope.web import daemon
from synthscope.web.app import create_app
from synthscope.web.engine import Engine
from synthscope.web.hub import Hub
from synthscope.web.schema import ViewSettings

DRAIN_S = 3
NOT_RUNNING = 1

type OpenReceiver = Callable[[argparse.Namespace], Receiver]


def start(args: argparse.Namespace) -> int:
    """Start the server in the background and say where it is."""
    fields = {k: v for k, v in vars(args).items() if k in daemon.ServeOptions.model_fields}
    record = daemon.start(daemon.ServeOptions(**fields))
    print(f"Spectrum analyzer: {record.urls[0]}")
    if args.external:
        print(f"On the local network (view only, no login): {record.urls[1]}")
    print("Stop it with: synthscope serve stop")
    return 0


def stop() -> int:
    """Stop the server."""
    print("Stopped" if daemon.stop() else "The server is not running")
    return 0


def status() -> int:
    """Say whether the server is running, and where."""
    record = daemon.running()
    if record is None:
        print("Not running")
        return NOT_RUNNING
    print(f"Running at {' and '.join(record.urls)} (process {record.pid})")
    print(f"Log: {daemon.log_path()}")
    return 0


def run(options_json: str, open_receiver: OpenReceiver) -> int:
    """Serve until told to stop. `start` runs this in the background process."""
    options = daemon.ServeOptions.model_validate_json(options_json)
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
