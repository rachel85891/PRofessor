import re
from pathlib import Path

import pytest
from pydantic import SecretStr

from hw_checker.config.errors import ConfigurationError
from hw_checker.config.settings import DEFAULT_CONFIG_PATH, Settings, load_settings


@pytest.fixture(autouse=True)
def _isolate_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "HW_CHECKER_WORKSPACE_DIR",
        "HW_CHECKER_MAX_PARALLEL_REPOS",
        "HW_CHECKER_LOGGING__LEVEL",
        "HW_CHECKER_LOGGING__LOG_DIR",
        "HW_CHECKER_GITHUB_TOKEN",
        "HW_CHECKER_GIT__COMMIT_AUTHOR_NAME",
        "HW_CHECKER_GIT__COMMIT_AUTHOR_EMAIL",
        "HW_CHECKER_LLM__API_KEY",
        "HW_CHECKER_LLM__BASE_URL",
        "HW_CHECKER_LLM__PROVIDER",
        "HW_CHECKER_LLM__COPILOT_TOKEN",
    ):
        monkeypatch.delenv(name, raising=False)


def _write(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def _load(tmp_path: Path, yaml_text: str, env_text: str = "") -> Settings:
    config_path = _write(tmp_path / "config.yaml", yaml_text)
    env_path = _write(tmp_path / ".env", env_text)
    return load_settings(config_path=config_path, env_path=env_path)


def test_loads_values_from_yaml_and_env_file(tmp_path: Path) -> None:
    settings = _load(
        tmp_path,
        "workspace_dir: runs\nmax_parallel_repos: 4\nlogging:\n  level: DEBUG\n  log_dir: out\n",
        "HW_CHECKER_GITHUB_TOKEN=ghp_example\n",
    )

    assert settings.workspace_dir == Path("runs")
    assert settings.max_parallel_repos == 4
    assert settings.logging.level == "DEBUG"
    assert settings.logging.log_dir == Path("out")
    assert settings.github_token is not None
    assert settings.github_token.get_secret_value() == "ghp_example"


def test_defaults_apply_when_values_are_absent(tmp_path: Path) -> None:
    settings = _load(tmp_path, "")

    assert settings.workspace_dir == Path("workspace")
    assert settings.max_parallel_repos == 3
    assert settings.logging.level == "INFO"
    assert settings.logging.log_dir == Path("logs")
    assert settings.github_token is None


def test_missing_env_file_is_allowed(tmp_path: Path) -> None:
    config_path = _write(tmp_path / "config.yaml", "max_parallel_repos: 2\n")

    settings = load_settings(config_path=config_path, env_path=tmp_path / "missing.env")

    assert settings.max_parallel_repos == 2


def test_environment_variable_overrides_yaml(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HW_CHECKER_MAX_PARALLEL_REPOS", "5")
    monkeypatch.setenv("HW_CHECKER_LOGGING__LEVEL", "WARNING")

    settings = _load(tmp_path, "max_parallel_repos: 2\nlogging:\n  level: DEBUG\n  log_dir: out\n")

    assert settings.max_parallel_repos == 5
    assert settings.logging.level == "WARNING"
    assert settings.logging.log_dir == Path("out")


def test_environment_variable_overrides_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HW_CHECKER_GITHUB_TOKEN", "from_environment")

    settings = _load(tmp_path, "", "HW_CHECKER_GITHUB_TOKEN=from_file\n")

    assert settings.github_token is not None
    assert settings.github_token.get_secret_value() == "from_environment"


def test_secret_is_secret_str_and_hidden_from_repr(tmp_path: Path) -> None:
    settings = _load(tmp_path, "", "HW_CHECKER_GITHUB_TOKEN=ghp_do_not_leak\n")

    assert isinstance(settings.github_token, SecretStr)
    assert "ghp_do_not_leak" not in repr(settings)
    assert "ghp_do_not_leak" not in str(settings)


def test_empty_secret_in_env_file_is_treated_as_absent(tmp_path: Path) -> None:
    settings = _load(tmp_path, "", "HW_CHECKER_GITHUB_TOKEN=\n")

    assert settings.github_token is None


def test_zero_parallel_repos_is_rejected_naming_the_field(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="max_parallel_repos"):
        _load(tmp_path, "max_parallel_repos: 0\n")


def test_wrong_type_is_rejected_naming_the_field(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="max_parallel_repos"):
        _load(tmp_path, "max_parallel_repos: many\n")


def test_invalid_nested_value_is_rejected_naming_the_field(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"logging\.level"):
        _load(tmp_path, "logging:\n  level: LOUD\n")


def test_unknown_key_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="max_paralel_repos"):
        _load(tmp_path, "max_paralel_repos: 2\n")


def test_missing_config_file_raises_naming_the_file(tmp_path: Path) -> None:
    missing = tmp_path / "absent.yaml"

    with pytest.raises(ConfigurationError, match=r"absent\.yaml"):
        load_settings(config_path=missing, env_path=tmp_path / ".env")


def test_malformed_yaml_raises_naming_the_file(tmp_path: Path) -> None:
    config_path = _write(tmp_path / "broken.yaml", "max_parallel_repos: [1, 2\n")

    with pytest.raises(ConfigurationError, match=r"broken\.yaml"):
        load_settings(config_path=config_path, env_path=tmp_path / ".env")


def test_non_mapping_yaml_raises_naming_the_file(tmp_path: Path) -> None:
    config_path = _write(tmp_path / "list.yaml", "- a\n- b\n")

    with pytest.raises(ConfigurationError, match=r"list\.yaml"):
        load_settings(config_path=config_path, env_path=tmp_path / ".env")


def test_repo_config_sets_the_git_retries(tmp_path: Path) -> None:
    from hw_checker.config.settings import DEFAULT_CONFIG_PATH

    git = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env").git

    assert (git.network_retries, git.retry_backoff_seconds) == (2, 3)


@pytest.mark.parametrize(
    ("yaml", "field"),
    [
        ("git:\n  network_retries: -1\n", r"git\.network_retries"),
        ("git:\n  network_retries: 11\n", r"git\.network_retries"),
        ("git:\n  retry_backoff_seconds: -0.5\n", r"git\.retry_backoff_seconds"),
    ],
)
def test_git_retry_settings_are_validated(tmp_path: Path, yaml: str, field: str) -> None:
    with pytest.raises(ConfigurationError, match=field):
        _load(tmp_path, yaml)


def test_roster_defaults_apply(tmp_path: Path) -> None:
    roster = _load(tmp_path, "").roster

    assert roster.sheet_name is None
    assert roster.header_row == 1
    assert (roster.columns.name, roster.columns.partner_name, roster.columns.github_url) == (
        "Name",
        "Partner",
        "GitHub",
    )


def test_repo_config_has_the_real_roster_headers(tmp_path: Path) -> None:
    from hw_checker.config.settings import DEFAULT_CONFIG_PATH

    roster = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env").roster

    assert (roster.sheet_name, roster.header_row) == ("Sheet1", 1)
    assert (roster.columns.name, roster.columns.partner_name, roster.columns.github_url) == (
        "\u05e9\u05dd + \u05de\u05e9\u05e4\u05d7\u05d4",
        "\u05d1\u05ea \u05d4\u05d6\u05d5\u05d2 \u05e9\u05dc",
        "Github Url",
    )


def test_roster_values_load_from_yaml(tmp_path: Path) -> None:
    roster = _load(
        tmp_path,
        "roster:\n  sheet_name: Students\n  header_row: 3\n"
        "  columns:\n    name: Full name\n    partner_name: Partner name\n    github_url: Repo\n",
    ).roster

    assert roster.sheet_name == "Students"
    assert roster.header_row == 3
    assert roster.columns.github_url == "Repo"
    assert roster.columns.partner_name == "Partner name"


def test_roster_header_row_zero_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"roster\.header_row"):
        _load(tmp_path, "roster:\n  header_row: 0\n")


