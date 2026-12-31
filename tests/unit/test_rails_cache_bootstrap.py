"""The judge rails' cache: the role salts, the cache file and its setting (stage J5)."""

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from langgraph.cache.sqlite import SqliteCache
from pydantic import SecretStr

from hw_checker import bootstrap
from hw_checker.config.settings import (
    REPO_ROOT,
    CopilotSettings,
    JudgeRailsSettings,
    LlmRole,
    LlmSettings,
    Settings,
    load_settings,
)
from hw_checker.domain import JudgeReply, ReviewerReply

REAL_CONFIG_FIXER_CACHE_SALT = (
    "4d8fd64bf236fb70c58bd5300ff1f2d8f41fcc9ed0f91618bf6c0a7df326b15a"  # pragma: allowlist secret
)
REAL_CONFIG_FIXER_CACHE_SALT = (
    "4d8fd64bf236fb70c58bd5300ff1f2d8f41fcc9ed0f91618bf6c0a7df326b15a"  # pragma: allowlist secret
)
PER_ROLE_MAPS = {
    "role_providers": ("copilot", "openrouter"),
    "role_max_prompt_chars": (70_000, 90_000),
    "role_max_output_tokens": (9_000, 10_000),
    "role_output_modes": ("json_prompt", "json_schema"),
}


def _settings(**llm: Any) -> Settings:
    base = Settings()
    return base.model_copy(update={"llm": base.llm.model_copy(update=llm)})


def _salts(settings: Settings) -> tuple[str, str]:
    return bootstrap.reviewer_cache_salt(settings), bootstrap.judge_cache_salt(settings)


def _with_model(role: LlmRole, model: str) -> Settings:
    return _settings(roles={**Settings().llm.roles, role: model})


def test_the_configs_carry_their_salt() -> None:
    settings = Settings()

    assert bootstrap.reviewer_config(settings).cache_salt == bootstrap.reviewer_cache_salt(settings)
    assert bootstrap.judge_config(settings).cache_salt == bootstrap.judge_cache_salt(settings)
    assert bootstrap.reviewer_cache_salt(settings) != bootstrap.judge_cache_salt(settings)


def test_each_role_has_its_own_model_in_its_salt() -> None:
    base = _salts(Settings())

    assert _salts(_with_model("reviewer", "x/y")) == (
        _salts(_with_model("reviewer", "x/y"))[0],
        base[1],
    )
    assert _salts(_with_model("reviewer", "x/y"))[0] != base[0]
    assert _salts(_with_model("judge", "x/y"))[1] != base[1]
    assert _salts(_with_model("judge", "x/y"))[0] == base[0]


def test_a_changed_copilot_model_changes_only_its_role_salt() -> None:
    base = _salts(_settings(provider="copilot"))
    judge_changed = _salts(
        _settings(
            provider="copilot",
            copilot=CopilotSettings(roles={**CopilotSettings().roles, "judge": "claude-haiku-5.5"}),
        )
    )

    assert judge_changed[0] == base[0]
    assert judge_changed[1] != base[1]


@pytest.mark.parametrize(("name", "values"), PER_ROLE_MAPS.items())
def test_the_other_roles_entries_in_a_per_role_map_leave_a_salt_alone(
    name: str, values: tuple[Any, Any]
) -> None:
    base = _salts(Settings())

    judge_entry = _salts(_settings(**{name: {"judge": values[0]}}))
    reviewer_entry = _salts(_settings(**{name: {"reviewer": values[0]}}))

    assert judge_entry[0] == base[0] and judge_entry[1] != base[1]
    assert reviewer_entry[1] == base[1] and reviewer_entry[0] != base[0]


def test_a_fixer_entry_in_a_per_role_map_changes_neither_salt() -> None:
    base = _salts(Settings())

    assert _salts(_settings(role_max_output_tokens={"fixer": 9_000})) == base
    assert _salts(_with_model("fixer", "x/y")) == base


@pytest.mark.parametrize(
    "llm",
    [
        {"provider": "copilot"},
        {"extra_body": {**LlmSettings().extra_body, "reasoning": {"effort": "low"}}},
        {"temperature": 0.5},
        {"max_output_tokens": 8_000},
        {"max_prompt_chars": 30_000},
    ],
)
def test_a_shared_setting_that_shapes_a_reply_changes_both_salts(llm: dict[str, Any]) -> None:
    base = _salts(Settings())
    changed = _salts(_settings(**llm))

    assert changed[0] != base[0] and changed[1] != base[1]


