import os
import sqlite3
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import numpy as np
import pytest

from factories import make_event
from rearview.clustering import (
    Consolidator,
    Embedder,
    FastEmbedEmbedder,
    HdbscanClusterer,
    Matrix,
    loosest_safe_limit,
    match_clusters,
    sweep_limits,
    update_clusters,
)
from rearview.jsontypes import JsonObject, JsonValue
from rearview.llm import LlmRequest
from rearview.storage.candidates import Candidate, CandidateRepository
from rearview.storage.clusters import ClusterRepository
from rearview.storage.consolidations import ConsolidationRepository
from rearview.storage.events import EventRepository
from rearview.storage.verdicts import Verdict, VerdictRepository

TOPICS = {"bun": 0, "tests": 1, "push": 2}


class FakeEmbedder:
    """Places each rule near the axis of its topic, or on an axis of its own."""

    model = "fake"
    dimension = 32

    def __init__(self) -> None:
        self.embedded: list[str] = []

    def embed(self, texts: Sequence[str]) -> Matrix:
        self.embedded += texts
        matrix = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            topic = next((axis for word, axis in TOPICS.items() if word in text), None)
            matrix[row, 10 + sum(map(ord, text)) % 20 if topic is None else topic] = 1
            matrix[row, 5] = (len(text) % 7) / 100
        lengths = np.linalg.norm(matrix, axis=1, keepdims=True)
        return np.asarray(matrix / lengths, dtype=np.float32)


