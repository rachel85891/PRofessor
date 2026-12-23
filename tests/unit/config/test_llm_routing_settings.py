import re
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr, ValidationError

from hw_checker.config.errors import ConfigurationError
from hw_checker.config.settings import (
    LLM_ROLES,
    CopilotSettings,
    LlmSettings,
    Settings,
    load_settings,
)


def _llm(**values: Any) -> LlmSettings:
    return LlmSettings(**values)


def test_no_map_changes_nothing() -> None:
    llm = _llm()

    assert llm.role_providers == {}
    assert llm.role_models() == llm.roles
    assert llm.providers_in_use() == ("openrouter",)
    assert {llm.role_provider(role) for role in LLM_ROLES} == {"openrouter"}


def test_no_map_on_copilot_uses_the_copilot_models_only() -> None:
    llm = _llm(provider="copilot")

    assert llm.role_models() == llm.copilot.roles
    assert llm.providers_in_use() == ("copilot",)


def test_the_defaults_of_the_guard_settings() -> None:
    llm = _llm()

    assert llm.student_code_roles == ("reviewer", "judge", "fixer")
    assert llm.student_code_providers == ("copilot",)


def test_a_role_not_in_the_map_uses_the_default_provider() -> None:
    llm = _llm(provider="copilot", role_providers={"judge": "openrouter"})

    assert llm.role_provider("judge") == "openrouter"
    assert llm.role_provider("fixer") == "copilot"
    assert llm.providers_in_use() == ("copilot", "openrouter")


def test_mixed_routing_takes_each_model_from_its_own_providers_map() -> None:
    llm = _llm(provider="copilot", role_providers={"reviewer": "openrouter", "judge": "openrouter"})

    models = llm.role_models()

    assert models["reviewer"] == llm.roles["reviewer"]
    assert models["judge"] == llm.roles["judge"]
    assert models["fixer"] == llm.copilot.roles["fixer"]
    assert models["writer"] == llm.copilot.roles["writer"]
    assert models["author"] == llm.copilot.roles["author"]


def test_every_role_routed_to_one_provider_uses_only_that_provider() -> None:
    llm = _llm(provider="copilot", role_providers={role: "openrouter" for role in LLM_ROLES})

    assert llm.providers_in_use() == ("openrouter",)
    assert llm.role_models() == llm.roles


def test_a_routed_role_needs_a_model_in_its_providers_map() -> None:
    with pytest.raises(
        ValidationError, match=re.escape("no model for the roles: judge (in llm.roles)")
    ):
        _llm(provider="copilot", role_providers={"judge": "openrouter"}, roles={"reviewer": "a"})


def test_a_role_that_stays_on_its_provider_needs_a_model_there() -> None:
    copilot = CopilotSettings(roles={"reviewer": "a"})

    with pytest.raises(
        ValidationError,
        match=re.escape("no model for the roles: judge (in llm.copilot.roles)"),
    ):
        _llm(provider="openrouter", role_providers={"judge": "copilot"}, copilot=copilot)


def test_roles_that_are_not_routed_to_a_provider_need_no_model_in_its_map() -> None:
    llm = _llm(
        provider="copilot",
        role_providers={"reviewer": "openrouter"},
        roles={"reviewer": "only-the-reviewer"},
    )

    assert llm.role_models()["reviewer"] == "only-the-reviewer"


def test_an_unknown_role_in_the_map_is_rejected() -> None:
    with pytest.raises(ValidationError, match="role_providers"):
        _llm(role_providers={"teacher": "copilot"})


def test_an_unknown_provider_in_the_map_is_rejected() -> None:
    with pytest.raises(ValidationError, match="role_providers"):
        _llm(role_providers={"judge": "somewhere"})


def test_data_collection_deny_applies_when_any_role_uses_openrouter() -> None:
    allow = {"provider": {"data_collection": "allow"}}

    with pytest.raises(ValidationError, match="data_collection must be 'deny'"):
        _llm(provider="copilot", role_providers={"author": "openrouter"}, extra_body=allow)


def test_data_collection_is_not_checked_when_no_role_uses_openrouter() -> None:
    allow = {"provider": {"data_collection": "allow"}}

    llm = _llm(provider="copilot", extra_body=allow)

    assert llm.providers_in_use() == ("copilot",)


def test_the_guard_refuses_a_student_code_role_on_an_unlisted_provider() -> None:
    with pytest.raises(ValidationError) as error:
        _llm(
            provider="copilot",
            role_providers={"judge": "openrouter"},
            student_code_approved=True,
        )

    message = str(error.value)
    assert "judge" in message
    assert "openrouter" in message
    assert "llm.student_code_providers" in message


def test_the_guard_accepts_a_listed_provider() -> None:
    llm = _llm(
        provider="copilot",
        role_providers={"judge": "openrouter"},
        student_code_providers=("copilot", "openrouter"),
        student_code_approved=True,
    )

    assert llm.role_provider("judge") == "openrouter"


def test_the_guard_does_not_run_without_the_approval() -> None:
    llm = _llm(provider="copilot", role_providers={"judge": "openrouter"})

    assert llm.student_code_approved is False
    assert llm.role_provider("judge") == "openrouter"


def test_default_openrouter_provider_without_the_approval_stays_valid() -> None:
    assert _llm(provider="openrouter").providers_in_use() == ("openrouter",)


def test_the_guard_refuses_the_default_openrouter_provider_with_the_approval() -> None:
    with pytest.raises(ValidationError, match=r"llm\.student_code_providers"):
        _llm(student_code_approved=True)


def test_a_role_that_sends_no_student_code_may_use_any_provider() -> None:
    llm = _llm(
        provider="copilot", role_providers={"author": "openrouter"}, student_code_approved=True
    )

    assert llm.role_provider("author") == "openrouter"


def test_the_student_code_roles_can_be_changed() -> None:
    llm = _llm(
        provider="copilot",
        role_providers={"judge": "openrouter"},
        student_code_roles=("reviewer", "fixer"),
        student_code_approved=True,
    )

    assert llm.student_code_roles == ("reviewer", "fixer")


def test_the_guard_message_has_no_secret() -> None:
    with pytest.raises(ValidationError) as error:
        _llm(
            provider="copilot",
            role_providers={"judge": "openrouter"},
            student_code_approved=True,
            api_key=SecretStr("not-a-real-key"),  # pragma: allowlist secret
            copilot_token=SecretStr("not-a-real-token"),
        )

    assert "not-a-real" not in str(error.value)


def test_the_routing_loads_from_yaml_and_the_approval_from_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "llm:\n  provider: copilot\n  role_providers: {judge: openrouter}\n"
        "  student_code_providers: [copilot, openrouter]\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HW_CHECKER_LLM__STUDENT_CODE_APPROVED", "true")

    settings = load_settings(config_path=config, env_path=tmp_path / ".env")

    assert settings.llm.role_provider("judge") == "openrouter"
    assert settings.llm.student_code_approved is True


def test_an_unlisted_route_with_the_approval_in_the_environment_stops_loading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "config.yaml"
    config.write_text(
        "llm:\n  provider: copilot\n  role_providers: {judge: openrouter}\n", encoding="utf-8"
    )
    monkeypatch.setenv("HW_CHECKER_LLM__STUDENT_CODE_APPROVED", "true")

    with pytest.raises(ConfigurationError, match=r"judge.*openrouter.*llm\.student_code_providers"):
        load_settings(config_path=config, env_path=tmp_path / ".env")


def test_default_settings_are_valid() -> None:
    assert Settings().llm.providers_in_use() == ("openrouter",)
