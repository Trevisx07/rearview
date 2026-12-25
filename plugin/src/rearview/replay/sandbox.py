"""Makes a disposable copy of a project: a repository at one commit, or a set of files."""

import shutil
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path

from rearview.replay.git import GitError, git
from rearview.replay.types import GitSource, SandboxError, Source, Workspace

# These can start programs or widen permissions. The user's own Claude Code configuration may
# trust the folder above the copy, so the files must not be there at all.
_REMOVED = (".claude/settings.json", ".claude/settings.local.json", ".mcp.json")
_RULE_FILE = "CLAUDE.md"
_LINK_MODE = "120000"


class DisposableSandbox:
    """Fetches one commit into a new repository instead of cloning.

    The copy then has no remote, no later history that would give the answer away, and no
    files shared with the source.
    """

    def __init__(self, folder: Path, *, keep: bool = False) -> None:
        self._folder = folder
        self._keep = keep

    @contextmanager
    def open(self, source: Source, rule: str | None) -> Iterator[Workspace]:
        home = self._folder.resolve() / uuid.uuid4().hex[:12]
        root = home / (source.repo.name if isinstance(source, GitSource) else source.name)
        root.mkdir(parents=True)
        try:
            try:
                git(root, "init", "--quiet", "--template=")
                folder = root
                if isinstance(source, GitSource):
                    _copy_commit(source, root)
                    _remove_risky_files(root)
                    folder = root / source.subfolder
                else:
                    _write_files(source.files, root)
                rule_file = _write_rule(root, folder, rule) if rule else None
                _verify(root)
            except (GitError, OSError) as error:
                raise SandboxError(f"Could not copy the repository: {error}") from error
            yield Workspace(root, folder, home / "loaded.jsonl", rule_file)
        finally:
            if not self._keep:
                shutil.rmtree(home, ignore_errors=True)


def _write_files(files: Mapping[str, str], root: Path) -> None:
    """The copy keeps its empty repository. Without one, git would find the repository that the
    data directory may lie in, and Claude Code would show its history to the agent."""
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")


def _copy_commit(source: GitSource, root: Path) -> None:
    git(
        root,
        *("-c", "protocol.version=2", "fetch", "--quiet", "--no-tags", "--no-write-fetch-head"),
        *("--no-recurse-submodules", "--update-shallow", str(source.repo), source.commit),
    )
    git(root, "checkout", "--quiet", "-B", source.branch, source.commit, "--")


def _remove_risky_files(root: Path) -> None:
    for entry in git(root, "ls-files", "--stage", "-z").split("\0")[:-1]:
        details, name = entry.split("\t", 1)
        path = root / name
        leaves = details.startswith(_LINK_MODE) and not path.resolve().is_relative_to(root)
        if leaves or any(name == risky or name.endswith(f"/{risky}") for risky in _REMOVED):
            path.unlink(missing_ok=True)
            _hide_change(root, name)


def _write_rule(root: Path, folder: Path, rule: str) -> Path:
    """Add the rule to the project's CLAUDE.md. git status looks the same with and without it."""
    path = folder / _RULE_FILE
    name = path.relative_to(root).as_posix()
    if path.exists():
        text = path.read_text(encoding="utf-8")
        path.unlink()  # it may be a link to a file that must stay as it is
    else:
        # Claude Code reads AGENTS.md only if there is no CLAUDE.md.
        text = "@AGENTS.md\n" if (folder / "AGENTS.md").exists() else "# Instructions\n"
    path.write_text(f"{text.rstrip()}\n\n- {rule}\n", encoding="utf-8")
    if git(root, "ls-files", "--", name):
        _hide_change(root, name)
    else:
        exclude = root / ".git" / "info" / "exclude"
        exclude.parent.mkdir(exist_ok=True)
        exclude.write_text(f"/{name}\n", encoding="utf-8")
    return path


def _hide_change(root: Path, name: str) -> None:
    git(root, "update-index", "--skip-worktree", "--", name)


def _verify(root: Path) -> None:
    if git(root, "remote") or (root / ".git/objects/info/alternates").exists():
        raise SandboxError("The copy still points at another repository.")