class Corrections:
    """Adds judged corrections, one per rule, to a database."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self.conn = conn
        self.count = 0

    def add(self, *rules: str, project: str = "/work/demo") -> None:
        session = f"s{self.count}"
        event = make_event(record_id=session, session_id=session, project=project)
        EventRepository(self.conn).record([event])
        verdicts, candidates = [], []
        for rule in rules:
            key = f"c{self.count:03}"
            when = f"2026-12-{self.count + 1:02}T00:00:00.000Z"
            candidates.append(Candidate(key, when, f"w {key}", key, {"pushback": 1}))
            verdicts.append(
                Verdict(key, bool(rule), 0.9, "tooling", "did", "wanted", bool(rule), rule)
            )
            self.count += 1
        CandidateRepository(self.conn).replace(session, candidates, "f")
        VerdictRepository(self.conn, "haiku", "v").save(verdicts)


BUN = ("Use bun, not npm", "Use bun instead of npm", "Install with bun, never npm")
TESTS = ("Run the tests before finishing", "Always run tests", "Run tests first")


@pytest.fixture
def corrections(connection: sqlite3.Connection) -> Corrections:
    return Corrections(connection)


class Clusters(ClusterRepository):
    """The repository together with the store for model answers."""

    def __init__(self, conn: sqlite3.Connection) -> None:
        super().__init__(conn, "haiku", "v")
        self.answers = ConsolidationRepository(conn, "sonnet", "c1")


@pytest.fixture
def clusters(connection: sqlite3.Connection) -> Clusters:
    return Clusters(connection)


class ScriptedModel:
    """Answers a consolidation with fixed groups and counts the calls."""

    def __init__(self, *groups: dict[str, JsonValue]) -> None:
        self.answer: JsonObject = {"groups": list(groups)}
        self.prompts: list[str] = []

    def complete(self, request: LlmRequest) -> JsonObject:
        self.prompts.append(request.prompt)
        return self.answer


def update(
    clusters: Clusters,
    embedder: Embedder | None = None,
    model: ScriptedModel | None = None,
) -> tuple[int, int, int]:
    consolidator = Consolidator(clusters.answers, model)
    clusterer = HdbscanClusterer(3, 0.7)
    result = update_clusters(clusters, embedder or FakeEmbedder(), clusterer, consolidator, 3)
    return result.corrections, result.clusters, result.unclustered


def test_same_mistake_lands_in_one_cluster(corrections: Corrections, clusters: Clusters) -> None:
    corrections.add(*BUN, *TESTS, "Something else entirely", "")
    assert update(clusters) == (7, 2, 1)
    found = clusters.active()
    assert sorted(cluster.size for cluster in found) == [3, 3]
    assert {cluster.medoid_rule in BUN for cluster in found} == {True, False}


def test_projects_and_dates_are_kept(corrections: Corrections, clusters: Clusters) -> None:
    corrections.add(BUN[0], project="/work/a")
    corrections.add(BUN[1], BUN[2], *TESTS, project="/work/b")
    update(clusters)
    [bun] = [cluster for cluster in clusters.active() if cluster.medoid_rule in BUN]
    assert dict(bun.projects) == {"/work/b": 2, "/work/a": 1}
    assert (bun.first_at[:10], bun.last_at[:10]) == ("2026-12-01", "2026-12-03")


def test_cluster_keeps_its_id_as_it_grows(corrections: Corrections, clusters: Clusters) -> None:
    corrections.add(*BUN, *TESTS)
    update(clusters)
    before = {"bun" in cluster.medoid_rule: cluster.cluster_id for cluster in clusters.active()}
    corrections.add(
        "Always use bun here", *("Never push alone", "Ask before you push", "Do not push")
    )
    update(clusters)
    after = {"bun" in cluster.medoid_rule: cluster.cluster_id for cluster in clusters.active()}
    assert after[True] == before[True]
    assert len(clusters.active()) == 3


def test_rerun_changes_nothing_and_embeds_nothing(
    connection: sqlite3.Connection, corrections: Corrections, clusters: Clusters
) -> None:
    corrections.add(*BUN, *TESTS, BUN[0])
    embedder = FakeEmbedder()
    update(clusters, embedder)
    assert len(embedder.embedded) == 6
    before = clusters.active(), connection.execute("SELECT count(*) FROM clusters").fetchone()[0]
    update(clusters, embedder)
    after = clusters.active(), connection.execute("SELECT count(*) FROM clusters").fetchone()[0]
    assert len(embedder.embedded) == 6
    assert before == after


@pytest.mark.parametrize("rules", [(), ("Use bun, not npm",), BUN[:2]])
def test_too_few_corrections_is_not_an_error(
    corrections: Corrections, clusters: Clusters, rules: tuple[str, ...]
) -> None:
    corrections.add(*rules)
    assert update(clusters) == (len(rules), 0, len(rules))


def test_cluster_that_vanishes_comes_back_with_its_id(
    connection: sqlite3.Connection, corrections: Corrections, clusters: Clusters
) -> None:
    corrections.add(*BUN, *TESTS)
    update(clusters)
    before = clusters.active()
    connection.execute("UPDATE verdicts SET generalizable = 0")
    assert update(clusters) == (0, 0, 0)
    assert clusters.active() == []
    connection.execute("UPDATE verdicts SET generalizable = 1")
    update(clusters)
    assert clusters.active() == before


def around(axis: int, count: int, lean: float = 0.3) -> list[list[float]]:
    """Unit vectors close to one axis, each leaning towards a direction of its own."""
    rows = np.zeros((count, 40))
    rows[:, axis] = 1
    rows[range(count), range(20, 20 + count)] = lean
    return [list(row / np.linalg.norm(row)) for row in rows]


def scattered(count: int) -> list[list[float]]:
    return [list(row) for row in np.eye(40)[10 : 10 + count]]


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        (around(0, 5), [5]),
        (around(0, 1) * 3, [3]),
        (around(0, 5) + scattered(8), [5]),
        (around(0, 5) + around(1, 4) + scattered(8), [4, 5]),
        (scattered(8), []),
        (around(0, 5) + around(1, 5, lean=1) + scattered(8), [5]),
    ],
    ids=[
        "one topic",
        "identical",
        "one topic and noise",
        "two topics and noise",
        "only noise",
        "loose",
    ],
)
def test_hdbscan_finds_the_topics(rows: list[list[float]], expected: list[int]) -> None:
    labels = HdbscanClusterer(3, 0.7).cluster(np.array(rows, dtype=np.float32))
    assert sorted(Counter(label for label in labels if label >= 0).values()) == expected


def test_sweep_reports_each_limit_and_picks_the_loosest_safe_one() -> None:
    vectors = np.array(around(0, 5) + around(1, 4) + scattered(8), dtype=np.float32)
    rows = sweep_limits(vectors, [0.1, 0.5, 1.45], 3)
    assert [row.sizes for row in rows] == [(), (5, 4), (5, 4)]
    assert [row.noise for row in rows] == [17, 8, 8]
    assert rows[0].chance_members == 0
    assert rows[2].chance_members == pytest.approx(16)
    assert loosest_safe_limit(rows) == 0.1
    assert loosest_safe_limit([]) is None


def test_model_files_stay_in_the_cache_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hugging Face reads its folder once, on import, so it must be set before that."""
    seen: list[str | None] = []

    class FakeFastEmbed(ModuleType):
        def __getattr__(self, name: str) -> object:
            seen.append(os.environ.get("HF_HOME"))
            return lambda *_args, **_options: FakeEmbedder()

    monkeypatch.setenv("HF_HOME", "/somewhere/else")
    monkeypatch.setitem(sys.modules, "fastembed", FakeFastEmbed("fastembed"))
    vectors = FastEmbedEmbedder(tmp_path).embed(["Use bun"])
    assert set(seen) == {str(tmp_path)}
    assert np.linalg.norm(vectors[0]) == pytest.approx(1)


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [
        ([{1, 2, 3, 4}], {7: {1, 2, 3}}, [7]),
        ([{1, 2, 3}, {4, 5}], {7: {1, 2, 3, 4, 5}}, [7, None]),
        ([{1, 2, 3, 4, 5}], {7: {1, 2, 3}, 8: {4, 5}}, [7]),
        ([{1, 8, 9}], {7: {1, 2, 3}}, [None]),
        ([{4, 5}, {1, 2}], {7: {1, 2}, 8: {4, 5}}, [8, 7]),
    ],
)
def test_matching_by_overlap(
    new: list[set[int]], old: dict[int, set[int]], expected: list[int | None]
) -> None:
    def names(numbers: set[int]) -> frozenset[str]:
        return frozenset(str(number) for number in numbers)

    found = match_clusters([names(group) for group in new], {k: names(v) for k, v in old.items()})
    assert found == expected


