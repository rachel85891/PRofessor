"""The judge rails' settings (ADR 0025): off by default, and gated by the lecturer's approval."""

from pathlib import Path

import pytest

from hw_checker import bootstrap
from hw_checker.config.errors import ConfigurationError
from hw_checker.config.settings import REPO_ROOT, JudgeRailsSettings, Settings, load_settings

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
    assert rails.judge_context_lines == 8
    assert rails.judge_max_file_chars == rails.max_file_chars == 12_000
    assert (rails.judge_max_context_chars, rails.judge_max_listed_files) == (20_000, 200)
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
    "line",
    [
        "reply_attempts: 0",
        "reply_attempts: 6",
        "max_findings_per_repo: 0",
        "judge_context_lines: -1",
        "judge_context_lines: 51",
        "judge_max_file_chars: 999",
        "judge_max_context_chars: 999",
        "judge_max_listed_files: 0",
    ],
)
def test_limits_are_bounded(tmp_path: Path, line: str) -> None:
    with pytest.raises(ConfigurationError, match="judge_rails"):
        _load(tmp_path, f"judge_rails:\n  {line}\n")


@pytest.mark.parametrize("lines", [0, 8, 50])
def test_the_judge_context_lines_accept_their_bounds(tmp_path: Path, lines: int) -> None:
    settings = _load(tmp_path, f"judge_rails:\n  judge_context_lines: {lines}\n")

    assert settings.judge_rails.judge_context_lines == lines


def test_the_new_judge_limits_accept_their_bounds(tmp_path: Path) -> None:
    text = (
        "judge_rails:\n  judge_max_file_chars: 1000\n"
        "  judge_max_context_chars: 1000\n  judge_max_listed_files: 1\n"
    )

    rails = _load(tmp_path, text).judge_rails

    assert (rails.judge_max_file_chars, rails.judge_max_context_chars) == (1000, 1000)
    assert rails.judge_max_listed_files == 1


def test_an_env_value_overrides_the_judge_view_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HW_CHECKER_JUDGE_RAILS__JUDGE_MAX_FILE_CHARS", "5000")

    settings = _load(tmp_path, "judge_rails:\n  judge_max_file_chars: 3000\n")

    assert settings.judge_rails.judge_max_file_chars == 5000


REAL_CONFIG_FIXER_CACHE_SALT = (
    "4d8fd64bf236fb70c58bd5300ff1f2d8f41fcc9ed0f91618bf6c0a7df326b15a"  # pragma: allowlist secret
)


def test_the_repos_config_yaml_keeps_the_fixer_cache_salt() -> None:
    """A key under `judge_rails` is not an `llm` or fixer setting: the cached fixer replies
    stay valid."""
    settings = load_settings(config_path=REPO_ROOT / "config.yaml", env_path=Path("no-such.env"))

    assert settings.judge_rails.judge_context_lines == 8
    assert settings.judge_rails.enabled is False
    assert bootstrap.fixer_config(settings).cache_salt == REAL_CONFIG_FIXER_CACHE_SALT