def test_roster_blank_header_text_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"roster\.columns\.name"):
        _load(tmp_path, "roster:\n  columns:\n    name: '  '\n")


def test_git_defaults_apply(tmp_path: Path) -> None:
    git = _load(tmp_path, "").git

    assert git.executable == "git"
    assert git.timeout_seconds == 120
    assert git.commit_author_name is None
    assert git.commit_author_email is None
    assert (git.network_retries, git.retry_backoff_seconds) == (2, 3)


def test_git_values_load_from_yaml(tmp_path: Path) -> None:
    git = _load(tmp_path, "git:\n  executable: C:/Git/bin/git.exe\n  timeout_seconds: 30\n").git

    assert (git.executable, git.timeout_seconds) == ("C:/Git/bin/git.exe", 30)


def test_git_timeout_below_one_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"git\.timeout_seconds"):
        _load(tmp_path, "git:\n  timeout_seconds: 0\n")


def test_git_blank_author_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"git\.commit_author_name"):
        _load(tmp_path, "git:\n  commit_author_name: ' '\n")


def test_git_ssl_backend_defaults_to_none(tmp_path: Path) -> None:
    assert _load(tmp_path, "").git.ssl_backend is None


def test_git_ssl_backend_loads_from_yaml(tmp_path: Path) -> None:
    assert _load(tmp_path, "git:\n  ssl_backend: schannel\n").git.ssl_backend == "schannel"