ODD = ("Prefer the fast package manager", "Yarn is not used here", "Keep replies short")


def group(cluster: int, rules: list[JsonValue], reason: str = "why") -> dict[str, JsonValue]:
    return {"cluster": cluster, "rules": rules, "reason": reason}


def test_model_adds_loose_rules_to_a_cluster_with_a_reason(
    connection: sqlite3.Connection, corrections: Corrections, clusters: Clusters
) -> None:
    corrections.add(*BUN, *TESTS, *ODD)
    update(clusters)
    before = {c.cluster_id for c in clusters.active()}
    model = ScriptedModel(group(1, [2, 3], "about packages"))
    update(clusters, model=model)
    assert {c.cluster_id for c in clusters.active()} == before
    assert sorted((c.size, c.added_by_model) for c in clusters.active()) == [(3, 0), (5, 2)]
    rows = connection.execute("SELECT DISTINCT reason FROM cluster_members WHERE reason <> ''")
    assert [row[0] for row in rows] == ["about packages"]
    assert all(rule in model.prompts[0] for rule in ODD)


def test_model_forms_a_new_group_only_if_it_is_large_enough(
    corrections: Corrections, clusters: Clusters
) -> None:
    corrections.add(*BUN, *TESTS, *ODD)
    assert update(clusters, model=ScriptedModel(group(0, [1, 2]))) == (9, 2, 3)


def test_model_forms_a_new_group(corrections: Corrections, clusters: Clusters) -> None:
    corrections.add(*BUN, *TESTS, *ODD)
    assert update(clusters, model=ScriptedModel(group(0, [1, 2, 3]))) == (9, 3, 0)


def test_model_cannot_merge_clusters_or_use_a_rule_twice(
    corrections: Corrections, clusters: Clusters
) -> None:
    corrections.add(*BUN, *TESTS, *ODD)
    model = ScriptedModel(
        group(1, [1, 1]), group(2, [1, 99, 0]), group(7, [2]), {"cluster": "x"}, group(2, [])
    )
    assert update(clusters, model=model) == (9, 2, 2)


def test_same_question_is_asked_once_and_the_answer_is_kept_without_the_model(
    corrections: Corrections, clusters: Clusters
) -> None:
    corrections.add(*BUN, *TESTS, *ODD)
    model = ScriptedModel(group(0, [1, 2, 3]))
    update(clusters, model=model)
    first = clusters.active()
    update(clusters, model=model)
    update(clusters)
    assert len(model.prompts) == 1
    assert clusters.active() == first


def test_earlier_answer_still_applies_after_new_corrections(
    corrections: Corrections, clusters: Clusters
) -> None:
    corrections.add(*BUN, *TESTS, *ODD)
    update(clusters, model=ScriptedModel(group(1, [2])))
    corrections.add("A brand new thought", ODD[0])
    found = {c.medoid_rule: c for c in clusters.active()}
    update(clusters)
    assert {c.cluster_id for c in clusters.active()} == {c.cluster_id for c in found.values()}
    assert sum(c.added_by_model for c in clusters.active()) == 2
