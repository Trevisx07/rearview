"""propose, replay and rules."""

import argparse
import os
from functools import partial

from rearview import config
from rearview.commands.console import data_dir, existing_database, plural
from rearview.commands.models import make_client, readable_errors
from rearview.proposals import propose as write_rules
from rearview.proposals import read_instructions
from rearview.settings import load_settings
from rearview.storage.moments import session_moments
from rearview.storage.rules import RuleRepository


def propose(_arguments: argparse.Namespace) -> int:
    home = data_dir()
    settings = load_settings(home)
    with existing_database() as conn, readable_errors():
        repository = RuleRepository(conn)
        user_dir = config.claude_config_dir(os.environ)
        result = write_rules(
            repository,
            partial(session_moments, conn),
            partial(read_instructions, user_dir=user_dir),
            make_client(conn, home, settings),
            model=settings.writer_model,
            min_cluster_size=settings.min_cluster_size,
        )
    print(
        f"Proposed {plural(result.proposed, 'rule')} for "
        f"{plural(result.clusters, 'cluster')} without one."
    )
    if result.proposed:
        print(f"Run {config.PRODUCT_NAME} rules to read them.")
    return 0