def test_git_unknown_ssl_backend_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"git\.ssl_backend"):
        _load(tmp_path, "git:\n  ssl_backend: gnutls\n")


def test_git_commit_author_loads_from_env_file(tmp_path: Path) -> None:
    git = _load(
        tmp_path,
        "",
        "HW_CHECKER_GIT__COMMIT_AUTHOR_NAME=Test Reviewer\n"
        "HW_CHECKER_GIT__COMMIT_AUTHOR_EMAIL=1+test@users.noreply.github.com\n",
    ).git

    assert git.commit_author_name == "Test Reviewer"
    assert git.commit_author_email == "1+test@users.noreply.github.com"


def test_git_empty_commit_author_in_env_file_counts_as_unset(tmp_path: Path) -> None:
    git = _load(
        tmp_path,
        "",
        "HW_CHECKER_GIT__COMMIT_AUTHOR_NAME=\nHW_CHECKER_GIT__COMMIT_AUTHOR_EMAIL=\n",
    ).git

    assert (git.commit_author_name, git.commit_author_email) == (None, None)


def test_assignments_dir_default_and_override(tmp_path: Path) -> None:
    assert _load(tmp_path, "").assignments_dir == Path("assignments")
    assert _load(tmp_path, "assignments_dir: data/hw\n").assignments_dir == Path("data/hw")


def test_runner_defaults_load_from_the_repo_config(tmp_path: Path) -> None:
    from hw_checker.config.settings import DEFAULT_CONFIG_PATH

    runner = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env").runner

    assert set(runner.framework_images) == {"net8.0", "net9.0", "net10.0"}
    for version, images in runner.framework_images.items():
        tag = version.removeprefix("net")
        assert images.sdk.startswith(f"mcr.microsoft.com/dotnet/sdk:{tag}@sha256:")
        assert images.runtime.startswith(f"mcr.microsoft.com/dotnet/aspnet:{tag}@sha256:")
    assert runner.course_framework == "net10.0"
    assert "@sha256:" in runner.probe_image
    assert runner.run_limits.memory_mb == 512
    assert runner.readiness_timeout_seconds == 30
    assert runner.probe_timeout_seconds == 10
    assert runner.resolve_grace_seconds == 5
    assert runner.schema_timeout_seconds == 60
    assert runner.max_response_kb == 64
    assert runner.app_port == 8080
    assert runner.logs_root == Path("logs")


