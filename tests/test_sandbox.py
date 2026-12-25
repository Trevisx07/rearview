import hashlib
from pathlib import Path

import pytest

from rearview.replay.sandbox import DisposableSandbox
from rearview.replay.types import FileSource, GitSource, SandboxError
from repos import git, make_repo

DATES = ("2026-12-01T10:00:00Z", "2026-12-02T10:00:00Z")


def snapshot(folder: Path) -> dict[str, tuple[int, str]]:
    """Every file with its change time and content, including the .git folder."""
    return {
        str(path.relative_to(folder)): (
            path.lstat().st_mtime_ns,
            hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        for path in sorted(folder.rglob("*"))
        if path.is_file()
    }


@pytest.fixture
def source(tmp_path: Path) -> GitSource:
    first, _second = make_repo(tmp_path / "source", *DATES)
    git(tmp_path / "source", "remote", "add", "origin", "https://example.com/x.git")
    git(tmp_path / "source", "tag", "later")
    return GitSource(tmp_path / "source", "", first, "feature")


@pytest.fixture
def sandbox(tmp_path: Path) -> DisposableSandbox:
    return DisposableSandbox(tmp_path / "replays")


def commit_files(source: GitSource, files: dict[str, str]) -> GitSource:
    for name, text in files.items():
        path = source.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(source.repo, "add", "-A")
    git(source.repo, "commit", "-q", "-m", "more")
    return GitSource(source.repo, "", git(source.repo, "rev-parse", "HEAD"), "main")


def test_clone_stands_at_the_commit_without_remote_or_future(
    source: GitSource, sandbox: DisposableSandbox
) -> None:
    later = git(source.repo, "rev-parse", "later")
    with sandbox.open(source, None) as work:
        assert (work.root / "file.txt").read_text() == "0"
        assert git(work.root, "remote") == ""
        assert git(work.root, "for-each-ref", "--format=%(refname)") == "refs/heads/feature"
        assert git(work.root, "status", "--porcelain") == ""
        assert later not in git(
            work.root, "cat-file", "--batch-all-objects", "--batch-check=%(objectname)"
        )
        text = "".join(
            p.read_text(errors="ignore") for p in (work.root / ".git").glob("*[!x]") if p.is_file()
        )
        assert str(source.repo) not in text


def test_source_is_untouched_and_shares_no_files(
    source: GitSource, sandbox: DisposableSandbox
) -> None:
    before = snapshot(source.repo)
    with sandbox.open(source, "Use bun.") as work:
        inodes = {path.stat().st_ino for path in source.repo.rglob("*") if path.is_file()}
        assert not inodes & {p.stat().st_ino for p in work.root.rglob("*") if p.is_file()}
        (work.root / "file.txt").write_text("changed")
    assert snapshot(source.repo) == before


def test_clone_is_deleted_unless_kept(source: GitSource, tmp_path: Path) -> None:
    for keep in (False, True):
        with DisposableSandbox(tmp_path / "replays", keep=keep).open(source, None) as work:
            pass
        assert work.root.exists() == keep


def test_clone_is_deleted_after_a_failure(source: GitSource, sandbox: DisposableSandbox) -> None:
    with pytest.raises(KeyError), sandbox.open(source, None) as work:
        raise KeyError
    assert not work.root.exists()


def test_rule_is_added_to_the_existing_file_and_hidden_from_git(
    source: GitSource, sandbox: DisposableSandbox
) -> None:
    source = commit_files(source, {"CLAUDE.md": "# Mine\n"})
    with sandbox.open(source, "Use bun.") as work:
        assert work.rule_file == work.folder / "CLAUDE.md"
        text = work.rule_file.read_text()
        assert text.startswith("# Mine\n")
        assert "Use bun." in text
        assert git(work.root, "status", "--porcelain") == ""


def test_rule_file_is_created_and_hidden_from_git(
    source: GitSource, sandbox: DisposableSandbox
) -> None:
    with sandbox.open(source, "Use bun.") as work:
        assert "Use bun." in (work.folder / "CLAUDE.md").read_text()
        assert git(work.root, "status", "--porcelain") == ""


def test_new_rule_file_keeps_agents_md_in_effect(
    source: GitSource, sandbox: DisposableSandbox
) -> None:
    source = commit_files(source, {"AGENTS.md": "shared"})
    with sandbox.open(source, "Use bun.") as work:
        assert (work.folder / "CLAUDE.md").read_text().startswith("@AGENTS.md\n")


def test_rule_goes_through_no_link(source: GitSource, sandbox: DisposableSandbox) -> None:
    (source.repo / "CLAUDE.md").symlink_to("AGENTS.md")
    source = commit_files(source, {"AGENTS.md": "shared"})
    with sandbox.open(source, "Use bun.") as work:
        assert "shared" in (work.folder / "CLAUDE.md").read_text()
        assert (work.folder / "AGENTS.md").read_text() == "shared"


def test_settings_servers_and_links_that_leave_the_clone_are_removed(
    source: GitSource, sandbox: DisposableSandbox, tmp_path: Path
) -> None:
    (tmp_path / "private.txt").write_text("private")
    (source.repo / "out").symlink_to(tmp_path / "private.txt")
    (source.repo / "inside").symlink_to("file.txt")
    files = {".claude/settings.json": "{}", ".mcp.json": "{}", "sub/.claude/settings.json": "{}"}
    source = commit_files(source, files)
    with sandbox.open(source, None) as work:
        assert not any((work.root / name).exists() for name in files)
        assert not (work.root / "out").is_symlink()
        assert (work.root / "inside").read_text() == "1"
        assert git(work.root, "status", "--porcelain") == ""


def test_project_in_a_subfolder(source: GitSource, sandbox: DisposableSandbox) -> None:
    source = commit_files(source, {"app/main.py": "x"})
    source = GitSource(source.repo, "app", source.commit, "main")
    with sandbox.open(source, "Use bun.") as work:
        assert work.folder == work.root / "app"
        assert work.rule_file == work.folder / "CLAUDE.md"


def test_unknown_commit_is_an_error(
    source: GitSource, sandbox: DisposableSandbox, tmp_path: Path
) -> None:
    broken = GitSource(source.repo, "", "0" * 40, "main")
    with pytest.raises(SandboxError), sandbox.open(broken, None):
        pass
    assert list((tmp_path / "replays").iterdir()) == []


def test_files_are_written_into_a_repository_of_their_own(sandbox: DisposableSandbox) -> None:
    files = {"src/a.py": "one\r\ntwo", "CLAUDE.md": "# Mine\n"}
    with sandbox.open(FileSource("demo", files), "Use bun.") as work:
        assert work.root.name == "demo"
        assert (work.root / "src/a.py").read_bytes() == b"one\r\ntwo"
        assert (work.root / "CLAUDE.md").read_text().startswith("# Mine\n")
        assert "Use bun." in (work.root / "CLAUDE.md").read_text()
        assert Path(git(work.root, "rev-parse", "--show-toplevel")) == work.root
        assert git(work.root, "remote") == ""


def test_request_alone_gets_an_empty_folder(sandbox: DisposableSandbox) -> None:
    with sandbox.open(FileSource("demo", {}), None) as work:
        assert [path.name for path in work.root.iterdir()] == [".git"]
