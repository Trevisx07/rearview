import pytest

from rearview.grading.outcome import ArmCount, Outcome, decide


@pytest.mark.parametrize(
    ("cases", "without", "with_rule", "outcome"),
    [
        (2, (1, 6), (5, 6), Outcome.IMPROVED),
        (2, (1, 6), (6, 6), Outcome.IMPROVED),
        (2, (5, 6), (1, 6), Outcome.GOT_WORSE),
        (2, (6, 6), (6, 6), Outcome.NOT_REPRODUCED),
        (2, (5, 6), (6, 6), Outcome.NOT_REPRODUCED),
        (2, (1, 6), (1, 6), Outcome.NO_CHANGE),
        (2, (1, 6), (2, 6), Outcome.NO_CHANGE),
        (2, (2, 6), (4, 6), Outcome.INCONCLUSIVE),
        (2, (0, 2), (2, 2), Outcome.INCONCLUSIVE),
        (1, (0, 6), (6, 6), Outcome.NOT_ENOUGH_CASES),
        (0, (0, 0), (0, 0), Outcome.NOT_ENOUGH_CASES),
        (5, (3, 15), (14, 15), Outcome.IMPROVED),
    ],
)
def test_outcome(
    cases: int, without: tuple[int, int], with_rule: tuple[int, int], outcome: Outcome
) -> None:
    assert decide(cases, ArmCount(*without), ArmCount(*with_rule)) is outcome