def test_settings_that_cannot_change_a_reply_leave_both_salts_alone() -> None:
    base = _salts(Settings())

    assert _salts(_settings(timeout_seconds=600, max_retries=5)) == base
    assert _salts(_settings(student_code_approved=True)) == base


def test_a_secret_is_never_in_a_salt() -> None:
    base = _salts(Settings())

    assert _salts(_settings(api_key=SecretStr("sk-one"))) == base
    assert _salts(_settings(api_key=SecretStr("sk-two"), copilot_token=SecretStr("t"))) == base


def test_a_changed_service_setting_changes_the_salt_of_its_own_role() -> None:
    base = _salts(Settings())
    rails = JudgeRailsSettings(max_findings_per_repo=3)
    reviewer_changed = _salts(Settings(judge_rails=rails))
    judge_changed = _salts(Settings(judge_rails=JudgeRailsSettings(judge_context_lines=0)))

    assert reviewer_changed[0] != base[0] and reviewer_changed[1] == base[1]
    assert judge_changed[1] != base[1] and judge_changed[0] == base[0]


@pytest.mark.parametrize(
    "field", ["judge_max_file_chars", "judge_max_context_chars", "judge_max_listed_files"]
)
def test_each_judge_view_setting_changes_only_the_judge_salt(field: str) -> None:
    base = _salts(Settings())
    value = getattr(JudgeRailsSettings(), field) + 1

    changed = _salts(Settings(judge_rails=JudgeRailsSettings(**{field: value})))

    assert changed[1] != base[1] and changed[0] == base[0]


def test_the_salts_are_stable_across_processes() -> None:
    code = (
        "from hw_checker import bootstrap\n"
        "from hw_checker.config.settings import Settings\n"
        "settings = Settings()\n"
        "print(bootstrap.reviewer_cache_salt(settings))\n"
        "print(bootstrap.judge_cache_salt(settings))\n"
    )
    other_process = subprocess.run(
        [sys.executable, "-I", "-c", code],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "PYTHONHASHSEED": "1"},
    ).stdout.split()

    assert tuple(other_process) == _salts(Settings())


def test_a_changed_reply_model_changes_its_salt(monkeypatch: pytest.MonkeyPatch) -> None:
    base = _salts(Settings())

    monkeypatch.setattr(ReviewerReply, "model_json_schema", classmethod(lambda cls: {"new": 1}))
    reviewer_changed = _salts(Settings())
    monkeypatch.undo()
    monkeypatch.setattr(JudgeReply, "model_json_schema", classmethod(lambda cls: {"new": 1}))
    judge_changed = _salts(Settings())

    assert reviewer_changed[0] != base[0] and reviewer_changed[1] == base[1]
    assert judge_changed[1] != base[1] and judge_changed[0] == base[0]


def test_the_real_config_yaml_keeps_the_fixer_salt_and_turns_the_cache_on() -> None:
    settings = load_settings(config_path=REPO_ROOT / "config.yaml", env_path=Path("no-such.env"))

    assert settings.judge_rails.cache_enabled is True
    assert settings.judge_rails.enabled is False
    assert bootstrap.fixer_config(settings).cache_salt == REAL_CONFIG_FIXER_CACHE_SALT


def test_the_cache_setting_defaults_to_on() -> None:
    assert JudgeRailsSettings().cache_enabled is True


def _rails_on(tmp_path: Path, **rails: Any) -> Settings:
    return Settings(
        workspace_dir=tmp_path,
        judge_rails=JudgeRailsSettings(enabled=True, **rails),
        llm=LlmSettings(provider="copilot", student_code_approved=True),
    )


def test_there_is_no_rails_cache_when_the_rails_are_off(tmp_path: Path) -> None:
    settings = Settings(workspace_dir=tmp_path)

    assert bootstrap.judge_rails_cache(settings) is None
    assert not (tmp_path / bootstrap.JUDGE_RAILS_CACHE_FILE).exists()


def test_there_is_no_rails_cache_when_its_setting_is_off(tmp_path: Path) -> None:
    assert bootstrap.judge_rails_cache(_rails_on(tmp_path, cache_enabled=False)) is None


def test_the_rails_cache_is_a_file_of_its_own_in_the_workspace(tmp_path: Path) -> None:
    cache = bootstrap.judge_rails_cache(_rails_on(tmp_path / "workspace"))

    assert isinstance(cache, SqliteCache)
    assert bootstrap.JUDGE_RAILS_CACHE_FILE == "judge_rails_cache.sqlite"
    assert bootstrap.JUDGE_RAILS_CACHE_FILE != bootstrap.FIXER_CACHE_FILE
    assert (tmp_path / "workspace").is_dir()
