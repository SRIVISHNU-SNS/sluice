"""Configuration loading: defaults < sluice.toml < environment variables < flags."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError
from .escalation import normalize_mode
from .version import __version__

DEFAULT_USER_AGENT = f"Sluice/{__version__} (+https://github.com/SRIVISHNU-SNS/sluice)"
DEFAULT_LLM_BASE_URL = "https://api.openai.com/v1"
DEFAULT_LLM_MODEL = "gpt-4o-mini"

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off"}


def _user_home(env: Mapping[str, str] | None = None) -> Path:
    """Return the user's home directory without crashing in stripped environments."""
    env = os.environ if env is None else env
    for key in ("HOME", "USERPROFILE"):
        raw = env.get(key)
        if raw:
            return Path(raw).expanduser()
    try:
        return Path.home()
    except (RuntimeError, KeyError):
        # Minimal containers and embedded runtimes may not define a home directory.
        return Path.cwd()


def default_home(env: Mapping[str, str] | None = None) -> Path:
    env = os.environ if env is None else env
    raw = env.get("SLUICE_HOME")
    if raw:
        return Path(raw).expanduser()
    return _user_home(env) / ".sluice"


@dataclass
class Config:
    home: str = ""
    timeout: float = 20.0
    retries: int = 2
    user_agent: str = DEFAULT_USER_AGENT
    cache_ttl: float = 3600.0
    respect_robots: bool = True
    llm_api_key: str | None = None
    llm_base_url: str = DEFAULT_LLM_BASE_URL
    llm_model: str = DEFAULT_LLM_MODEL
    search_engine: str = "ddg"
    brave_api_key: str | None = None
    server_host: str = "127.0.0.1"
    server_port: int = 8765
    server_api_key: str | None = None
    escalation_mode: str = "auto"
    max_escalations: int = 10
    escalation_memory: bool = True
    escalation_memory_ttl: float = 86400.0
    browser_command: str | None = None
    browser_timeout: float = 30.0
    browser_wait_ms: int = 2000
    cloud_endpoint: str | None = None
    cloud_api_key: str | None = None
    cloud_timeout: float = 60.0
    config_path: str | None = None
    _env: Mapping[str, str] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not self.home:
            self.home = str(default_home(self._env or None))

    @property
    def home_path(self) -> Path:
        return Path(self.home).expanduser()

    @property
    def db_path(self) -> Path:
        return self.home_path / "sluice.db"

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "home": self.home,
            "config_path": self.config_path,
            "timeout": self.timeout,
            "retries": self.retries,
            "user_agent": self.user_agent,
            "cache_ttl": self.cache_ttl,
            "respect_robots": self.respect_robots,
            "llm_api_key": "***" if self.llm_api_key else None,
            "llm_base_url": self.llm_base_url,
            "llm_model": self.llm_model,
            "search_engine": self.search_engine,
            "brave_api_key": "***" if self.brave_api_key else None,
            "server_host": self.server_host,
            "server_port": self.server_port,
            "server_api_key": "***" if self.server_api_key else None,
            "escalation_mode": self.escalation_mode,
            "max_escalations": self.max_escalations,
            "escalation_memory": self.escalation_memory,
            "escalation_memory_ttl": self.escalation_memory_ttl,
            "browser_command": self.browser_command,
            "browser_timeout": self.browser_timeout,
            "browser_wait_ms": self.browser_wait_ms,
            "cloud_endpoint": self.cloud_endpoint,
            "cloud_api_key": "***" if self.cloud_api_key else None,
            "cloud_timeout": self.cloud_timeout,
        }


def _parse_bool(value: Any, key: str) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise ConfigError(f"Invalid boolean for {key}: {value!r}")


