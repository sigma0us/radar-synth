import json
import os
import signal
import socket
import subprocess
import sys

import httpx
import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from radar_synth.cli import main
from radar_synth.radio.base import RadioError
from radar_synth.radio.sim import SimReceiver
from radar_synth.view import daemon
from radar_synth.view.app import create_app
from radar_synth.view.engine import Engine
from radar_synth.view.hub import Hub
from radar_synth.view.schema import ViewSettings

LOCAL = ("127.0.0.1", 50000)
REMOTE = ("192.0.2.7", 50000)


def client(address=LOCAL, host="127.0.0.1:8765"):
    rx = SimReceiver("locked")
    hub = Hub()
    engine = Engine(lambda: rx, hub, ViewSettings(centre_hz=5.8e9), tune=rx.command)
    app = create_app(engine, hub, "test-instance")
    return TestClient(app, base_url=f"http://{host}", client=address)


def connect(c, **options):
    return c.websocket_connect(f"ws://{c.base_url.netloc.decode()}/ws", **options)


def receive(ws, kind, wanted=lambda p: True):
    for _ in range(300):
        message = json.loads(ws.receive_text())
        if message["kind"] == kind and wanted(message["data"]):
            return message["data"]
    raise AssertionError(f"no {kind} message")


def test_page_and_status():
    with client() as c:
        page = c.get("/")
        assert page.status_code == 200
        assert "text/html" in page.headers["content-type"]
        for asset in ("app.js", "chirp.js", "colours.js", "format.js", "plots.js", "style.css"):
            assert c.get(f"/static/{asset}").status_code == 200
        assert c.get("/api/status").json() == {"instance": "test-instance"}


def test_this_computer_can_control():
    with client() as c, connect(c) as ws:
        assert receive(ws, "welcome")["can_control"] is True
        ws.send_text(json.dumps(
            {"action": "configure", "settings": {"centre_hz": 5.9e9, "span_hz": 400e3}}))
        assert receive(ws, "frame", lambda f: f["centre_hz"] == 5.9e9)


def test_other_computers_only_watch():
    with client(REMOTE, "192.0.2.1:8765") as c, connect(c) as ws:
        assert receive(ws, "welcome")["can_control"] is False
        assert receive(ws, "frame")
        ws.send_text(json.dumps({"action": "configure", "settings": {"centre_hz": 5.9e9}}))
        assert "view" in receive(ws, "refused")["message"].lower()
        assert receive(ws, "frame")["centre_hz"] == 5.8e9


def test_a_bad_command_is_explained_and_the_connection_survives():
    with client() as c, connect(c) as ws:
        ws.send_text("not json")
        assert receive(ws, "refused")["message"]
        assert receive(ws, "frame")


def test_foreign_host_names_are_refused():
    """A page on another site could otherwise point its own name at this computer."""
    with client(host="evil.example") as c:
        assert c.get("/").status_code == 400
        with pytest.raises(WebSocketDisconnect), connect(c):
            pass


def test_other_sites_cannot_open_the_socket():
    with client() as c:
        headers = {"origin": "http://evil.example"}
        with pytest.raises(WebSocketDisconnect), connect(c, headers=headers):
            pass


@pytest.fixture
def state_dir(state_dir):
    """The same folder, with any view started in it stopped afterwards."""
    yield state_dir
    main(["view", "stop"])


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return str(s.getsockname()[1])


def test_start_status_stop(state_dir, capsys):
    port = free_port()
    assert main(["view", "start", "--sim", "locked", "--port", port]) == 0
    assert f"http://127.0.0.1:{port}" in capsys.readouterr().out
    assert httpx.get(f"http://127.0.0.1:{port}/").status_code == 200
    assert main(["view", "start", "--sim", "locked", "--port", free_port()]) == 2
    assert "already running" in capsys.readouterr().err
    assert main(["view", "status"]) == 0
    assert port in capsys.readouterr().out
    assert main(["view", "stop"]) == 0
    with pytest.raises(httpx.ConnectError):
        httpx.get(f"http://127.0.0.1:{port}/")
    assert main(["view", "status"]) == 1
    assert main(["view", "stop"]) == 0


def test_only_external_listens_beyond_this_computer(state_dir):
    assert main(["view", "start", "--sim", "locked", "--port", free_port()]) == 0
    assert daemon.read_record().host == "127.0.0.1"
    main(["view", "stop"])
    assert main(["view", "start", "--sim", "locked", "--port", free_port(), "--external"]) == 0
    assert daemon.read_record().host == "0.0.0.0"


def test_a_failed_start_says_why_and_leaves_nothing_behind(state_dir, capsys):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = str(taken.getsockname()[1])
        assert main(["view", "start", "--sim", "locked", "--port", port]) == 2
    assert "in use" in capsys.readouterr().err
    assert daemon.read_record() is None


def test_other_commands_say_the_server_has_the_radio(state_dir, monkeypatch, capsys):
    def busy(_uri):
        raise RadioError("cannot open a Pluto")

    monkeypatch.setattr("radar_synth.radio.pluto.LibiioDevice", busy)
    assert main(["radio", "info"]) == 2
    assert "view stop" not in capsys.readouterr().err
    assert main(["view", "start", "--sim", "locked", "--port", free_port()]) == 0
    assert main(["radio", "info"]) == 2
    assert "view stop" in capsys.readouterr().err