def test_databases_are_off_in_the_repo_config(tmp_path: Path) -> None:
    from hw_checker.config.settings import DEFAULT_CONFIG_PATH

    database = load_settings(
        config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env"
    ).runner.database

    assert database.enabled is False
    assert "@sha256:" in database.image
    assert database.edition == "Developer"
    assert database.accept_eula == "Y"
    assert database.mssql_memory_limit_mb < database.memory_mb


def test_sql_server_memory_cap_must_be_below_the_container_limit() -> None:
    from hw_checker.config.settings import DatabaseSettings

    with pytest.raises(ValueError, match="below memory_mb"):
        DatabaseSettings(memory_mb=2048, mssql_memory_limit_mb=2048)


def test_sql_server_image_must_be_pinned_by_digest() -> None:
    from hw_checker.config.settings import DatabaseSettings

    with pytest.raises(ValueError, match="pattern"):
        DatabaseSettings(image="mcr.microsoft.com/mssql/server:2022-latest")


def test_runner_defaults_apply_without_config(tmp_path: Path) -> None:
    runner = _load(tmp_path, "").runner

    assert runner.build_limits.cpus == 2
    assert runner.probe_timeout_seconds == 10
    assert runner.label_prefix == "hw-checker"


@pytest.mark.parametrize(
    "image",
    [
        "mcr.microsoft.com/dotnet/sdk:9.0",
        "mcr.microsoft.com/dotnet/sdk:latest",
        "mcr.microsoft.com/dotnet/sdk@sha256:abc",
        "mcr.microsoft.com/dotnet/sdk:9.0@sha256:" + "Z" * 64,
    ],
)
def test_unpinned_image_is_rejected_naming_the_field(tmp_path: Path, image: str) -> None:
    pinned = "mcr.microsoft.com/dotnet/aspnet@sha256:" + "a" * 64
    yaml = (
        "runner:\n  framework_images:\n    net10.0:\n"
        f"      sdk: '{image}'\n      runtime: '{pinned}'\n"
    )

    with pytest.raises(ConfigurationError, match=r"runner\.framework_images\.net10\.0\.sdk"):
        _load(tmp_path, yaml)


def test_image_pinned_without_tag_is_accepted(tmp_path: Path) -> None:
    image = "mcr.microsoft.com/dotnet/aspnet@sha256:" + "a" * 64
    yaml = f"runner:\n  framework_images:\n    net10.0: {{sdk: '{image}', runtime: '{image}'}}\n"

    runner = _load(tmp_path, yaml).runner

    assert runner.framework_images["net10.0"].runtime == image


def test_course_framework_needs_images(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"course_framework net11\.0"):
        _load(tmp_path, "runner:\n  course_framework: net11.0\n")


def test_framework_names_are_checked(tmp_path: Path) -> None:
    image = "mcr.microsoft.com/dotnet/aspnet@sha256:" + "a" * 64
    yaml = (
        "runner:\n  framework_images:\n"
        f"    net10.0: {{sdk: '{image}', runtime: '{image}'}}\n"
        f"    dotnet10: {{sdk: '{image}', runtime: '{image}'}}\n"
    )

    with pytest.raises(ConfigurationError, match="dotnet10"):
        _load(tmp_path, yaml)


LIMIT_CASES = [
    ("run_limits: {memory_mb: 0, cpus: 1, pids: 10}", r"runner\.run_limits\.memory_mb"),
    ("build_limits: {memory_mb: 512, cpus: 0, pids: 10}", r"runner\.build_limits\.cpus"),
    ("probe_limits: {memory_mb: 64, cpus: 1, pids: 0}", r"runner\.probe_limits\.pids"),
    ("readiness_timeout_seconds: 0", r"runner\.readiness_timeout_seconds"),
    ("restore_timeout_seconds: -5", r"runner\.restore_timeout_seconds"),
    ("readiness_poll_seconds: 0", r"runner\.readiness_poll_seconds"),
    ("schema_timeout_seconds: 0", r"runner\.schema_timeout_seconds"),
    ("app_port: 70000", r"runner\.app_port"),
]