def _parse_float(value: Any, key: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Invalid number for {key}: {value!r}") from exc


def _parse_int(value: Any, key: str) -> int:
    if isinstance(value, bool):
        raise ConfigError(f"Invalid integer for {key}: {value!r}")
    if isinstance(value, float) and not value.is_integer():
        raise ConfigError(f"Invalid integer for {key}: {value!r}")
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Invalid integer for {key}: {value!r}") from exc


def load_config(path: str | Path | None = None, env: Mapping[str, str] | None = None) -> Config:
    """Load configuration from an optional TOML file and environment overrides."""
    env = dict(os.environ if env is None else env)
    data: dict[str, Any] = {}
    config_path: Path | None = None

    explicit = path or env.get("SLUICE_CONFIG")
    if explicit:
        config_path = Path(explicit).expanduser()
        if not config_path.is_file():
            raise ConfigError(f"Config file not found: {config_path}")
    else:
        candidate = Path.cwd() / "sluice.toml"
        if candidate.is_file():
            config_path = candidate

    if config_path is not None:
        try:
            raw = config_path.read_text(encoding="utf-8")
            data = tomllib.loads(raw)
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ConfigError(f"Could not read config {config_path}: {exc}") from exc

    general = data.get("sluice", {}) if isinstance(data.get("sluice"), dict) else {}
    llm = data.get("llm", {}) if isinstance(data.get("llm"), dict) else {}
    search = data.get("search", {}) if isinstance(data.get("search"), dict) else {}
    server = data.get("server", {}) if isinstance(data.get("server"), dict) else {}
    escalation = data.get("escalation", {}) if isinstance(data.get("escalation"), dict) else {}

    browser_command_raw = (
        env["SLUICE_BROWSER_COMMAND"]
        if "SLUICE_BROWSER_COMMAND" in env
        else escalation.get("browser_command")
    )
    cloud_endpoint_raw = env.get("SLUICE_CLOUD_ENDPOINT") or escalation.get("cloud_endpoint")
    cloud_endpoint = str(cloud_endpoint_raw).strip() if cloud_endpoint_raw else None

    home_raw = env.get("SLUICE_HOME") or general.get("home")
    if home_raw:
        home_path = Path(str(home_raw)).expanduser()
        if not home_path.is_absolute() and not env.get("SLUICE_HOME") and config_path is not None:
            home_path = (config_path.parent / home_path).resolve()
        home = str(home_path)
    else:
        home = str(_user_home(env) / ".sluice")

    cfg = Config(
        home=home,
        timeout=_parse_float(env.get("SLUICE_TIMEOUT", general.get("timeout", 20.0)), "timeout"),
        retries=_parse_int(env.get("SLUICE_RETRIES", general.get("retries", 2)), "retries"),
        user_agent=str(env.get("SLUICE_USER_AGENT", general.get("user_agent", DEFAULT_USER_AGENT))),
        cache_ttl=_parse_float(env.get("SLUICE_CACHE_TTL", general.get("cache_ttl", 3600.0)), "cache_ttl"),
        respect_robots=_parse_bool(
            env.get("SLUICE_RESPECT_ROBOTS", general.get("respect_robots", True)), "respect_robots"
        ),
        llm_api_key=env.get("SLUICE_LLM_API_KEY") or llm.get("api_key") or env.get("OPENAI_API_KEY"),
        llm_base_url=str(env.get("SLUICE_LLM_BASE_URL", llm.get("base_url", DEFAULT_LLM_BASE_URL))),
        llm_model=str(env.get("SLUICE_LLM_MODEL", llm.get("model", DEFAULT_LLM_MODEL))),
        search_engine=str(env.get("SLUICE_SEARCH_ENGINE", search.get("engine", "ddg"))).lower(),
        brave_api_key=env.get("SLUICE_BRAVE_API_KEY") or search.get("brave_api_key"),
        server_host=str(env.get("SLUICE_SERVER_HOST", server.get("host", "127.0.0.1"))),
        server_port=_parse_int(env.get("SLUICE_SERVER_PORT", server.get("port", 8765)), "server_port"),
        server_api_key=env.get("SLUICE_API_KEY") or server.get("api_key"),
        escalation_mode=normalize_mode(env.get("SLUICE_ESCALATION_MODE", escalation.get("mode", "auto"))),
        max_escalations=_parse_int(
            env.get("SLUICE_MAX_ESCALATIONS", escalation.get("max_escalations", 10)), "max_escalations"
        ),
        escalation_memory=_parse_bool(
            env.get("SLUICE_ESCALATION_MEMORY", escalation.get("memory", True)), "escalation_memory"
        ),
        escalation_memory_ttl=_parse_float(
            env.get("SLUICE_ESCALATION_MEMORY_TTL", escalation.get("memory_ttl", 86400.0)),
            "escalation_memory_ttl",
        ),
        browser_command=None if browser_command_raw is None else str(browser_command_raw),
        browser_timeout=_parse_float(
            env.get("SLUICE_BROWSER_TIMEOUT", escalation.get("browser_timeout", 30.0)), "browser_timeout"
        ),
        browser_wait_ms=_parse_int(
            env.get("SLUICE_BROWSER_WAIT_MS", escalation.get("browser_wait_ms", 2000)), "browser_wait_ms"
        ),
        cloud_endpoint=cloud_endpoint,
        cloud_api_key=env.get("SLUICE_CLOUD_API_KEY") or escalation.get("cloud_api_key"),
        cloud_timeout=_parse_float(
            env.get("SLUICE_CLOUD_TIMEOUT", escalation.get("cloud_timeout", 60.0)), "cloud_timeout"
        ),
        config_path=str(config_path) if config_path else None,
        _env={},
    )
    if cfg.timeout <= 0:
        raise ConfigError("timeout must be greater than zero")
    if cfg.retries < 0:
        raise ConfigError("retries must be zero or greater")
    if not (0 < cfg.server_port < 65536):
        raise ConfigError("server_port must be between 1 and 65535")
    if cfg.max_escalations < 0:
        raise ConfigError("max_escalations must be zero or greater")
    if cfg.escalation_memory_ttl < 0:
        raise ConfigError("escalation_memory_ttl must be zero or greater")
    if cfg.browser_timeout <= 0:
        raise ConfigError("browser_timeout must be greater than zero")
    if cfg.cloud_timeout <= 0:
        raise ConfigError("cloud_timeout must be greater than zero")
    if cfg.browser_wait_ms < 0:
        raise ConfigError("browser_wait_ms must be zero or greater")
    if cfg.cloud_endpoint is not None and not cfg.cloud_endpoint.lower().startswith(("http://", "https://")):
        raise ConfigError("cloud_endpoint must be an http:// or https:// URL")
    return cfg
