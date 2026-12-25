"""accept, reject, flag, apply and unapply."""

import argparse
import os
import sqlite3
from collections.abc import Callable
from functools import partial
from pathlib import Path

from rearview import config
from rearview.adoption import (
    BlockError,
    FileChange,
    FileChangedError,
    format_line,
    plan_change,
    remove_block,
    set_block,
    write_change,
)
from rearview.commands.console import (
    CommandError,
    confirm,
    data_dir,
    existing_database,
    print_note,
)
from rearview.commands.rule_text import print_title
from rearview.storage.adoption import AppliedFiles
from rearview.storage.rules import Rule, RuleRepository, RuleState


def accept(arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        rule = _decide(conn, arguments, RuleState.ACCEPTED)
        path = _accepted_file(rule)
        path.parent.mkdir(parents=True, exist_ok=True)
        if rule.kind == "skill":
            path.write_text(f"{rule.text}\n\n{rule.procedure}\n", encoding="utf-8")
            print(f"Accepted as a skill. The draft is in {path}. {config.PRODUCT_NAME} apply")
            print("does not write skills, so create it yourself.")
            return 0
        line, target = format_line(rule.text), target_file(rule)
        path.write_text(f"Add to {target}:\n\n{line}\n", encoding="utf-8")
    print(f"Accepted. Nothing was written to {target}.\n")
    print(line)
    print_note(f"\nAdd this line yourself, or run {config.PRODUCT_NAME} apply. Saved in {path}.")
    if rule.present_in:
        print_note(f"{rule.present_in} already asks for this: {rule.present_line}")
    return 0


def reject(arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        rule = _decide(conn, arguments, RuleState.REJECTED)
        _accepted_file(rule).unlink(missing_ok=True)
        print(f"Rejected rule {rule.rule_id}.")
        if AppliedFiles(conn).contains(target_file(rule)):
            print(f"Run {config.PRODUCT_NAME} apply to update {target_file(rule)}.")
    return 0


def flag(arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        rule = _find_rule(conn, arguments.rule)
        RuleRepository(conn).set_note(rule.rule_id, " ".join(arguments.note.split()))
    print(f"Rule {rule.rule_id} {'has a note now' if arguments.note else 'has no note now'}.")
    return 0


def apply(_arguments: argparse.Namespace) -> int:
    """Bring our block in every file in line with the accepted rules."""
    with existing_database() as conn:
        files = AppliedFiles(conn)
        wanted: dict[Path, list[str]] = {path: [] for path in files.paths()}
        for rule in RuleRepository(conn).rules():
            if rule.state is RuleState.ACCEPTED and rule.kind != "skill":
                wanted.setdefault(target_file(rule), []).append(rule.text)
        if not wanted:
            print(f"No accepted rules. Run {config.PRODUCT_NAME} accept first.")
        for path, rules in wanted.items():
            _change(files, path, partial(set_block, rules=rules), bool(rules))
    return 0


def unapply(_arguments: argparse.Namespace) -> int:
    with existing_database() as conn:
        files = AppliedFiles(conn)
        paths = files.paths()
        if not paths:
            print("No file holds a block of ours.")
        for path in paths:
            _change(files, path, remove_block, False)
    return 0


def target_file(rule: Rule) -> Path:
    folder = Path(rule.project) if rule.project else config.history_dir(data_dir(), os.environ)
    return folder / "CLAUDE.md"


def _change(files: AppliedFiles, path: Path, edit: Callable[[str], str], keeps_block: bool) -> None:
    if not path.parent.is_dir():
        raise CommandError(f"{path.parent} does not exist. Nothing was written.")
    try:
        change = plan_change(path, edit, delete_if_empty=files.was_created(path))
        if change.is_needed:
            _confirm_and_write(change)
        else:
            print(f"{path} is up to date.")
    except (BlockError, FileChangedError, UnicodeDecodeError) as error:
        raise CommandError(f"{path}: {error}") from error
    if keeps_block:
        files.add(path, was_created=change.before is None)
    else:
        files.remove(path)


def _confirm_and_write(change: FileChange) -> None:
    print(change.diff())
    if not confirm(f"\nWrite this to {change.path}?"):
        raise CommandError(f"Not confirmed. {change.path} was not changed.")
    backup = write_change(change, data_dir() / config.BACKUPS_DIR_NAME)
    print(f"Wrote {change.path}." if change.after is not None else f"Removed {change.path}.")
    if backup:
        print_note(f"The old version is in {backup}.")


def _decide(conn: sqlite3.Connection, arguments: argparse.Namespace, state: RuleState) -> Rule:
    rule = _find_rule(conn, arguments.rule)
    if state is RuleState.ACCEPTED:
        try:
            format_line(rule.text)
        except BlockError as error:
            raise CommandError(str(error)) from error
    RuleRepository(conn).decide(rule.rule_id, state, " ".join((arguments.reason or "").split()))
    print_title(rule)
    return rule


def _find_rule(conn: sqlite3.Connection, number: int) -> Rule:
    for rule in RuleRepository(conn).rules():
        if rule.rule_id == number:
            return rule
    raise CommandError(f"There is no rule with number {number}. Run {config.PRODUCT_NAME} rules.")


def _accepted_file(rule: Rule) -> Path:
    return data_dir() / config.ACCEPTED_DIR_NAME / f"rule-{rule.rule_id}.md"