@pytest.mark.parametrize(("runner_line", "field"), LIMIT_CASES)
def test_limits_and_timeouts_must_be_positive(tmp_path: Path, runner_line: str, field: str) -> None:
    with pytest.raises(ConfigurationError, match=field):
        _load(tmp_path, f"runner:\n  {runner_line}\n")


@pytest.mark.parametrize("logs_root", ["../logs", "/var/logs", "C:/logs", "logs/../../x"])
def test_runner_logs_root_must_stay_inside_workspace(tmp_path: Path, logs_root: str) -> None:
    with pytest.raises(ConfigurationError, match=r"runner\.logs_root"):
        _load(tmp_path, f"runner:\n  logs_root: '{logs_root}'\n")


def test_runner_archive_limits_default_and_must_be_positive(tmp_path: Path) -> None:
    runner = _load(tmp_path, "").runner
    assert (runner.max_archive_mb, runner.max_file_mb) == (200, 50)

    with pytest.raises(ConfigurationError, match=r"runner\.max_file_mb"):
        _load(tmp_path, "runner:\n  max_file_mb: 0\n")


def test_storage_database_url_default_and_override(tmp_path: Path) -> None:
    assert _load(tmp_path, "").storage.database_url == "sqlite:///workspace/hw_checker.db"
    url = "postgresql://hw@localhost/hw_checker"
    assert _load(tmp_path, f"storage:\n  database_url: {url}\n").storage.database_url == url


def test_storage_blank_database_url_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"storage\.database_url"):
        _load(tmp_path, "storage:\n  database_url: ' '\n")


LLM_FAKE_KEY = "sk-or-not-a-real-key"  # pragma: allowlist secret


def test_repo_config_names_the_publishing_account(tmp_path: Path) -> None:
    settings = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env")

    assert settings.github.account == "seeandbesharp-code-review"
    assert settings.github.fork_prefix == "check_"
    assert settings.github_token is None


def test_the_fixer_is_off_and_student_code_is_not_approved_by_default(tmp_path: Path) -> None:
    settings = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env")

    assert settings.fixer.enabled is False
    assert settings.llm.student_code_approved is False
    assert (settings.fixer.max_attempts, settings.fixer.max_fix_lines) == (2, 6)


def test_enabling_the_fixer_without_the_lecturers_approval_stops_startup(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="needs the lecturer's approval"):
        _load(tmp_path, "fixer:\n  enabled: true\n")


def test_the_fixer_runs_once_student_code_is_approved(tmp_path: Path) -> None:
    settings = _load(
        tmp_path,
        "fixer:\n  enabled: true\nllm:\n  provider: copilot\n  student_code_approved: true\n",
    )

    assert settings.fixer.enabled and settings.llm.student_code_approved


def test_repo_config_maps_every_llm_role_to_a_model(tmp_path: Path) -> None:
    from hw_checker.config.settings import LLM_ROLES

    llm = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env").llm

    assert sorted(llm.roles) == sorted(LLM_ROLES)
    assert llm.roles["reviewer"] == llm.roles["writer"]
    assert llm.roles["judge"] == llm.roles["fixer"]
    assert llm.base_url == "https://openrouter.ai/api/v1"
    assert llm.extra_body["provider"]["data_collection"] == "deny"
    assert llm.temperature is None
    assert llm.max_output_tokens == 4096
    assert llm.api_key is None


def test_a_role_without_its_own_timeout_waits_timeout_seconds(tmp_path: Path) -> None:
    llm = _load(tmp_path, "llm:\n  timeout_seconds: 45\n  role_timeouts: {fixer: 120}\n").llm

    assert llm.role_timeout("fixer") == 120
    assert llm.role_timeout("writer") == 45
    assert _load(tmp_path, "").llm.role_timeouts == {}


