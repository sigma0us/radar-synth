"""What the browser and the command line may ask for, validated on arrival."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator, model_validator

from radar_synth.analysis.measure import check_steps
from radar_synth.radio.base import PLUTO, SPECS
from radar_synth.synth.chirp import Chirp, recalibration_hz

SPANS_HZ = (100e3, 400e3, 1.6e6, 3.2e6, 6.4e6)
RBWS_HZ = (200.0, 1000.0, 5000.0)
MAX_SWEEP_HZ = 1e9
MIN_STEPS, MAX_STEPS = 2, 10
MIN_CHIRP_HZ, MAX_CHIRP_HZ = 100e3, 201e6  # the synth's 200 MHz, as its steps round it
MIN_CHIRP_S, MAX_CHIRP_S = 20e-6, 4e-3

Frequency = Annotated[float, Field(ge=PLUTO.rf_min_hz, le=PLUTO.rf_max_hz)]


class _Message(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


class ChirpSettings(_Message):
    """The chirp the synth should produce."""

    start_hz: Frequency
    bandwidth_hz: float = Field(ge=MIN_CHIRP_HZ, le=MAX_CHIRP_HZ)
    time_s: float = Field(ge=MIN_CHIRP_S, le=MAX_CHIRP_S)  # one way, for a triangle
    triangle: bool = False

    @model_validator(mode="after")
    def _stops_in_range(self) -> Self:
        if self.start_hz + self.bandwidth_hz > PLUTO.rf_max_hz:
            raise ValueError("the chirp ends above the receiver's range")
        return self

    @property
    def middle_hz(self) -> float:
        """Halfway up the sweep, to the nearest kHz."""
        return round(self.start_hz + self.bandwidth_hz / 2, -3)

    def expected(self) -> Chirp:
        """The chirp to look for."""
        stop = self.start_hz + self.bandwidth_hz
        pauses = recalibration_hz(self.start_hz, self.bandwidth_hz)
        return Chirp(self.start_hz, stop, self.time_s, self.triangle, pauses)


class ViewSettings(_Message):
    """What the live view shows. The centre is the frequency the synth should produce."""

    centre_hz: Frequency
    span_hz: float = 1.6e6
    rbw_hz: float = 200.0
    gain_db: float | None = Field(
        default=None, ge=0, le=max(spec.max_gain_db for spec in SPECS.values())
    )
    follow: bool = False  # centre the view on the signal instead of the expected frequency
    mode: Literal["cw", "chirp"] = "cw"
    chirp: ChirpSettings | None = None  # kept while in CW mode, for the next time
    sweeps: Literal[1, 4, 16, 64] = 1  # how many to average in chirp mode
    detail: Literal[1, 2, 4] = 1  # how much finer than usual to resolve time in a sweep

    @model_validator(mode="after")
    def _chirp_mode_has_a_chirp(self) -> Self:
        if self.mode == "chirp" and self.chirp is None:
            raise ValueError("chirp mode needs a chirp to look for")
        return self

    @field_validator("span_hz")
    @classmethod
    def _known_span(cls, value: float) -> float:
        if value not in SPANS_HZ:
            raise ValueError("unknown span")
        return value

    @field_validator("rbw_hz")
    @classmethod
    def _known_rbw(cls, value: float) -> float:
        if value not in RBWS_HZ:
            raise ValueError("unknown resolution bandwidth")
        return value


class Configure(_Message):
    """Change the live view."""

    action: Literal["configure"]
    settings: ViewSettings


class SynthTuned(_Message):
    """The synth now produces another frequency, so centre the view there."""

    action: Literal["synth_tuned"]
    freq_hz: float


class SynthChirped(_Message):
    """The synth now chirps, so show its sweeps."""

    action: Literal["synth_chirped"]
    chirp: ChirpSettings


class RunCheck(_Message):
    """Run the lock check at the centre frequency."""

    action: Literal["check"]


class RunSweep(_Message):
    """Look for signals across a wide range."""

    action: Literal["sweep"]
    start_hz: Frequency
    stop_hz: Frequency

    @model_validator(mode="after")
    def _sensible_range(self) -> Self:
        if not 0 < self.stop_hz - self.start_hz <= MAX_SWEEP_HZ:
            raise ValueError(f"the sweep must rise, by at most {MAX_SWEEP_HZ / 1e6:g} MHz")
        return self


class RunSteps(_Message):
    """Test that the synth follows commanded frequencies."""

    action: Literal["steps"]
    freqs_hz: list[Frequency] = Field(min_length=MIN_STEPS, max_length=MAX_STEPS)

    @model_validator(mode="after")
    def _far_enough_apart(self) -> Self:
        check_steps(self.freqs_hz)
        return self


class NextStep(_Message):
    """The user has tuned the synth to the frequency asked for."""

    action: Literal["next_step"]


class RestartNoise(_Message):
    """Begin the phase noise average again."""

    action: Literal["restart_noise"]


class Cancel(_Message):
    """Abandon the job in progress."""

    action: Literal["cancel"]


type Job = RunCheck | RunSweep | RunSteps
type Command = Configure | SynthTuned | SynthChirped | Job | NextStep | RestartNoise | Cancel

_COMMAND: TypeAdapter[Command] = TypeAdapter(
    Annotated[
        Configure
        | SynthTuned
        | SynthChirped
        | RunCheck
        | RunSweep
        | RunSteps
        | NextStep
        | RestartNoise
        | Cancel,
        Field(discriminator="action"),
    ]
)


def parse_command(text: str) -> Command:
    """Read a command.

    Args:
        text: The JSON message.

    Returns:
        The validated command.

    Raises:
        pydantic.ValidationError: If it is not a command the server accepts.
    """
    return _COMMAND.validate_json(text)
