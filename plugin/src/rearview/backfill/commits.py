"""Infers the commit behind past prompts from branch and time."""

from itertools import groupby
from pathlib import Path

from rearview.git_state import BranchHistory, GitPrecision, GitState
from rearview.storage.git_snapshots import GitSnapshotRepository


def infer_commits(snapshots: GitSnapshotRepository) -> int:
    """Fill gaps left by backfill and return how many commits were found."""
    found = 0
    missing = snapshots.prompts_without_snapshot()
    for (project, branch), prompts in groupby(missing, key=lambda p: (p.project, p.branch)):
        history = BranchHistory(Path(project), branch)
        for prompt in prompts:
            commit = history.commit_at(prompt.occurred_at)
            found += commit is not None
            # A failed guess is stored too, so that the next run does not repeat it.
            precision = GitPrecision.INFERRED if commit else GitPrecision.UNKNOWN
            state = GitState(precision, commit=commit, branch=branch)
            snapshots.record(prompt.session_id, prompt.occurred_at, state)
    return found
