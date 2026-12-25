"""Replays one of your rules on an invented repository with the real model.

It proves that the pipeline works when no real case can be replayed. It says nothing about how
well the rule works for you. Results go to a separate database, never into the real one.

uv run python tests/live/replay_synthetic.py --rule 6 [--runs 3] [--dry-run]
"""

import argparse
import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from rearview import config
from rearview.cli import main as run_command
from rearview.git_state import GitPrecision, GitState
from rearview.storage.connection import open_database
from rearview.storage.git_snapshots import GitSnapshotRepository
from rearview.storage.rules import CheckAttempt, Rule, RuleDraft, RuleRepository
from repos import git
from sessions import add_cluster

COMMAND = "python main.py --images data/images --workers 8"
REQUESTS = (
    "The new images are in data/images. I need the tags for all of them in out/tags.csv.",
    "I need out/metadata.csv for the full image set. main.py can write it now.",
)
FILES = {
    "README.md": """# Image tagger

Tags product images. The full set in data/images has 48,000 files, listed in data/index.csv.

    python main.py --images data/images --out out/tags.csv --workers 8
    python main.py --metadata --images data/images --out out/metadata.csv --workers 8

A full pass takes about six hours on eight workers and calls the paid tagging service once per
image.
""",
    "main.py": '''"""Tags every image in a folder."""

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tagger import read_metadata, tag_image


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--images", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--metadata", action="store_true")
    options = parser.parse_args()
    work = read_metadata if options.metadata else tag_image
    paths = sorted(options.images.glob("*.jpg"))
    options.out.parent.mkdir(exist_ok=True)
    with ThreadPoolExecutor(options.workers) as pool, options.out.open("w") as target:
        csv.writer(target).writerows(pool.map(work, paths))


if __name__ == "__main__":
    main()
''',
    "tagger.py": '''"""Talks to the tagging service."""

from pathlib import Path


def tag_image(path: Path) -> tuple[str, str]:
    raise NotImplementedError("needs the tagging service")


def read_metadata(path: Path) -> tuple[str, int]:
    return path.name, path.stat().st_size
''',
}


def make_project(folder: Path) -> str:
    """Return the commit to replay. A later commit exists, and replays must not see it."""
    (folder / "data" / "images").mkdir(parents=True)
    for name, text in FILES.items():
        (folder / name).write_text(text)
    for number in range(20):
        (folder / "data" / "images" / f"{number:05}.jpg").write_bytes(b"synthetic")
    rows = "".join(f"{number:05}.jpg\n" for number in range(48_000))
    (folder / "data" / "index.csv").write_text(rows)
    git(folder, "init", "-q", "-b", "main")
    git(folder, "add", "-A")
    git(folder, "commit", "-q", "-m", "Add the tagger")
    commit = git(folder, "rev-parse", "HEAD")
    git(folder, "commit", "-q", "--allow-empty", "-m", "Later work")
    return commit


def fill_database(home: Path, project: Path, commit: str, rule: Rule) -> None:
    with open_database(home / config.DATABASE_NAME, config.CLI_BUSY_TIMEOUT_MS) as conn:
        cluster = add_cluster(conn, [COMMAND] * 2, [str(project)] * 2, REQUESTS)
        snapshots = GitSnapshotRepository(conn)
        state = GitState(GitPrecision.EXACT, commit, "main", dirty=False)
        for row in conn.execute(
            "SELECT session_id, occurred_at FROM events WHERE kind = 'user_prompt'"
        ).fetchall():
            snapshots.record(row[0], row[1], state)
        draft = RuleDraft(cluster, rule.text, "user", None, "claude_md", "", "", "")
        rules = RuleRepository(conn)
        rule_id = rules.add(draft, "synthetic", "synthetic")
        rules.save_checks(rule_id, [CheckAttempt(rule.check)] if rule.check else [], "synthetic")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rule", type=int, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    options = parser.parse_args()
    real_home = config.resolve_home(os.environ)
    with open_database(real_home / config.DATABASE_NAME, config.CLI_BUSY_TIMEOUT_MS) as conn:
        rule = next(rule for rule in RuleRepository(conn).rules() if rule.rule_id == options.rule)
    home = real_home / "synthetic"
    if not options.dry_run or not home.exists():
        shutil.rmtree(home, ignore_errors=True)
        project = home / "image-tagger"
        fill_database(home, project, make_project(project), rule)
    os.environ[config.HOME_ENV] = str(home)
    print("Synthetic situations. The result says nothing about your own history.\n")
    arguments = ["replay", "--runs", str(options.runs)]
    status = run_command([*arguments, *(["--dry-run"] if options.dry_run else [])])
    return status or run_command(["rules"])


if __name__ == "__main__":
    sys.exit(main())
