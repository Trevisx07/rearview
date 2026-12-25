"""cluster and clusters."""

import argparse
import sqlite3
from collections.abc import Sequence
from typing import TYPE_CHECKING

from rearview import config, theme
from rearview.commands.console import (
    CommandError,
    data_dir,
    existing_database,
    paint,
    print_note,
)
from rearview.commands.models import make_client, readable_errors
from rearview.judge import PROMPT_VERSION
from rearview.settings import load_settings
from rearview.storage.clusters import ClusterRepository
from rearview.storage.consolidations import ConsolidationRepository
from rearview.text import plural

if TYPE_CHECKING:
    from rearview.clustering import SweepRow


_SWEEP_LIMITS = (0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 1.0)


def cluster(arguments: argparse.Namespace) -> int:
    try:
        # Imported here because it loads numpy, scikit-learn and onnxruntime, which are optional.
        from rearview.clustering import (  # noqa: PLC0415
            CONSOLIDATION_VERSION,
            Consolidator,
            FastEmbedEmbedder,
            HdbscanClusterer,
            load_vectors,
            loosest_safe_limit,
            sweep_limits,
            update_clusters,
        )
    except ImportError as error:
        raise CommandError(
            "Clustering needs the cluster extra. Run uv sync --extra cluster in the plugin folder."
        ) from error
    home = data_dir()
    settings = load_settings(home)
    with existing_database() as conn, readable_errors():
        repository = _repository(conn)
        embedder = FastEmbedEmbedder(home / config.MODELS_DIR_NAME)
        if arguments.sweep:
            rules = [correction.rule for correction in repository.corrections()]
            vectors = load_vectors(repository, embedder, rules)
            rows = sweep_limits(vectors, _SWEEP_LIMITS, settings.min_cluster_size)
            _print_sweep(rows, loosest_safe_limit(rows))
            return 0
        store = ConsolidationRepository(conn, settings.writer_model, CONSOLIDATION_VERSION)
        client = make_client(conn, home, settings) if arguments.consolidate else None
        result = update_clusters(
            repository,
            embedder,
            HdbscanClusterer(settings.min_cluster_size, settings.cluster_distance),
            Consolidator(store, client),
            settings.min_cluster_size,
        )
    print(
        f"{plural(result.clusters, 'cluster')} from {plural(result.corrections, 'correction')} "
        f"with a rule, {result.unclustered:,} unclustered."
    )
    if result.added_by_model:
        print(f"{result.added_by_model:,} of the members were added by the model.")
    if result.corrections < settings.min_cluster_size:
        minimum = settings.min_cluster_size
        print_note(f"Too few corrections to cluster yet. At least {minimum} are needed.")
    return 0


def _print_sweep(rows: "Sequence[SweepRow]", pick: float | None) -> None:
    print("limit  clusters  unclustered  by chance  sizes")
    for row in rows:
        total = sum(row.sizes) + row.noise
        share = row.noise / total if total else 0
        sizes = ", ".join(map(str, row.sizes))
        print(
            f"{row.limit:>5.2f}  {len(row.sizes):>8}  {row.noise:>4} ({share:>4.0%})"
            f"  {row.chance_members:>9.2f}  {sizes}"
        )
    print_note(
        "By chance is how many unrelated rules a cluster should expect. The loosest limit "
        f"with at most one is {pick}. Set cluster_distance in {config.SETTINGS_NAME} to change it."
    )


def clusters(_arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        found = _repository(conn).active()
    if not found:
        raise CommandError(f"No clusters. Run {config.PRODUCT_NAME} cluster first.")
    for item in found:
        print(f"\n{item.cluster_id:>4}  {paint(item.medoid_rule, theme.AMBER)}")
        print(
            f"      {plural(item.size, 'correction')}, {item.first_at[:10]} to {item.last_at[:10]}"
            f"{f', {item.added_by_model} added by the model' if item.added_by_model else ''}"
        )
        for project, count in item.projects:
            print_note(f"      {count:>3}  {project}")
    return 0


def _repository(conn: sqlite3.Connection) -> ClusterRepository:
    return ClusterRepository(conn, load_settings(data_dir()).judge_model, PROMPT_VERSION)
