import pytest

from rearview.adoption.block import BlockError, remove_block, set_block

RULES = ["Use bun.", "Run the tests."]
TEXTS = ["", "x", "x\n", "x\n\n", "# Mine\r\n\r\n- a\r\n", "\ufeff# Mine\n", "é\n"]


@pytest.mark.parametrize("text", TEXTS)
def test_removing_the_block_restores_every_byte(text: str) -> None:
    assert remove_block(set_block(text, RULES)) == text


@pytest.mark.parametrize("text", TEXTS)
def test_setting_twice_equals_setting_once(text: str) -> None:
    once = set_block(set_block(text, ["Old."]), RULES)
    assert once == set_block(text, RULES)
    assert once.count("Use bun.") == 1
    assert "Old." not in once


def test_text_after_the_block_stays(text: str = "a\n") -> None:
    edited = set_block(text, RULES) + "added later\n"
    assert set_block(edited, ["New."]).endswith("added later\n")
    assert remove_block(edited) == "a\nadded later\n"


def test_block_is_marked_and_holds_one_line_per_rule() -> None:
    lines = set_block("a\n", RULES).splitlines()
    assert lines[2].startswith("<!-- rearview:begin")
    assert lines[3:5] == ["- Use bun.", "- Run the tests."]
    assert lines[5] == "<!-- rearview:end -->"


def test_line_endings_follow_the_file() -> None:
    assert "\n" not in set_block("a\r\n", RULES).replace("\r\n", "")


def test_no_rules_means_no_block() -> None:
    assert set_block(set_block("a\n", RULES), []) == "a\n"


@pytest.mark.parametrize(
    "text",
    [
        "<!-- rearview:begin -->\n- a\n",
        "<!-- rearview:end -->\n",
        "<!-- rearview:end -->\n<!-- rearview:begin -->\n",
        "<!-- rearview:begin -->\n<!-- rearview:end -->\n" * 2,
    ],
)
def test_damaged_markers_are_refused(text: str) -> None:
    for change in (remove_block, lambda text: set_block(text, RULES)):
        with pytest.raises(BlockError):
            change(text)


def test_rule_cannot_break_out_of_its_line() -> None:
    assert "- a b\n" in set_block("", ["a\n\nb"])
    with pytest.raises(BlockError):
        set_block("", ["a --> b"])