def test_start_needs_enough_stated_attenuation(state_dir, capsys):
    assert main(["view", "start"]) == 2
    assert "atten" in capsys.readouterr().err


def test_stop_never_signals_a_process_that_is_not_the_server(state_dir):
    """The record may outlive the server, and its process number may be reused."""
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        daemon.write_record(daemon.ServerRecord(
            pid=other.pid, instance="gone", host="127.0.0.1", port=1, urls=["http://x"]))
        assert main(["view", "stop"]) == 0
        assert other.poll() is None
        assert daemon.read_record() is None
    finally:
        os.kill(other.pid, signal.SIGKILL)
        other.wait()


TUNED = {"action": "synth_tuned", "freq_hz": 5.7e9}


def test_the_view_moves_with_the_synth_and_keeps_its_other_settings():
    with client() as c, connect(c) as ws:
        ws.send_text(json.dumps({"action": "configure", "settings": {
            "centre_hz": 5.8e9, "span_hz": 400e3, "gain_db": 20, "follow": True}}))
        assert c.post("/api/command", json=TUNED).status_code == 200
        settings = receive(ws, "state", lambda s: s["settings"]["centre_hz"] == 5.7e9)["settings"]
        assert (settings["span_hz"], settings["gain_db"], settings["follow"]) == (400e3, 20, True)
        assert receive(ws, "frame", lambda f: f["centre_hz"] == 5.7e9)


def test_only_this_computer_and_this_page_can_send_commands():
    with client(REMOTE, "192.0.2.1:8765") as c:
        assert c.post("/api/command", json=TUNED).status_code == 403
    with client() as c:
        evil = {"origin": "http://evil.example"}
        assert c.post("/api/command", json=TUNED, headers=evil).status_code == 403
        with connect(c) as ws:
            assert receive(ws, "state")["settings"]["centre_hz"] == 5.8e9


def test_a_command_the_view_cannot_obey_is_explained():
    with client() as c:
        reply = c.post("/api/command", json=TUNED | {"freq_hz": 6.2e9})
        assert reply.status_code == 409
        assert "range" in reply.json()["message"]


@pytest.fixture
def viewer(state_dir):
    """A simulated live view, running in the background."""
    port = free_port()
    assert main(["view", "start", "--sim", "locked", "--port", port]) == 0
    return port


def shown_settings(port):
    from websockets.sync.client import connect as open_socket

    with open_socket(f"ws://127.0.0.1:{port}/ws") as ws:
        while True:
            message = json.loads(ws.recv(timeout=5))
            if message["kind"] == "state":
                return message["data"]["settings"]


def shown_frequency(port):
    return shown_settings(port)["centre_hz"]


def test_tuning_the_synth_moves_a_running_view(viewer, attached, capsys):
    assert main(["synth", "freq", "5.7G"]) == 0
    assert "Live view" in capsys.readouterr().err
    assert shown_frequency(viewer) == 5.7e9
    assert main(["synth", "freq", "5.6G", "--no-view"]) == 0
    assert main(["synth", "freq", "5.5G", "--sim"]) == 0
    assert main(["synth", "power", "20"]) == 0
    assert shown_frequency(viewer) == 5.7e9


def test_a_view_that_cannot_move_does_not_fail_the_command(viewer, attached, board, capsys):
    assert main(["synth", "freq", "6.2G"]) == 0
    assert "range" in capsys.readouterr().err
    assert board.synth.rf_out_hz("A") == 6_200_000_000
    assert shown_frequency(viewer) == 5.8e9


def test_tuning_without_a_view_says_nothing_about_it(state_dir, attached, capsys):
    assert main(["synth", "freq", "5.7G", "--json"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out)["freq_hz"] == 5_700_000_000


def test_a_chirp_switches_a_running_view_to_chirp_mode_and_a_tone_back(viewer, attached):
    chirp = ["synth", "chirp", "5.7G", "--bandwidth", "10M", "--time", "1ms"]
    assert main([*chirp, "--no-view"]) == 0
    assert shown_frequency(viewer) == 5.8e9
    assert main(chirp) == 0
    settings = shown_settings(viewer)
    assert settings["mode"] == "chirp"
    assert settings["centre_hz"] == 5.705e9
    assert settings["chirp"]["start_hz"] == 5.7e9
    assert settings["chirp"]["bandwidth_hz"] == pytest.approx(10e6, abs=1e3)
    assert settings["chirp"]["time_s"] == pytest.approx(986.9e-6, abs=1e-7)
    assert main(["synth", "freq", "5.7G"]) == 0
    assert shown_settings(viewer)["mode"] == "cw"



def test_a_wide_chirp_shows_in_chirp_mode_too(viewer, attached, capsys):
    chirp = ["synth", "chirp", "5.7G", "--time", "1ms", "--bandwidth"]
    assert main([*chirp, "10M"]) == 0
    assert main([*chirp, "200M", "--wide"]) == 0
    assert "moved to the chirp" in capsys.readouterr().err
    settings = shown_settings(viewer)
    assert settings["mode"] == "chirp"
    assert settings["chirp"]["bandwidth_hz"] == pytest.approx(200e6, rel=1e-4)
    assert settings["centre_hz"] == pytest.approx(5.8e9, abs=1e5)
