import sqlite3
from collections import Counter
from collections.abc import Iterator

import pytest

from factories import make_event
from rearview.evaluation import LabelSession, draw_sample, evaluate, wilson_interval
from rearview.evaluation.report import Proportion
from rearview.storage.candidates import Candidate, CandidateRepository
from rearview.storage.events import EventRepository
from rearview.storage.labels import EvaluatedCase, JudgedCandidate, LabelRepository
from rearview.storage.verdicts import Verdict, VerdictRepository


@pytest.mark.parametrize(
    ("successes", "total", "expected"),
    [
        (8, 10, (0.490, 0.943)),
        (0, 10, (0.0, 0.278)),
        (10, 10, (0.722, 1.0)),
        (45, 50, (0.786, 0.957)),
    ],
)
def test_wilson_interval_matches_published_values(
    successes: int, total: int, expected: tuple[float, float]
) -> None:
    assert wilson_interval(successes, total) == pytest.approx(expected, abs=0.001)


def test_interval_without_data_is_everything() -> None:
    assert wilson_interval(0, 0) == (0.0, 1.0)


def pool(**sizes: int) -> list[JudgedCandidate]:
    found = []
    for name, size in sizes.items():
        heuristic, verdict = name.rsplit("_", 1)
        found += [
            JudgedCandidate(f"{name}{n}", (heuristic,), verdict == "yes") for n in range(size)
        ]
    return found


def test_sample_covers_every_stratum_before_filling_up() -> None:
    sample = draw_sample(pool(pushback_yes=100, pushback_no=100, denial_yes=3, denial_no=2), 25)
    counts = Counter(item.stratum for item in sample)
    assert len(sample) == 25
    assert counts == {
        "pushback/yes": 10,
        "pushback/no": 10,
        "denial/yes": 3,
        "denial/no": 2,
    }


def test_weights_undo_the_balancing() -> None:
    candidates = pool(pushback_yes=100, denial_no=4)
    sample = draw_sample(candidates, 8)
    assert sum(item.weight for item in sample) == pytest.approx(len(candidates))


def test_rare_heuristic_decides_the_stratum() -> None:
    both = JudgedCandidate("x", ("pushback", "denial"), True)
    sample = draw_sample([both, *pool(pushback_yes=5)], 10)
    assert {item.stratum for item in sample if item.candidate_id == "x"} == {"denial/yes"}


def test_sample_is_reproducible_and_never_too_big() -> None:
    candidates = pool(pushback_yes=9, denial_no=9)
    assert draw_sample(candidates, 6) == draw_sample(list(reversed(candidates)), 6)
    assert len(draw_sample(candidates, 50)) == 18


@pytest.fixture
def labels(connection: sqlite3.Connection) -> LabelRepository:
    EventRepository(connection).record([make_event()])
    candidates = [
        Candidate(f"c{n}", "2026-12-01T00:00:00.000Z", f"window {n}", f"h{n}", {"pushback": 1})
        for n in range(4)
    ]
    CandidateRepository(connection).replace("session-1", candidates, "f")
    verdicts = VerdictRepository(connection, "haiku", "v")
    verdicts.save(
        [Verdict(f"h{n}", n < 2, 0.77, "tooling", "did", "wanted", True, "RULE") for n in range(4)]
    )
    return LabelRepository(connection, "haiku", "v")


def label(labels: LabelRepository, *answers: str, size: int = 50) -> list[str]:
    replies: Iterator[str] = iter(answers)
    shown: list[str] = []
    LabelSession(labels, ask=lambda _prompt: next(replies), show=shown.append).run(size)
    return shown


def test_labelling_hides_everything_the_judge_said(labels: LabelRepository) -> None:
    shown = "\n".join(label(labels, "y", "n", "s", "y"))
    assert all(f"window {n}" in shown for n in range(4))
    for hint in ("RULE", "tooling", "0.77", "pushback", "wanted"):
        assert hint not in shown


def test_labelling_resumes_where_it_stopped(labels: LabelRepository) -> None:
    label(labels, "y", "q")
    assert labels.progress() == (1, 4)
    shown = "\n".join(label(labels, "n", "n", "n"))
    assert labels.progress() == (4, 4)
    assert shown.count("window ") == 3


def test_unclear_answer_is_asked_again(labels: LabelRepository) -> None:
    label(labels, "maybe", "", "YES", "q")
    assert labels.progress() == (1, 4)


def test_closed_input_stops_quietly(labels: LabelRepository) -> None:
    def closed(_prompt: str) -> str:
        raise EOFError

    LabelSession(labels, ask=closed, show=lambda _text: None).run(50)
    assert labels.progress() == (0, 4)


def test_labelled_candidate_survives_new_detection(
    connection: sqlite3.Connection, labels: LabelRepository
) -> None:
    label(labels, "y", "q")
    CandidateRepository(connection).replace("session-1", [], "g")
    assert connection.execute("SELECT count(*) FROM candidates").fetchone()[0] == 1
    assert labels.progress() == (1, 1)


def case(label: bool, predicted: bool, weight: float = 1, *names: str) -> EvaluatedCase:
    return EvaluatedCase(label, predicted, weight, names or ("pushback",))


def test_precision_and_recall() -> None:
    cases = [case(True, True)] * 6 + [case(False, True)] * 2 + [case(True, False)] * 3
    report = evaluate([*cases, case(False, False)])
    assert report.overall.precision == Proportion(6, 8)
    assert report.overall.recall == Proportion(6, 9)
    assert report.labelled == 12


def test_weighted_estimate_reflects_the_whole_pool() -> None:
    report = evaluate([case(True, True, 9), case(False, True, 1), case(True, False, 1)])
    assert report.overall.precision == Proportion(1, 2)
    assert report.weighted_precision == pytest.approx(0.9)
    assert report.weighted_recall == pytest.approx(0.9)


def test_breakdown_counts_a_case_under_each_heuristic() -> None:
    both = case(True, True, 1, "pushback", "denial")
    report = evaluate([both, case(False, True, 1, "pushback")])
    assert report.by_heuristic["denial"].precision == Proportion(1, 1)
    assert report.by_heuristic["pushback"].precision == Proportion(1, 2)


def test_skipped_answers_are_left_out(labels: LabelRepository) -> None:
    label(labels, "y", "y", "s", "s")
    assert len(labels.evaluated()) == 2


def test_going_back_changes_the_previous_answer(labels: LabelRepository) -> None:
    shown = "\n".join(label(labels, "y", "b", "n", "q"))
    assert labels.progress() == (1, 4)
    assert shown.count("1 of 4") == 2
    assert "Current answer: yes" in shown
    assert not labels.evaluated()[0].label


def test_an_answer_can_be_changed_by_number(labels: LabelRepository) -> None:
    label(labels, "y", "y", "y", "y")
    shown: list[str] = []
    session = LabelSession(labels, ask=lambda _prompt: "n", show=shown.append)
    assert session.change(3)
    assert [case.label for case in labels.evaluated()] == [True, True, False, True]
    assert "3 of 4" in "\n".join(shown)


def test_quitting_a_change_keeps_the_answer(labels: LabelRepository) -> None:
    label(labels, "y", "q")
    assert LabelSession(labels, ask=lambda _prompt: "q", show=lambda _text: None).change(1)
    assert labels.evaluated()[0].label


@pytest.mark.parametrize("number", [0, 5])
def test_changing_an_unknown_number_is_reported(labels: LabelRepository, number: int) -> None:
    label(labels, "q")
    assert not LabelSession(labels, ask=input, show=print).change(number)