def test_the_repo_config_gives_the_fixer_and_the_author_longer_timeouts(tmp_path: Path) -> None:
    llm = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env").llm

    assert llm.role_timeouts == {"fixer": 120, "author": 300}
    assert llm.role_timeout("judge") == llm.timeout_seconds == 60


def test_the_repo_config_gives_the_author_and_the_reviewer_larger_prompt_limits(
    tmp_path: Path,
) -> None:
    llm = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env").llm

    assert (llm.role_prompt_limit("author"), llm.role_output_tokens("author")) == (150000, 16000)
    assert llm.role_prompt_limit("reviewer") == 80000
    for role in ("reviewer", "judge", "fixer", "writer"):
        if role != "reviewer":
            assert llm.role_prompt_limit(role) == llm.max_prompt_chars == 60000
        assert llm.role_output_tokens(role) == llm.max_output_tokens == 4096


def test_the_repo_config_asks_only_the_author_for_json_in_the_prompt(tmp_path: Path) -> None:
    llm = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env").llm

    assert llm.role_output_modes == {"author": "json_prompt"}
    assert llm.role_output_mode("author") == "json_prompt"
    assert llm.role_output_mode("judge") == "json_schema"


def test_an_unknown_output_mode_is_rejected_at_startup(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"llm\.role_output_modes\.author"):
        _load(tmp_path, "llm:\n  role_output_modes: {author: json_text}\n")


@pytest.mark.parametrize(
    "yaml_text",
    [
        "llm:\n  role_max_prompt_chars: {author: 0}\n",
        "llm:\n  role_max_output_tokens: {grader: 10}\n",
    ],
    ids=["not-positive", "unknown-role"],
)
def test_a_bad_role_limit_is_rejected_at_startup(tmp_path: Path, yaml_text: str) -> None:
    with pytest.raises(ConfigurationError, match=r"llm\.role_max_"):
        _load(tmp_path, yaml_text)


@pytest.mark.parametrize(
    ("yaml_text", "field"),
    [
        ("llm:\n  role_timeouts: {fixer: 0}\n", r"llm\.role_timeouts\.fixer"),
        ("llm:\n  role_timeouts: {grader: 30}\n", r"llm\.role_timeouts\.grader"),
    ],
    ids=["not-positive", "unknown-role"],
)
def test_a_bad_role_timeout_is_rejected_at_startup(
    tmp_path: Path, yaml_text: str, field: str
) -> None:
    with pytest.raises(ConfigurationError, match=field):
        _load(tmp_path, yaml_text)


@pytest.mark.parametrize("value", [0, -1])
def test_llm_max_output_tokens_must_be_positive(tmp_path: Path, value: int) -> None:
    with pytest.raises(ConfigurationError, match="max_output_tokens"):
        _load(tmp_path, f"llm:\n  max_output_tokens: {value}\n")


def test_llm_temperature_is_optional(tmp_path: Path) -> None:
    assert _load(tmp_path, "llm:\n  temperature: 0.2\n").llm.temperature == 0.2
    assert _load(tmp_path, "llm:\n  temperature: null\n").llm.temperature is None


def test_an_unknown_llm_role_is_rejected_at_startup(tmp_path: Path) -> None:
    yaml_text = "llm:\n  roles: {reviewer: a, judge: b, fixer: b, writer: a, grader: c}\n"

    with pytest.raises(ConfigurationError, match=r"llm\.roles\.grader"):
        _load(tmp_path, yaml_text)


def test_a_role_without_a_model_is_rejected_at_startup(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="no model for the roles: fixer, writer"):
        _load(tmp_path, "llm:\n  roles: {reviewer: a, judge: b}\n")


def test_openrouter_must_deny_data_collection(tmp_path: Path) -> None:
    yaml_text = "llm:\n  extra_body: {provider: {data_collection: allow}}\n"

    with pytest.raises(ConfigurationError, match="data_collection must be 'deny'"):
        _load(tmp_path, yaml_text)


