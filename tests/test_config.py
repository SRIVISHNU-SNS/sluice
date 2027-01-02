"""Tests for configuration loading and precedence."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from sluice.config import DEFAULT_USER_AGENT, Config, default_home, load_config
from sluice.errors import ConfigError
from sluice.version import __version__


def test_defaults_without_config_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = load_config(env={})
    assert cfg.timeout == 20.0
    assert cfg.retries == 2
    assert cfg.user_agent == f"Sluice/{__version__} (+https://github.com/SRIVISHNU-SNS/sluice)"
    assert cfg.cache_ttl == 3600.0
    assert cfg.respect_robots is True
    assert cfg.llm_base_url == "https://api.openai.com/v1"
    assert cfg.llm_model == "gpt-4o-mini"
    assert cfg.search_engine == "ddg"
    assert cfg.server_host == "127.0.0.1"
    assert cfg.server_port == 8765
    assert cfg.config_path is None
    assert cfg.home == str(Path.home() / ".sluice")
    assert cfg.db_path == Path.home() / ".sluice" / "sluice.db"
    assert cfg.llm_api_key is None


def test_config_file_sections_and_relative_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    config_file = tmp_path / "sluice.toml"
    config_file.write_text(
        textwrap.dedent(
            """
            [sluice]
            home = "state"
            timeout = 7.5
            retries = 4
            user_agent = "MyAgent/1.0"
            cache_ttl = 60
            respect_robots = false

            [llm]
            api_key = "file-llm-key"
            base_url = "https://llm.example/v1"
            model = "local-model"

            [search]
            engine = "brave"
            brave_api_key = "file-brave"

            [server]
            host = "0.0.0.0"
            port = 9000
            api_key = "server-secret"
            """
        ),
        encoding="utf-8",
    )
    cfg = load_config(config_file, env={})
    assert cfg.home == str((tmp_path / "state").resolve())
    assert cfg.timeout == 7.5
    assert cfg.retries == 4
    assert cfg.user_agent == "MyAgent/1.0"
    assert cfg.cache_ttl == 60.0
    assert cfg.respect_robots is False
    assert cfg.llm_api_key == "file-llm-key"
    assert cfg.llm_base_url == "https://llm.example/v1"
    assert cfg.llm_model == "local-model"
    assert cfg.search_engine == "brave"
    assert cfg.brave_api_key == "file-brave"
    assert cfg.server_host == "0.0.0.0"
    assert cfg.server_port == 9000
    assert cfg.server_api_key == "server-secret"
    assert cfg.config_path == str(config_file)


def test_environment_overrides_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    config_file = tmp_path / "sluice.toml"
    config_file.write_text('[sluice]\ntimeout = 5\nhome = "from-file"\n', encoding="utf-8")
    env = {
        "SLUICE_TIMEOUT": "9",
        "SLUICE_RETRIES": "0",
        "SLUICE_CACHE_TTL": "0",
        "SLUICE_RESPECT_ROBOTS": "no",
        "SLUICE_USER_AGENT": "EnvAgent",
        "SLUICE_SEARCH_ENGINE": "Brave",
        "SLUICE_LLM_API_KEY": "env-llm",
        "SLUICE_LLM_BASE_URL": "https://env.llm/v1",
        "SLUICE_LLM_MODEL": "env-model",
        "SLUICE_BRAVE_API_KEY": "env-brave",
        "SLUICE_API_KEY": "env-server",
        "SLUICE_SERVER_HOST": "127.0.0.2",
        "SLUICE_SERVER_PORT": "9999",
        "SLUICE_HOME": str(tmp_path / "env-home"),
    }
    cfg = load_config(config_file, env=env)
    assert cfg.timeout == 9.0
    assert cfg.retries == 0
    assert cfg.cache_ttl == 0.0
    assert cfg.respect_robots is False
    assert cfg.user_agent == "EnvAgent"
    assert cfg.search_engine == "brave"
    assert cfg.llm_api_key == "env-llm"
    assert cfg.llm_base_url == "https://env.llm/v1"
    assert cfg.llm_model == "env-model"
    assert cfg.brave_api_key == "env-brave"
    assert cfg.server_api_key == "env-server"
    assert cfg.server_host == "127.0.0.2"
    assert cfg.server_port == 9999
    assert cfg.home == str(tmp_path / "env-home")


def test_auto_discovers_sluice_toml_in_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sluice.toml").write_text("[sluice]\ntimeout = 11\n", encoding="utf-8")
    cfg = load_config(env={})
    assert cfg.timeout == 11.0
    assert cfg.config_path == str(tmp_path / "sluice.toml")


def test_sluice_config_env_and_openai_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    custom = tmp_path / "custom.toml"
    custom.write_text("", encoding="utf-8")
    # Missing explicit config must raise, not silently fall back.
    with pytest.raises(ConfigError):
        load_config(env={"SLUICE_CONFIG": str(tmp_path / "missing.toml")})
    via_env = load_config(env={"SLUICE_CONFIG": str(custom)})
    assert via_env.config_path == str(custom)
    with_key = load_config(custom, env={"OPENAI_API_KEY": "sk-test"})
    assert with_key.llm_api_key == "sk-test"


def test_invalid_config_values_raise(tmp_path: Path) -> None:
    bad_bool = tmp_path / "bool.toml"
    bad_bool.write_text("[sluice]\nrespect_robots = 'maybe'\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad_bool, env={})
    bad_number = tmp_path / "num.toml"
    bad_number.write_text("[sluice]\ntimeout = 'soon'\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad_number, env={})
    bad_int = tmp_path / "int.toml"
    bad_int.write_text("[sluice]\nretries = 1.5\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad_int, env={})
    bad_toml = tmp_path / "broken.toml"
    bad_toml.write_text("[sluice\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_config(bad_toml, env={})
    with pytest.raises(ConfigError):
        load_config(env={"SLUICE_TIMEOUT": "0"})
    with pytest.raises(ConfigError):
        load_config(env={"SLUICE_RETRIES": "-1"})
    with pytest.raises(ConfigError):
        load_config(env={"SLUICE_SERVER_PORT": "70000"})
    with pytest.raises(ConfigError):
        load_config(env={"SLUICE_SERVER_PORT": "0"})
    # Unknown TOML sections and keys are ignored.
    extra = tmp_path / "extra.toml"
    extra.write_text("[sluice]\nunknown = 1\n[other]\nx = 2\n", encoding="utf-8")
    assert load_config(extra, env={}).timeout == 20.0


def test_public_dict_masks_secrets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = Config(home=str(tmp_path / "home"), llm_api_key="secret1", brave_api_key="secret2", server_api_key="secret3", _env={})
    public = cfg.to_public_dict()
    assert public["llm_api_key"] == "***"
    assert public["brave_api_key"] == "***"
    assert public["server_api_key"] == "***"
    assert "secret1" not in str(public)
    cfg_none = Config(home=str(tmp_path / "home"), _env={})
    assert cfg_none.to_public_dict()["llm_api_key"] is None
    assert cfg_none.home_path == tmp_path / "home"
    assert cfg_none.db_path == tmp_path / "home" / "sluice.db"


def test_default_home_env() -> None:
    assert default_home({"SLUICE_HOME": "~/custom-sluice"}) == Path("~/custom-sluice").expanduser()
    assert default_home({}) == Path.home() / ".sluice"
    assert DEFAULT_USER_AGENT.startswith("Sluice/")


def test_escalation_config_defaults_file_and_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = load_config(env={})
    assert cfg.escalation_mode == "auto"
    assert cfg.max_escalations == 10
    assert cfg.escalation_memory is True
    assert cfg.escalation_memory_ttl == 86400.0
    assert cfg.browser_command is None
    assert cfg.browser_timeout == 30.0
    assert cfg.browser_wait_ms == 2000
    assert cfg.cloud_endpoint is None
    assert cfg.cloud_api_key is None
    assert cfg.cloud_timeout == 60.0

    config_file = tmp_path / "sluice.toml"
    config_file.write_text(
        textwrap.dedent(
            """
            [escalation]
            mode = "cloud"
            max_escalations = 5
            memory = false
            memory_ttl = 120.5
            browser_command = "my-browser {url}"
            browser_timeout = 12.5
            browser_wait_ms = 500
            cloud_endpoint = "https://render.example/v1"
            cloud_api_key = "cloud-secret"
            cloud_timeout = 9.5
            """
        ),
        encoding="utf-8",
    )
    from_file = load_config(config_file, env={})
    assert from_file.escalation_mode == "cloud"
    assert from_file.max_escalations == 5
    assert from_file.escalation_memory is False
    assert from_file.escalation_memory_ttl == 120.5
    assert from_file.browser_command == "my-browser {url}"
    assert from_file.browser_timeout == 12.5
    assert from_file.browser_wait_ms == 500
    assert from_file.cloud_endpoint == "https://render.example/v1"
    assert from_file.cloud_api_key == "cloud-secret"
    assert from_file.cloud_timeout == 9.5

    env = {
        "SLUICE_ESCALATION_MODE": "Browser",
        "SLUICE_MAX_ESCALATIONS": "0",
        "SLUICE_ESCALATION_MEMORY": "off",
        "SLUICE_ESCALATION_MEMORY_TTL": "0",
        "SLUICE_BROWSER_COMMAND": "",
        "SLUICE_BROWSER_TIMEOUT": "4",
        "SLUICE_BROWSER_WAIT_MS": "0",
        "SLUICE_CLOUD_ENDPOINT": "http://127.0.0.1:9/render",
        "SLUICE_CLOUD_API_KEY": "env-cloud",
        "SLUICE_CLOUD_TIMEOUT": "7",
    }
    from_env = load_config(config_file, env=env)
    assert from_env.escalation_mode == "browser"
    assert from_env.max_escalations == 0
    assert from_env.escalation_memory is False
    assert from_env.escalation_memory_ttl == 0.0
    assert from_env.browser_command == ""
    assert from_env.browser_timeout == 4.0
    assert from_env.browser_wait_ms == 0
    assert from_env.cloud_endpoint == "http://127.0.0.1:9/render"
    assert from_env.cloud_api_key == "env-cloud"
    assert from_env.cloud_timeout == 7.0


def test_escalation_config_validation_and_secret_masking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    bad_files = [
        ('mode = "headless"\n', "escalation"),
        ("max_escalations = -1\n", "max_escalations"),
        ("memory = 'maybe'\n", "escalation_memory"),
        ("memory_ttl = -5\n", "escalation_memory_ttl"),
        ("browser_timeout = 0\n", "browser_timeout"),
        ("browser_wait_ms = -1\n", "browser_wait_ms"),
        ("cloud_timeout = 0\n", "cloud_timeout"),
        ('cloud_endpoint = "ftp://render.example/v1"\n', "cloud_endpoint"),
    ]
    for index, (body, _fragment) in enumerate(bad_files):
        path = tmp_path / f"bad-{index}.toml"
        path.write_text("[escalation]\n" + body, encoding="utf-8")
        with pytest.raises(ConfigError):
            load_config(path, env={})

    for env in (
        {"SLUICE_ESCALATION_MODE": "fast"},
        {"SLUICE_MAX_ESCALATIONS": "-1"},
        {"SLUICE_MAX_ESCALATIONS": "many"},
        {"SLUICE_ESCALATION_MEMORY": "maybe"},
        {"SLUICE_ESCALATION_MEMORY_TTL": "-1"},
        {"SLUICE_BROWSER_TIMEOUT": "0"},
        {"SLUICE_BROWSER_WAIT_MS": "-1"},
        {"SLUICE_CLOUD_TIMEOUT": "0"},
        {"SLUICE_CLOUD_ENDPOINT": "not-a-url"},
    ):
        with pytest.raises(ConfigError):
            load_config(env=env)

    cfg = Config(
        home=str(tmp_path / "home"),
        cloud_api_key="cloud-secret",
        _env={},
    )
    public = cfg.to_public_dict()
    assert public["cloud_api_key"] == "***"
    assert "cloud-secret" not in str(public)
    assert public["escalation_mode"] == "auto"
    assert public["max_escalations"] == 10
    assert Config(home=str(tmp_path / "home"), _env={}).to_public_dict()["cloud_api_key"] is None


def test_home_resolution_survives_missing_home_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Stripped environments (containers, embedded runtimes, sanitized subprocess
    # envs) may have no HOME/USERPROFILE and Path.home() can raise RuntimeError.
    def boom() -> Path:
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(Path, "home", staticmethod(boom))
    assert default_home({"HOME": str(tmp_path / "home-a")}) == tmp_path / "home-a" / ".sluice"
    assert default_home({"USERPROFILE": str(tmp_path / "home-b")}) == tmp_path / "home-b" / ".sluice"
    assert default_home({}) == tmp_path / ".sluice"
    cfg = load_config(env={})
    assert cfg.home == str(tmp_path / ".sluice")
