"""robots.txt parsing and caching."""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from .errors import FetchError
from .fetch import Fetcher

_SITEMAP_RE = re.compile(r"(?im)^\s*sitemap\s*:\s*(\S+)\s*$")


@dataclass
class RobotsRules:
    parser: RobotFileParser | None = None
    allow_all: bool = False
    disallow_all: bool = False
    crawl_delay: float | None = None
    sitemaps: list[str] = field(default_factory=list)

    def can_fetch(self, url: str, user_agent: str) -> bool:
        if self.disallow_all:
            return False
        if self.allow_all or self.parser is None:
            return True
        try:
            return bool(self.parser.can_fetch(user_agent, url))
        except Exception:  # pragma: no cover - robotparser is defensive already
            return True


def _extract_crawl_delay(text: str, user_agent: str) -> float | None:
    """Find the Crawl-delay for ``user_agent`` (the stdlib parser ignores it).

    Groups are parsed according to RFC 9309: consecutive ``User-agent`` lines
    share the rules that follow. An exact agent token wins over the ``*`` group.
    """
    token = (user_agent or "").split("/")[0].strip().lower()
    groups: list[tuple[list[str], float | None]] = []
    agents: list[str] = []
    delay: float | None = None
    saw_rule = False

    def close_group() -> None:
        if agents and delay is not None:
            groups.append((list(agents), delay))

    for raw_line in text.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, _, value = line.partition(":")
        field = field.strip().lower()
        value = value.strip()
        if field == "user-agent":
            if saw_rule:
                close_group()
                agents = []
                delay = None
                saw_rule = False
            if value:
                agents.append(value.lower())
        elif field == "crawl-delay":
            saw_rule = True
            try:
                parsed = float(value)
            except ValueError:
                continue
            if parsed >= 0 and delay is None:
                delay = parsed
        elif field in ("allow", "disallow"):
            saw_rule = True
    close_group()

    wildcard: float | None = None
    for group_agents, group_delay in groups:
        tokens = [agent.split("/")[0].strip() for agent in group_agents]
        if token and token in tokens:
            return group_delay
        if "*" in tokens and wildcard is None:
            wildcard = group_delay
    return wildcard


def parse_robots(text: str, user_agent: str = "*") -> RobotsRules:
    """Parse robots.txt content into :class:`RobotsRules`."""
    if not text or not text.strip():
        return RobotsRules(allow_all=True)
    parser = RobotFileParser()
    parser.parse(text.splitlines())
    sitemaps: list[str] = []
    try:
        parsed_maps = parser.site_maps() or []
    except Exception:  # pragma: no cover
        parsed_maps = []
    for entry in parsed_maps:
        if entry not in sitemaps:
            sitemaps.append(entry)
    for match in _SITEMAP_RE.finditer(text):
        entry = match.group(1).strip()
        if entry not in sitemaps:
            sitemaps.append(entry)
    crawl_delay = _extract_crawl_delay(text, user_agent)
    return RobotsRules(parser=parser, crawl_delay=crawl_delay, sitemaps=sitemaps)


class RobotsCache:
    """Fetches and caches robots.txt rules per origin."""

    def __init__(
        self,
        fetcher: Fetcher,
        *,
        user_agent: str | None = None,
        strict: bool = False,
        ttl: float = 3600.0,
    ) -> None:
        self.fetcher = fetcher
        self.user_agent = user_agent or fetcher.options.user_agent
        self.strict = strict
        self.ttl = ttl
        self._lock = threading.Lock()
        self._cache: dict[str, RobotsRules] = {}

    @staticmethod
    def _origin(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}"

    def for_url(self, url: str) -> RobotsRules:
        origin = self._origin(url)
        with self._lock:
            cached = self._cache.get(origin)
        if cached is not None:
            return cached
        rules = self._load(origin)
        with self._lock:
            self._cache[origin] = rules
        return rules

    def _load(self, origin: str) -> RobotsRules:
        try:
            response = self.fetcher.fetch(origin + "/robots.txt", cache_ttl=self.ttl)
        except FetchError:
            return self._error_rules()
        if response.status == 200:
            text = response.body.decode("utf-8", errors="replace")
            return parse_robots(text, self.user_agent)
        if 400 <= response.status < 500:
            # 404/410 and other client errors mean "no robots.txt": allow everything.
            return RobotsRules(allow_all=True)
        return self._error_rules()

    def _error_rules(self) -> RobotsRules:
        if self.strict:
            return RobotsRules(disallow_all=True)
        return RobotsRules(allow_all=True)

    def can_fetch(self, url: str) -> bool:
        return self.for_url(url).can_fetch(url, self.user_agent)

    def crawl_delay(self, url: str) -> float | None:
        return self.for_url(url).crawl_delay

    def sitemaps(self, url: str) -> list[str]:
        return list(self.for_url(url).sitemaps)
