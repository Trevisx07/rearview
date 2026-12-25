"""demo."""

import argparse
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from rearview import config
from rearview.commands import clustering, judging, recording, replaying, reporting, rules
from rearview.commands.console import CommandError, data_dir, print_note
from rearview.demo import DemoError, prepare_demo

# Two mistakes, two situations each, two runs with and two without the rule.
_CASES = 2
_RUNS = 2

Step = Callable[[], int]


def demo(arguments: argparse.Namespace) -> int:
    """Run every stage on the example. Stages that are done already make no new model calls."""
    try:
        places = prepare_demo(data_dir())
    except DemoError as error:
        raise CommandError(str(error)) from error
    with _data_directory(places.home):
        for title, step in _steps(dry_run=arguments.dry_run):
            print(f"\n{title}")
            step()
    if arguments.dry_run:
        print_note(
            "\nDry run: no model was called. The full demo makes about 20 calls, "
            f"{2 * _CASES * _RUNS * 2} of them replays."
        )
        return 0
    print_note(f"\nEverything is in {places.root}. Delete that folder to start over.")
    return 0


def _steps(*, dry_run: bool) -> Iterator[tuple[str, Step]]:
    plain = argparse.Namespace()
    history = argparse.Namespace(project=None, since=None, dry_run=False)
    yield "Backfill: read the transcripts", lambda: recording.backfill(history)
    yield "Detect: find moments that may be corrections", lambda: judging.detect(plain)
    judged = argparse.Namespace(limit=None, dry_run=dry_run)
    yield "Judge: decide which are corrections", lambda: judging.judge(judged)
    if dry_run:
        return
    grouped = argparse.Namespace(consolidate=True, sweep=False)
    yield "Cluster: group corrections of the same kind", lambda: clustering.cluster(grouped)
    yield "Propose: write one rule per group", lambda: rules.propose(plain)
    replayed = argparse.Namespace(rule=None, cases=_CASES, runs=_RUNS, dry_run=False, keep=False)
    yield (
        "Replay: repeat the situations with and without the rule",
        (lambda: replaying.replay(replayed)),
    )
    text = argparse.Namespace(html=False, include_evidence=False)
    page = argparse.Namespace(html=True, include_evidence=False)
    yield "Report", lambda: reporting.report(text) or reporting.report(page)


@contextmanager
def _data_directory(home: Path) -> Iterator[None]:
    """Point every command at the demo, and back at the user's data afterwards."""
    before = os.environ.get(config.HOME_ENV)
    os.environ[config.HOME_ENV] = str(home)
    try:
        yield
    finally:
        if before is None:
            del os.environ[config.HOME_ENV]
        else:
            os.environ[config.HOME_ENV] = before