def test_another_endpoint_needs_no_openrouter_routing(tmp_path: Path) -> None:
    yaml_text = "llm:\n  base_url: https://models.github.ai/inference\n  extra_body: {}\n"

    llm = _load(tmp_path, yaml_text).llm

    assert (llm.base_url, llm.extra_body) == ("https://models.github.ai/inference", {})


def test_llm_api_key_loads_from_env_file_as_a_secret(tmp_path: Path) -> None:
    settings = _load(tmp_path, "", f"HW_CHECKER_LLM__API_KEY={LLM_FAKE_KEY}\n")

    assert settings.llm.api_key is not None
    assert settings.llm.api_key.get_secret_value() == LLM_FAKE_KEY
    assert LLM_FAKE_KEY not in repr(settings)


COPILOT_FAKE_TOKEN = "github_pat_not_a_real_token"  # pragma: allowlist secret


def test_openrouter_is_the_default_llm_provider(tmp_path: Path) -> None:
    llm = _load(tmp_path, "").llm

    assert llm.provider == "openrouter"
    assert llm.role_models() == llm.roles


def test_the_copilot_provider_uses_the_copilot_roles(tmp_path: Path) -> None:
    yaml_text = (
        "llm:\n  provider: copilot\n"
        "  copilot:\n    roles: {reviewer: a, judge: b, fixer: b, writer: a, author: b}\n"
    )

    llm = _load(tmp_path, yaml_text).llm

    assert llm.role_models() == {
        "reviewer": "a",
        "judge": "b",
        "fixer": "b",
        "writer": "a",
        "author": "b",
    }


def test_an_unknown_llm_provider_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match=r"llm\.provider"):
        _load(tmp_path, "llm:\n  provider: github-models\n")


def test_a_copilot_role_without_a_model_is_rejected(tmp_path: Path) -> None:
    yaml_text = "llm:\n  provider: copilot\n  copilot:\n    roles: {reviewer: a, judge: b}\n"

    with pytest.raises(
        ConfigurationError,
        match=re.escape("no model for the roles: fixer, writer, author (in llm.copilot.roles)"),
    ):
        _load(tmp_path, yaml_text)


def test_the_openrouter_rules_do_not_apply_to_copilot(tmp_path: Path) -> None:
    yaml_text = (
        "llm:\n  provider: copilot\n  roles: {reviewer: a}\n"
        "  extra_body: {provider: {data_collection: allow}}\n"
    )

    llm = _load(tmp_path, yaml_text).llm

    assert llm.provider == "copilot"


def test_the_provider_can_be_switched_in_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HW_CHECKER_LLM__PROVIDER", "copilot")

    assert _load(tmp_path, "llm:\n  provider: openrouter\n").llm.provider == "copilot"


def test_the_copilot_token_loads_from_env_file_as_a_secret(tmp_path: Path) -> None:
    settings = _load(tmp_path, "", f"HW_CHECKER_LLM__COPILOT_TOKEN={COPILOT_FAKE_TOKEN}\n")

    assert settings.llm.copilot_token is not None
    assert settings.llm.copilot_token.get_secret_value() == COPILOT_FAKE_TOKEN
    assert COPILOT_FAKE_TOKEN not in repr(settings)


def test_the_copilot_start_timeout_must_be_positive(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="start_timeout_seconds"):
        _load(tmp_path, "llm:\n  copilot:\n    start_timeout_seconds: 0\n")


def test_repo_config_maps_every_copilot_role_to_a_model(tmp_path: Path) -> None:
    llm = load_settings(config_path=DEFAULT_CONFIG_PATH, env_path=tmp_path / ".env").llm

    roles = llm.copilot.roles
    assert sorted(roles) == ["author", "fixer", "judge", "reviewer", "writer"]
    assert roles["reviewer"] == roles["writer"]
    assert roles["judge"] == roles["fixer"] == roles["author"]
    assert llm.copilot_token is None
