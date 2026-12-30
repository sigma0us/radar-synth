"""The one thread that owns the receiver: live captures, and jobs that interrupt them."""

import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import numpy as np
import structlog
from numpy.typing import NDArray

from radar_synth.analysis import measure
from radar_synth.radio.base import Capture, Receiver, ReceiverSpec, check_tunable
from radar_synth.synth.chirp import Chirp
from radar_synth.view import chirps, frames
from radar_synth.view.live import Follower, NoiseAverage, Reading, read_carrier
from radar_synth.view.schema import (
    Cancel,
    Command,
    Configure,
    Job,
    NextStep,
    RestartNoise,
    RunCheck,
    RunSteps,
    RunSweep,
    SynthChirped,
    SynthTuned,
    ViewSettings,
)

LIVE_SECONDS = 0.03
FRAME_INTERVAL_S = 0.1
IDLE_WAIT_S = 0.1
RETRY_S = 2.0
STOP_TIMEOUT_S = 10.0
SEARCH_RATE_HZ = measure.RATE_HZ  # wide enough for any allowed frequency error

logger = structlog.get_logger(__name__)


class Publisher(Protocol):
    """Takes messages for the browsers. Called from the engine's thread."""

    @property
    def has_viewers(self) -> bool:
        """Whether anyone is watching."""
        ...

    def publish(self, kind: str, payload: dict[str, Any]) -> None:
        """Send a message, replacing any unsent one of the same kind."""
        ...


class JobCancelled(Exception):
    """The user abandoned the job, or the server is stopping."""


class _Interruptible:
    """A receiver whose captures stop a cancelled job."""

    def __init__(self, receiver: Receiver, check_cancelled: Callable[[], None]) -> None:
        self.spec: ReceiverSpec = receiver.spec
        self._receiver = receiver
        self._check_cancelled = check_cancelled

    def info(self) -> dict[str, str]:
        """What the receiver reports about itself."""
        return self._receiver.info()

    def capture(
        self, freq: float, rate: float, seconds: float, gain: float, lo_shift: float = 0
    ) -> Capture:
        self._check_cancelled()
        return self._receiver.capture(freq, rate, seconds, gain, lo_shift)

    def burst(self, freq: float, rate: float, seconds: float, gain: float) -> Capture:
        self._check_cancelled()
        return self._receiver.burst(freq, rate, seconds, gain)


