from dataclasses import replace

import pytest

from synthscope.measure import Verdict, worst
from synthscope.onboard_verdict import Evidence, Reading, judge

F0, LOW, HIGH = 2_453_000_000, 2_353_000_000, 2_553_000_000
NOISE = Reading(level_dbfs=-70, snr_db=10, freq_hz=None, clipped=False)


def line(hz=F0, level=-40.0, ppm=12.0):
    return Reading(level, level + 80, hz * (1 + ppm * 1e-6), clipped=False)


def good(ppm=12.0):
    return Evidence(
        rounds=[(line(ppm=ppm), NOISE)] * 5,
        steps=[(hz, line(hz, ppm=ppm)) for hz in (F0, LOW, HIGH)],
        left_behind=NOISE,
        moved=line(ppm=ppm),
        before_chip_off=line(ppm=ppm),
        chip_off=[NOISE] * 3,
    )


def verdicts(evidence):
    return {check.name: check.verdict for check in judge(evidence)}


def verdict(evidence):
    return worst(verdicts(evidence).values())


def test_all_good():
    assert verdicts(good()) == dict.fromkeys(
        ("chip off", "output switch", "frequency", "receiver moved"), Verdict.PASS
    )


def test_no_carrier_anywhere():
    silent = Evidence(
        rounds=[(NOISE, NOISE)] * 5,
        steps=[(hz, NOISE) for hz in (F0, LOW, HIGH)],
        left_behind=NOISE,
        moved=NOISE,
        before_chip_off=NOISE,
        chip_off=[NOISE] * 3,
    )
    assert verdicts(silent) == {"carrier": Verdict.INCONCLUSIVE}


@pytest.mark.parametrize("field", ["left_behind", "moved", "before_chip_off"])
def test_clipping(field):
    evidence = good()
    clipped = replace(getattr(evidence, field), clipped=True)
    assert verdicts(replace(evidence, **{field: clipped})) == {"level": Verdict.INCONCLUSIVE}


def test_clipping_in_a_round_or_step():
    clipped = replace(line(), clipped=True)
    assert verdicts(replace(good(), chip_off=[NOISE, NOISE, clipped])) == {
        "level": Verdict.INCONCLUSIVE
    }
    assert verdict(replace(good(), rounds=[(line(), clipped)] * 5)) is Verdict.INCONCLUSIVE
    assert verdict(replace(good(), steps=[(F0, clipped)])) is Verdict.INCONCLUSIVE


def test_worst_round_decides():
    rounds = [*good().rounds[:4], (line(), line(level=-49.9))]
    result = verdicts(replace(good(), rounds=rounds))
    assert result.pop("output switch") is Verdict.INCONCLUSIVE
    assert set(result.values()) == {Verdict.PASS}


def test_every_on_state_is_compared_with_every_off_state():
    rounds = [(line(level=-40), NOISE), (line(level=-30), line(level=-45))]
    assert verdicts(replace(good(), rounds=rounds))["output switch"] is Verdict.INCONCLUSIVE


def test_limit_is_inclusive():
    evidence = replace(good(), rounds=[(line(level=-40), line(level=-50))] * 5)
    assert verdict(evidence) is Verdict.PASS


def test_one_on_state_without_a_carrier_is_not_a_pass():
    rounds = [*good().rounds[:4], (replace(line(), freq_hz=None), NOISE)]
    assert verdict(replace(good(), rounds=rounds)) is Verdict.INCONCLUSIVE


def test_line_survives_chip_off():
    rounds = [(line(), line())] * 5
    steady = replace(good(), rounds=rounds, left_behind=line(), chip_off=[line()] * 3)
    assert verdict(steady) is Verdict.INCONCLUSIVE


def test_a_line_that_is_not_the_synths_cannot_fail_it():
    evidence = replace(good(ppm=100), chip_off=[line()] * 3, moved=NOISE, left_behind=line())
    assert verdict(evidence) is Verdict.INCONCLUSIVE


def test_ignores_frequency_commands():
    stuck = replace(good(), left_behind=line(), steps=[(F0, line()), (LOW, NOISE), (HIGH, NOISE)])
    assert verdicts(stuck)["frequency"] is Verdict.FAIL


def test_a_weak_outside_line_is_not_a_line_left_behind():
    assert verdict(replace(good(), left_behind=line(level=-52))) is Verdict.PASS


def test_an_outside_line_at_another_step_cannot_fail_the_synth():
    outside = line(HIGH, ppm=120)
    steps = [(F0, line()), (LOW, line(LOW)), (HIGH, outside)]
    evidence = replace(good(), steps=steps, chip_off=[NOISE, NOISE, outside])
    assert verdicts(evidence)["frequency"] is Verdict.INCONCLUSIVE


def test_an_outside_line_present_with_ce_low_was_not_left_behind():
    outside = line(level=-51)
    evidence = replace(
        good(),
        rounds=[(line(level=-42), NOISE)] * 5,
        left_behind=outside,
        chip_off=[outside, NOISE, NOISE],
    )
    assert verdict(evidence) is Verdict.PASS


def test_missing_at_one_step():
    evidence = replace(good(), steps=[(F0, line()), (LOW, NOISE), (HIGH, line(HIGH))])
    assert verdict(evidence) is Verdict.INCONCLUSIVE


@pytest.mark.parametrize(
    "ppm, wanted", [(86, "PASS"), (-86, "PASS"), (100, "FAIL"), (-100, "FAIL")]
)
def test_wrong_frequency(ppm, wanted):
    assert verdicts(good(ppm=ppm))["frequency"] == wanted


def test_wrong_frequency_is_a_failure_even_with_a_step_missing():
    steps = [(F0, line(ppm=100)), (LOW, NOISE), (HIGH, line(HIGH, ppm=100))]
    assert verdicts(replace(good(ppm=100), steps=steps))["frequency"] is Verdict.FAIL


def test_one_ppm_error_must_explain_every_step():
    steps = [(F0, line()), (LOW, line(LOW)), (HIGH, line(HIGH, ppm=18))]
    assert verdicts(replace(good(), steps=steps))["frequency"] is Verdict.FAIL


def test_moves_with_the_receiver():
    assert verdicts(replace(good(), moved=NOISE))["receiver moved"] is Verdict.FAIL


def test_shifts_when_the_receiver_moves():
    moved = replace(line(), freq_hz=line().freq_hz + 10e3)
    assert verdicts(replace(good(), moved=moved))["receiver moved"] is Verdict.FAIL


def test_a_line_that_only_fades_when_the_receiver_moves_is_inconclusive():
    faded = Reading(level_dbfs=-42, snr_db=19, freq_hz=None, clipped=False)
    assert verdicts(replace(good(), moved=faded))["receiver moved"] is Verdict.INCONCLUSIVE


def test_no_check_claims_a_lock():
    for evidence in (good(), good(ppm=100), replace(good(), chip_off=[line()] * 3)):
        assert not any("lock" in check.detail for check in judge(evidence))
