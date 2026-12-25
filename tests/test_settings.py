from pathlib import Path

import pytest

from rearview.config import SETTINGS_NAME, ConfigError
from rearview.settings import Settings, load_settings


def test_defaults_apply_without_a_file(tmp_path: Path) -> None:
    assert load_settings(tmp_path) == Settings()
    assert Settings().use_api_key is False


def test_file_overrides_defaults(tmp_path: Path) -> None:
    (tmp_path / SETTINGS_NAME).write_text('judge_model = "sonnet"\nmax_calls_per_run = 3\n')
    settings = load_settings(tmp_path)
    assert (settings.judge_model, settings.max_calls_per_run) == ("sonnet", 3)


@pytest.mark.parametrize(
    "content",
    ["judge_modle = 'x'", "max_calls_per_run = 'many'", "use_api_key = 1", "judge_batch_size = 0"],
)
def test_mistakes_are_reported_by_name(tmp_path: Path, content: str) -> None:
    (tmp_path / SETTINGS_NAME).write_text(content)
    with pytest.raises(ConfigError, match=content.split(" ", maxsplit=1)[0]):
        load_settings(tmp_path)
