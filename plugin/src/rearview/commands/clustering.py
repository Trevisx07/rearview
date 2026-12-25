"""cluster and clusters."""

import argparse
import sqlite3

from rearview import config, theme
from rearview.commands.console import (
    CommandError,
    data_dir,
    existing_database,
    paint,
    plural,
    print_note,
)
from rearview.judge import PROMPT_VERSION
from rearview.settings import load_settings
from rearview.storage.clusters import ClusterRepository


def cluster(_arguments: argparse.Namespace) -> int:
    try:
        # Imported here because it loads numpy, scikit-learn and onnxruntime, which are optional.
        from rearview.clustering import (  # noqa: PLC0415
            FastEmbedEmbedder,
            HdbscanClusterer,
            update_clusters,
        )
    except ImportError as error:
        raise CommandError(
            "Clustering needs the cluster extra. Run uv sync --extra cluster in the plugin folder."
        ) from error
    home = data_dir()
    minimum = load_settings(home).min_cluster_size
    with existing_database() as conn:
        result = update_clusters(
            _repository(conn),
            FastEmbedEmbedder(home / config.MODELS_DIR_NAME),
            HdbscanClusterer(minimum),
        )
    print(
        f"{plural(result.clusters, 'cluster')} from {plural(result.corrections, 'correction')} "
        f"with a rule, {result.unclustered:,} unclustered."
    )
    if result.corrections < minimum:
        print_note(f"Too few corrections to cluster yet. At least {minimum} are needed.")
    return 0


def clusters(_arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        found = _repository(conn).active()
    if not found:
        raise CommandError(f"No clusters. Run {config.PRODUCT_NAME} cluster first.")
    for item in found:
        print(f"\n{item.cluster_id:>4}  {paint(item.medoid_rule, theme.AMBER)}")
        print(
            f"      {plural(item.size, 'correction')}, {item.first_at[:10]} to {item.last_at[:10]}"
        )
        for project, count in item.projects:
            print_note(f"      {count:>3}  {project}")
    return 0


def _repository(conn: sqlite3.Connection) -> ClusterRepository:
    return ClusterRepository(conn, load_settings(data_dir()).judge_model, PROMPT_VERSION)
