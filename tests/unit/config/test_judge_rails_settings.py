"""The judge rails' settings (ADR 0025): off by default, and gated by the lecturer's approval."""

from pathlib import Path

import pytest

from hw_checker.config.errors import ConfigurationError
from hw_checker.config.settings import JudgeRailsSettings, Settings, load_settings

APPROVED = "llm:\n  provider: copilot\n  student_code_approved: true\n"


def _load(tmp_path: Path, yaml_text: str) -> Settings:
    config = tmp_path / "config.yaml"
    config.write_text(yaml_text, encoding="utf-8")
    return load_settings(config_path=config, env_path=tmp_path / ".env")


def test_the_defaults() -> None:
    rails = JudgeRailsSettings()

    assert rails.enabled is False
    assert (rails.max_review_chars, rails.max_file_chars) == (50_000, 12_000)
    assert rails.source_suffixes == (".cs", ".csproj")
    assert (rails.reply_attempts, rails.max_findings_per_repo) == (2, 20)
    assert rails.skip_dirs == Settings().fixer.skip_dirs
    assert rails.ignored_globs == Settings().fixer.ignored_globs


def test_enabling_without_the_lecturers_approval_stops_startup(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"judge_rails\.enabled.*lecturer's approval"):
        _load(tmp_path, "judge_rails:\n  enabled: true\n")


def test_enabling_with_the_approval_passes(tmp_path: Path) -> None:
    settings = _load(tmp_path, "judge_rails:\n  enabled: true\n" + APPROVED)

    assert settings.judge_rails.enabled


def test_an_unknown_key_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="judge_rails"):
        _load(tmp_path, "judge_rails:\n  enable: true\n")


@pytest.mark.parametrize(
    "line", ["reply_attempts: 0", "reply_attempts: 6", "max_findings_per_repo: 0"]
)
def test_limits_are_bounded(tmp_path: Path, line: str) -> None:
    with pytest.raises(ConfigurationError, match="judge_rails"):
        _load(tmp_path, f"judge_rails:\n  {line}\n")
