"""Structured extraction: rule-based schemas (CSS selectors/JSON-LD) and optional LLM mode."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urljoin, urlsplit

from .config import DEFAULT_LLM_BASE_URL, DEFAULT_LLM_MODEL
from .dom import Element, find_all, inner_html, text_content
from .errors import ExtractionError, LLMError
from .metadata import _jsonld_lookup, flatten_json_ld
from .selectors import query, query_all

_WS_RE = re.compile(r"\s+")
_URL_ATTRS = frozenset({"href", "src", "poster", "action", "data-src", "cite"})


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


class Extractor:
    """Apply a declarative extraction schema to a parsed DOM.

    A schema maps field names to specs::

        {
          "title": {"selector": "h1", "type": "text"},
          "links": {"selector": "article a", "type": "list", "attr": "href"},
          "author": {"selector": ".byline", "regex": "by (.+)"},
          "jsonld": {"type": "jsonld", "path": "author.name"}
        }
    """

    def __init__(
        self,
        root: Element,
        base_url: str = "",
        metadata: dict[str, Any] | None = None,
        json_ld: list[Any] | None = None,
    ) -> None:
        self.root = root
        self.base_url = base_url or ""
        self.metadata = metadata or {}
        if json_ld is None:
            json_ld = self.metadata.get("json_ld") or []
        self.json_ld = list(json_ld)
        self._jsonld_objects = flatten_json_ld(self.json_ld) if self.json_ld else []

    # -- public API -------------------------------------------------------
    def extract(self, schema: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(schema, dict):
            raise ExtractionError("Extraction schema must be a JSON object of field specs")
        result: dict[str, Any] = {}
        for name, spec in schema.items():
            result[name] = self._field(name, spec)
        return result

    # -- field handling ---------------------------------------------------
    def _field(self, name: str, spec: Any) -> Any:
        if isinstance(spec, str):
            spec = {"selector": spec}
        if not isinstance(spec, dict):
            raise ExtractionError(f"Schema field {name!r} must be an object or a selector string")
        field_type = str(spec.get("type", "text")).lower()
        try:
            if field_type == "constant":
                value: Any = spec.get("value")
            elif field_type == "meta":
                meta_key = str(spec.get("name") or spec.get("property") or spec.get("key") or "").strip()
                if not meta_key:
                    raise ExtractionError(f"Field {name!r}: type 'meta' requires a 'name' or 'property'")
                value = self._meta(meta_key)
            elif field_type == "title":
                value = self.metadata.get("title")
            elif field_type == "jsonld":
                path = spec.get("path")
                if path:
                    value = _jsonld_lookup(self._jsonld_objects, str(path))
                else:
                    value = self._jsonld_objects or None
            elif field_type == "object":
                value = self._object(name, spec)
            else:
                value = self._selector_field(name, spec, field_type)
            value = self._postprocess(spec, value, field_type)
        except re.error as exc:
            raise ExtractionError(f"Invalid regex for field {name!r}: {exc}") from exc
        if spec.get("required") and value in (None, "", []):
            raise ExtractionError(f"Required field {name!r} matched nothing")
        return value

    def _object(self, name: str, spec: dict[str, Any]) -> dict[str, Any] | None:
        properties = spec.get("properties")
        if not isinstance(properties, dict):
            raise ExtractionError(f"Field {name!r}: type 'object' requires a 'properties' object")
        selector = spec.get("selector") or spec.get("scope") or ""
        scope = query(self.root, selector) if selector else self.root
        if scope is None:
            return None
        nested = Extractor(scope, self.base_url, self.metadata, self.json_ld)
        return nested.extract(properties)

    def _selector_field(self, name: str, spec: dict[str, Any], field_type: str) -> Any:
        selector = str(spec.get("selector") or "").strip()
        elements = query_all(self.root, selector) if selector else [self.root]
        if field_type == "text":
            element = elements[0] if elements else None
            return _clean(text_content(element)) if element is not None else None
        if field_type == "html":
            element = elements[0] if elements else None
            return inner_html(element).strip() if element is not None else None
        if field_type == "attr":
            attr = str(spec.get("attr") or "").strip().lower()
            if not attr:
                raise ExtractionError(f"Field {name!r}: type 'attr' requires an 'attr' name")
            element = elements[0] if elements else None
            if element is None or attr not in element.attrs:
                return None
            return self._maybe_absolute(attr, element.attrs[attr], spec)
        if field_type == "list":
            attr = str(spec.get("attr") or "").strip().lower() or None
            values: list[Any] = []
            for element in elements:
                if attr:
                    raw = element.attrs.get(attr)
                    if raw is None:
                        continue
                    item: Any = self._maybe_absolute(attr, raw, spec)
                else:
                    item = _clean(text_content(element))
                if item not in (None, ""):
                    values.append(item)
            return values
        if field_type == "count":
            return len(elements)
        if field_type == "exists":
            return bool(elements)
        raise ExtractionError(f"Unknown field type {field_type!r} for field {name!r}")

    def _maybe_absolute(self, attr: str, value: str, spec: dict[str, Any]) -> str | None:
        text = (value or "").strip()
        if not text:
            return None
        if spec.get("absolute", True) and attr in _URL_ATTRS and self.base_url:
            try:
                absolute = urljoin(self.base_url, text)
                if urlsplit(absolute).scheme.lower() in ("http", "https"):
                    return absolute
            except ValueError:  # pragma: no cover
                pass
        return text

    def _meta(self, name: str) -> str | None:
        wanted = name.strip().lower()
        if not wanted:
            return None
        for meta in find_all(self.root, "meta"):
            for key in ("name", "property", "itemprop"):
                if (meta.get(key) or "").strip().lower() == wanted:
                    content = meta.get("content")
                    if content is not None and content.strip():
                        return content.strip()
        return None

    @staticmethod
    def _apply_regex(pattern: re.Pattern[str], value: Any) -> Any:
        if not isinstance(value, str):
            value = str(value)
        match = pattern.search(value)
        if not match:
            return None
        return match.group(1) if pattern.groups else match.group(0)

    @staticmethod
    def _apply_transform(funcs: list[str], value: Any) -> Any:
        for func in funcs:
            if func == "strip":
                value = str(value).strip()
            elif func == "lower":
                value = str(value).lower()
            elif func == "upper":
                value = str(value).upper()
            elif func == "int":
                value = int(str(value).strip().replace(",", ""))
            elif func == "float":
                value = float(str(value).strip().replace(",", ""))
            else:
                raise ExtractionError(f"Unknown transform {func!r}")
        return value

    def _postprocess(self, spec: dict[str, Any], value: Any, field_type: str) -> Any:
        default = spec.get("default", [] if field_type == "list" else None)
        regex = spec.get("regex")
        if regex is not None and value is not None:
            pattern = re.compile(str(regex))
            if isinstance(value, list):
                value = [item for item in (self._apply_regex(pattern, v) for v in value) if item is not None]
            else:
                value = self._apply_regex(pattern, value)
        transform = spec.get("transform")
        if transform and value is not None:
            funcs = [transform] if isinstance(transform, str) else list(transform)
            try:
                if isinstance(value, list):
                    value = [self._apply_transform(funcs, item) for item in value]
                else:
                    value = self._apply_transform(funcs, value)
            except (ValueError, TypeError):
                value = None
        if value is None or (isinstance(value, list) and not value):
            return default
        return value


def extract_structured(
    root: Element,
    schema: dict[str, Any],
    *,
    base_url: str = "",
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return Extractor(root, base_url, metadata).extract(schema)


def _parse_llm_json(content: str) -> dict[str, Any]:
    text = content.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError):
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise LLMError("LLM response did not contain a JSON object") from None
        try:
            parsed = json.loads(text[start : end + 1])
        except (ValueError, TypeError) as exc:
            raise LLMError(f"Could not parse LLM response as JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise LLMError("LLM response must be a JSON object")
    return parsed


def llm_extract(
    markdown: str,
    schema: dict[str, Any],
    *,
    api_key: str | None,
    base_url: str = DEFAULT_LLM_BASE_URL,
    model: str = DEFAULT_LLM_MODEL,
    timeout: float = 60.0,
    max_chars: int = 30000,
    retries: int = 1,
) -> dict[str, Any]:
    """Extract structured data with any OpenAI-compatible chat completions endpoint."""
    if not api_key:
        raise LLMError(
            "No LLM API key configured. Set SLUICE_LLM_API_KEY or pass --llm-key, "
            "or run extraction without --llm for keyless rule-based extraction."
        )
    if not isinstance(schema, dict):
        raise ExtractionError("Extraction schema must be a JSON object")
    endpoint = base_url.rstrip("/") + "/chat/completions"
    system_prompt = (
        "You are a precise information extraction engine. Extract data from the user's "
        "Markdown document and reply with a single JSON object matching the requested schema. "
        "Use null for missing values. Do not include commentary or code fences."
    )
    user_prompt = (
        "Schema (JSON object describing the desired output fields):\n"
        + json.dumps(schema, ensure_ascii=False)
        + "\n\nDocument:\n"
        + markdown[:max_chars]
    )
    payload = {
        "model": model,
        "temperature": 0,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        endpoint,
        data=data,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Sluice",
        },
    )
    attempts = max(0, retries) + 1
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8", errors="replace")
            break
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:  # pragma: no cover
                pass
            last_error = LLMError(f"LLM request failed with HTTP {exc.code}: {detail}".strip())
            if exc.code in (429, 500, 502, 503, 504) and attempt < attempts - 1:
                time.sleep(0.5 * (attempt + 1))
                continue
            raise last_error from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error = LLMError(f"Could not reach LLM endpoint {endpoint}: {exc}")
            if attempt < attempts - 1:
                time.sleep(0.5 * (attempt + 1))
                continue
            raise last_error from exc
    else:  # pragma: no cover - loop always breaks or raises
        raise last_error or LLMError("LLM request failed")

    try:
        parsed = json.loads(body)
        content = parsed["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise LLMError(f"Unexpected LLM response shape: {exc}") from exc
    if not isinstance(content, str):
        raise LLMError("LLM response content was not text")
    return _parse_llm_json(content)