class Engine:
    """Runs captures in the background and publishes what they show."""

    def __init__(
        self,
        open_receiver: Callable[[], Receiver],
        hub: Publisher,
        settings: ViewSettings,
        tune: Callable[[float | Chirp], None] | None = None,
        retry_s: float = RETRY_S,
    ) -> None:
        """Open the receiver, so that a missing radio is reported before anything starts.

        Args:
            open_receiver: Opens the radio. Called again if the radio disappears.
            hub: Where messages go.
            settings: The first view.
            tune: Tunes the synth or makes it chirp, when software can. Otherwise the user is
                asked to.
            retry_s: Wait after a radio fault.
        """
        self._open_receiver = open_receiver
        self._receiver: Receiver | None = open_receiver()
        self._spec = self._receiver.spec
        self._hub = hub
        self._settings = settings
        self._tune = tune
        self._retry_s = retry_s
        self._auto_gain: float | None = None
        self._follower: Follower | None = None
        self._noise = NoiseAverage()
        self._restart_noise = threading.Event()
        self._error: str | None = None
        self._job: Job | None = None
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._cancelled = threading.Event()
        self._next_step = threading.Event()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self._check_view(settings)

    def start(self) -> None:
        """Begin capturing."""
        self._aim(self._settings)
        self._publish_state()
        self._thread.start()

    def stop(self) -> None:
        """Stop capturing and wait for the radio to be released."""
        self._stopping.set()
        self._cancelled.set()
        self._next_step.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(STOP_TIMEOUT_S)

    def submit(self, command: Command) -> None:
        """Accept a command from the user.

        Args:
            command: What to do. Jobs run after the capture in progress.

        Raises:
            ValueError: If it cannot be done now, or the radio cannot tune there.
        """
        match command:
            case Cancel():
                self._cancelled.set()
                self._next_step.set()
            case NextStep():
                self._next_step.set()
            case RestartNoise():
                self._restart_noise.set()
            case SynthTuned(freq_hz=freq_hz):
                settings = self._settings.model_copy(update={"centre_hz": freq_hz, "mode": "cw"})
                self._check_view(settings)
                self._configure(settings)
            case SynthChirped(chirp=chirp):
                changes = {"centre_hz": chirp.middle_hz, "mode": "chirp", "chirp": chirp}
                settings = self._settings.model_copy(update=changes)
                self._check_view(settings)
                self._configure(settings)
            case Configure(settings=settings):
                self._check_view(settings)
                self._configure(settings)
            case _:
                self._begin(command)
        self._wake.set()

    def _aim(self, settings: ViewSettings) -> None:
        """Make a synth that software controls produce what the view expects."""
        if self._tune:
            chirp = settings.chirp if settings.mode == "chirp" else None
            self._tune(chirp.expected() if chirp else settings.centre_hz)

    def _check_view(self, settings: ViewSettings) -> None:
        if settings.mode == "chirp" and settings.chirp:
            chirps.check(self._spec, settings.chirp)
            return
        check_tunable(self._spec, settings.centre_hz, frames.rate_for(settings.span_hz))

    def _refuse_if_busy(self) -> None:
        if self._job is not None:
            raise ValueError("A measurement is running. Wait for it or cancel it first.")

    def _configure(self, settings: ViewSettings) -> None:
        with self._lock:
            self._refuse_if_busy()
            old, self._settings = self._settings, settings
            self._auto_gain = None
            if old.mode != settings.mode:
                self._restart_noise.set()
            if (old.centre_hz, old.mode, old.chirp) != (
                settings.centre_hz, settings.mode, settings.chirp
            ):
                self._aim(settings)
        self._publish_state()

    def _begin(self, job: Job) -> None:
        with self._lock:
            self._refuse_if_busy()
            if self._settings.mode == "chirp":
                raise ValueError("This needs a steady tone. Switch to CW mode first.")
            self._cancelled.clear()
            self._next_step.clear()
            self._job = job
        self._publish_state()

    def _publish_state(self) -> None:
        self._hub.publish(
            "state",
            {
                "radio": self._spec.title,
                "tolerance_ppm": self._spec.tolerance_ppm,
                "rf_min_hz": self._spec.rf_min_hz,
                "rf_max_hz": self._spec.rf_max_hz,
                "limits": {
                    "close_in_band_hz": measure.CLOSE_IN_BAND_HZ,
                    "close_in_pass_dbc": measure.CLOSE_IN_PASS_DBC,
                },
                "simulated": self._tune is not None,
                "settings": self._settings.model_dump(),
                "busy": self._job.action if self._job else None,
                "error": self._error,
            },
        )

    def _run(self) -> None:
        while not self._stopping.is_set():
            self._run_once()

    def _run_once(self) -> None:
        try:
            self._work()
        except Exception as exc:  # The thread must outlive any one fault, and report it.
            self._report_fault(exc)

    def _work(self) -> None:
        receiver = self._receiver
        if receiver is None:
            receiver = self._receiver = self._open_receiver()
        if self._job is not None:
            self._run_job(receiver, self._job)
        elif self._hub.has_viewers:
            began = time.monotonic()
            if self._settings.mode == "chirp":
                self._live_chirp(receiver)
            else:
                self._live(receiver)
            self._pause(FRAME_INTERVAL_S - (time.monotonic() - began))
        else:
            self._pause(IDLE_WAIT_S)
        if self._error is not None:
            self._error = None
            self._publish_state()

    def _pause(self, seconds: float) -> None:
        if seconds > 0:
            self._wake.wait(seconds)
        self._wake.clear()

    def _report_fault(self, exc: Exception) -> None:
        logger.warning("radio_fault", error=str(exc))
        if isinstance(exc, OSError):
            self._receiver = None  # Its connection is gone; open a new one.
        self._error = str(exc) or type(exc).__name__
        self._publish_state()
        self._stopping.wait(self._retry_s)

    def _gain(self, receiver: Receiver, settings: ViewSettings) -> float:
        if settings.gain_db is not None:
            return min(settings.gain_db, receiver.spec.max_gain_db)
        gain = self._auto_gain
        if gain is None:
            rate = frames.rate_for(settings.span_hz)
            gain = measure.auto_gain(receiver, settings.centre_hz, rate)
            self._keep_gain(settings, gain)
        return gain

    def _keep_gain(self, settings: ViewSettings, gain: float | None) -> None:
        """Remember the gain, unless the user has moved on to a view that needs its own."""
        with self._lock:
            if settings is self._settings:
                self._auto_gain = gain

    def _live_chirp(self, receiver: Receiver) -> None:
        settings = self._settings

        def progress(done: int, count: int) -> None:
            if settings is not self._settings or self._stopping.is_set():
                raise JobCancelled
            self._hub.publish("chirp_progress", {"done": done, "count": count})

        try:
            frame, gain = chirps.capture_frame(receiver, settings, self._auto_gain, progress)
        except JobCancelled:  # The user wants another view; do not finish this one first.
            return
        self._keep_gain(settings, gain)
        if settings is self._settings:
            self._hub.publish("chirp", {"time": time.time(), **frame})

    def _live(self, receiver: Receiver) -> None:
        settings = self._settings
        gain = self._gain(receiver, settings)
        rate = frames.rate_for(settings.span_hz)
        follower = self._following(receiver, settings, gain)
        tuned = follower.tuned_hz if follower else settings.centre_hz
        cap = receiver.capture(tuned, rate, LIVE_SECONDS, gain)
        if settings.gain_db is None and measure.gain_is_off(measure.peak_dbfs(cap), gain):
            self._auto_gain = None
        if settings is self._settings:
            frame = self._measure(cap, settings, follower)
            self._hub.publish("frame", {"time": time.time(), **frame})

    def _following(
        self, receiver: Receiver, settings: ViewSettings, gain: float
    ) -> Follower | None:
        """The follower for this view, after looking for the signal if it is out of sight."""
        if not settings.follow:
            self._follower = None
            return None
        follower = self._follower
        if follower is None or follower.expected_hz != settings.centre_hz:
            tolerance = receiver.spec.tolerance_ppm
            follower = self._follower = Follower(settings.centre_hz, tolerance)
        in_sight = follower.tuned_hz == settings.centre_hz and (
            frames.rate_for(settings.span_hz) >= SEARCH_RATE_HZ
        )
        if follower.lost and not in_sight:
            cap = receiver.capture(settings.centre_hz, SEARCH_RATE_HZ, LIVE_SECONDS, gain)
            reading = read_carrier(cap, settings.centre_hz)
            follower.update(reading, frames.rate_for(settings.span_hz), settings.span_hz)
        return follower

    def _measure(
        self, cap: Capture, settings: ViewSettings, follower: Follower | None
    ) -> dict[str, Any]:
        reading = read_carrier(cap, settings.centre_hz)
        display = settings.centre_hz
        if follower:
            follower.update(reading, cap.rate, settings.span_hz)
            display = follower.display_hz
        frame = frames.live_frame(cap, settings, reading, display)
        if follower:
            frame["following"] = "lost" if follower.lost else "on"
        frame["phase_noise"] = self._average_noise(cap, reading, frame["clipped"])
        return frame

    def _average_noise(
        self, cap: Capture, reading: Reading | None, clipped: bool
    ) -> dict[str, Any] | None:
        if self._restart_noise.is_set():
            self._restart_noise.clear()
            self._noise.restart()
        if reading is None or clipped or reading.band_snr_db < measure.MIN_BAND_SNR_DB:
            self._noise.restart()
            return None
        return frames.phase_noise(self._noise.add(cap, reading))

    def _raise_if_cancelled(self) -> None:
        if self._cancelled.is_set() or self._stopping.is_set():
            raise JobCancelled

    def _run_job(self, receiver: Receiver, job: Job) -> None:
        kind = job.action
        guarded = _Interruptible(receiver, self._raise_if_cancelled)
        try:
            match job:
                case RunCheck():
                    self._check(guarded)
                case RunSweep():
                    self._sweep(guarded, job)
                case RunSteps():
                    self._steps(guarded, job)
        except JobCancelled:
            self._hub.publish(kind, {"status": "cancelled"})
        except (OSError, RuntimeError, ValueError) as exc:
            self._hub.publish(kind, {"status": "failed", "message": str(exc)})
            raise
        finally:
            if self._tune:
                self._tune(self._settings.centre_hz)
            with self._lock:
                self._job = None
            self._publish_state()

    def _check(self, receiver: Receiver) -> None:
        self._hub.publish("check", {"status": "running"})
        report = measure.check(receiver, self._settings.centre_hz, self._settings.gain_db)
        result = frames.check_result(report)
        self._hub.publish("check", {"status": "done", "time": time.time(), **result})

    def _sweep(self, receiver: Receiver, job: RunSweep) -> None:
        points: list[tuple[NDArray[np.float64], NDArray[np.float64]]] = []

        def progress(status: str, fraction: float, signals: list[dict[str, Any]]) -> None:
            freqs, level = (np.concatenate(part) for part in zip(*points, strict=True))
            self._hub.publish(
                "sweep",
                {
                    "status": status,
                    "progress": round(fraction, 3),
                    "start_hz": job.start_hz,
                    "stop_hz": job.stop_hz,
                    "trace": frames.sweep_trace(freqs, level),
                    "signals": signals,
                },
            )

        def on_slice(cap: Capture, fraction: float) -> None:
            points.append(frames.sweep_points(cap, job.start_hz, job.stop_hz))
            progress("running", fraction, [])

        settings = self._settings
        gain = self._gain(receiver, settings)
        signals = measure.scan(receiver, job.start_hz, job.stop_hz, gain, on_slice)
        progress("done", 1.0, frames.sweep_signals(signals))

    def _steps(self, receiver: Receiver, job: RunSteps) -> None:
        index = 0

        def tune(freq: float) -> None:
            nonlocal index
            message = {"index": index, "count": len(job.freqs_hz), "freq_hz": freq}
            if self._tune:
                self._tune(freq)
            else:
                self._next_step.clear()  # Forget a second click on the previous step.
                self._raise_if_cancelled()
                self._hub.publish("steps", {"status": "waiting", **message})
                self._next_step.wait()
            self._raise_if_cancelled()
            self._hub.publish("steps", {"status": "running", **message})
            index += 1

        report = measure.steps(receiver, job.freqs_hz, tune, self._settings.gain_db)
        self._hub.publish("steps", {"status": "done", **frames.step_result(report)})
