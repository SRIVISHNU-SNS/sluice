<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="../assets/brand/sluice-fullmark-reverse.svg">
    <img src="../assets/brand/sluice-fullmark.svg" alt="Sluice" width="190">
  </picture>
</p>

# Structured extraction

`sluice extract` turns a web page into a JSON object with exactly the fields you
ask for. There are two modes:

- **Rule mode** (default) — keyless, deterministic, fast. You describe fields
  with CSS selectors, attributes, metadata, JSON-LD, regex and transforms.
- **LLM mode** (`--llm` / `use_llm=True`) — sends the page Markdown and schema
  to any OpenAI-compatible chat completions endpoint and asks for strict JSON.

Both modes take the same schema object and return the same response envelope.

```bash
sluice extract https://example.com/article \
  --schema examples/schemas/article.json --data-only
```

```python
with Sluice() as app:
    result = app.extract("https://example.com/article", {
        "title": "h1",
        "links": {"selector": "article a", "type": "list", "attr": "href"},
    })
    print(result["data"])
```

The response from the CLI, REST API and SDK is:

```json
{
  "url": "https://example.com/article",
  "extraction": "rules",
  "data": { "title": "The Sluice Article", "links": ["https://example.com/docs/install"] },
  "metadata": { "title": "The Sluice Article", "description": "…", "…": "…" },
  "tokens": 256,
  "receipt": { "grade": "A", "confidence": 0.99, "tokens": 256, "truncated": false, "…": "…" }
}
```

LLM mode sets `"extraction": "llm"` and adds `"model"`. The REST endpoint adds
`"success": true` and (like the CLI and MCP) also includes `escalation` plus the
`tokens` and quality `receipt` of the budgeted source document; see
[rest-api.md](rest-api.md#quality-receipts-and-token-budgets).

All interfaces accept a token budget (`max_tokens` in Python and MCP,
`maxTokens` / `max_tokens` on REST, `--max-tokens N` on the CLI; integer
`1`–`1,000,000`). In LLM mode the model sees the truncated Markdown; in rule
mode extraction still reads the untouched raw HTML, while the returned `tokens`
and `receipt` describe the budgeted document.

## Rule mode

A schema is a JSON object mapping **field names** to **field specs**. Specs have
a `type` (default `text`), a `selector` where relevant, and optional modifiers.

### Shorthand

A string spec is shorthand for a text selector:

```json
{
  "title": "h1",
  "summary": ".summary"
}
```

This is equivalent to:

```json
{
  "title": { "selector": "h1", "type": "text" },
  "summary": { "selector": ".summary", "type": "text" }
}
```

### Field types

| Type | Selector | Result |
| --- | --- | --- |
| `text` *(default)* | optional | Whitespace-normalised text of the first matching element (or the whole root when no selector) |
| `html` | optional | Inner HTML of the first matching element |
| `attr` | optional | Value of the attribute named by `attr` (required) on the first match; `null` if absent |
| `list` | optional | List of text contents of all matches, or of `attr` values when `attr` is given; empty strings and missing attributes are skipped |
| `count` | optional | Number of elements matching the selector |
| `exists` | optional | `true` if at least one element matches |
| `meta` | — | `content` of a `<meta>` tag whose `name`, `property` or `itemprop` matches `name` / `property` / `key` |
| `title` | — | Document title from metadata |
| `jsonld` | — | Look up `path` in the page's JSON-LD objects, or return the list of JSON-LD objects when `path` is omitted |
| `object` | optional (`selector` or `scope`) | Nested object built from `properties`; evaluated inside the first match, or at the document root when no selector is given |
| `constant` | — | Literal value from `value` |

Notes:

- `meta` requires a non-empty `name`, `property` or `key`; otherwise
  `ExtractionError` is raised.
- `attr` requires `attr`; otherwise `ExtractionError` is raised.
- `object` requires a `properties` object; if the selector matches nothing the
  field is `null`.
- JSON-LD `path` uses dotted keys (`"author.name"`) and numeric indices for
  arrays (`"@graph.0.name"`); lookups search all flattened JSON-LD objects
  (including `@graph` entries) for the first value. See
  [metadata.py](../src/sluice/metadata.py).

### Selectors

Selectors are evaluated by Sluice's own CSS selector engine
([selectors.py](../src/sluice/selectors.py)), which supports:

- type, universal, class (`.foo`), id (`#bar`) and attribute selectors
  (`[attr]`, `[attr=value]`, `[attr~=value]`, `[attr^=value]`, `[attr$=value]`,
  `[attr*=value]`, `[attr|=value]`, with `i`/`s` flags where implemented);
- selector lists (`a, b`);
- combinators: descendant (space), child (`>`), adjacent sibling (`+`) and
  general sibling (`~`);
- pseudo-classes including `:first-child`, `:last-child`, `:only-child`,
  `:nth-child(...)`, `:nth-last-child(...)`, `:first-of-type`, `:last-of-type`,
  `:nth-of-type(...)`, `:not(...)`, `:empty`, `:root` and the `:is()` /
  `:where()` groups as supported by the parser;
- text-level pseudo selectors are not supported (Sluice never executes scripts
  or styles).

Unknown or malformed selectors raise `ExtractionError` (mapped to exit code 2 in
the CLI, `422` in the REST API).

### Modifiers

Every field spec can carry these modifiers; they are applied in this order:
type extraction → `regex` → `transform` → `default` / `required`.

| Modifier | Behaviour |
| --- | --- |
| `regex` | Python regex searched against the value. If the pattern has capturing groups, the first group is used; otherwise the whole match. Applied to each element when the value is a list; non-matching items are dropped. Empty matches or a missing value become the default |
| `transform` | One transform name or a list, applied in order: `strip`, `lower`, `upper`, `int` (commas removed), `float` (commas removed). Applied per item for lists. A failed conversion yields the default |
| `default` | Value used when the field ends up `null`, empty or `[]` (lists default to `[]`) |
| `required` | If the final value is `null`, `""` or `[]`, raise `ExtractionError` ("Required field … matched nothing") |
| `absolute` | For URL attributes (`href`, `src`, `poster`, `action`, `data-src`, `cite`), resolve relative values against the page's base URL. Defaults to `true`; set `absolute: false` to keep the raw attribute |

Unknown field types, unknown transforms and invalid regexes raise
`ExtractionError`.

### Complete example

The bundled demo in [examples/extract_demo.py](../examples/extract_demo.py)
exercises every feature offline. Its schema:

```json
{
  "title": "h1",
  "sku": {"selector": "article", "type": "attr", "attr": "data-sku"},
  "brand": {"type": "jsonld", "path": "brand.name"},
  "currency": {"type": "jsonld", "path": "offers.priceCurrency"},
  "price": {
    "selector": ".price",
    "regex": "\\$([\\d.,]+)",
    "transform": ["strip", "float"]
  },
  "rating": {
    "selector": ".byline",
    "regex": "([\\d.]+) / 5",
    "transform": "float"
  },
  "review_count": {
    "selector": ".byline",
    "regex": "\\((\\d+) reviews\\)",
    "transform": "int"
  },
  "summary": ".summary",
  "badges": {"selector": ".badge", "type": "list"},
  "spec_count": {"selector": ".specs li", "type": "count"},
  "has_warranty": {"selector": ".specs li:nth-child(3)", "type": "exists"},
  "links": {"selector": "main a", "type": "list", "attr": "href"},
  "meta": {
    "type": "object",
    "properties": {
      "title": {"type": "title"},
      "description": {"type": "meta", "name": "description"},
      "author": {"type": "meta", "name": "author"}
    }
  },
  "structured": {
    "selector": "article",
    "type": "object",
    "properties": {"heading": "h1", "price_text": ".price"}
  }
}
```

Running `python examples/extract_demo.py` prints:

```json
{
  "title": "Aurora Kettle 1.7L",
  "sku": "AUR-KET-17",
  "brand": "Aurora",
  "currency": "USD",
  "price": 79.0,
  "rating": 4.8,
  "review_count": 214,
  "summary": "A quiet, fast-boiling electric kettle with a stainless steel body.",
  "badges": ["Free shipping", "In stock"],
  "spec_count": 3,
  "has_warranty": true,
  "links": [
    "https://shop.example.com/manuals/aurora-kettle",
    "https://shop.example.com/compare/kettles"
  ],
  "meta": {
    "title": "Aurora Kettle 1.7L — Example Shop",
    "description": "A quiet, fast-boiling electric kettle.",
    "author": "Example Shop"
  },
  "structured": {"heading": "Aurora Kettle 1.7L", "price_text": "$79.00"}
}
```

Ready-to-adapt schemas live in [examples/schemas/](../examples/schemas/):
`article.json` and `product.json`.

### Rule-mode scope

- By default rules run against the **main content** node chosen by the
  readability pass, which removes navigation and footers. Pass `--full`
  (`only_main=False`) to run against the whole document. If the readability
  pass keeps a `<header>` that holds a field you need, `--full` is the simplest
  fix.
- Rule mode requires an HTML response. Plain text, JSON or binary responses
  raise `ExtractionError` / `UnsupportedContentError`.
- Extraction is a pure function over the parsed DOM, metadata and JSON-LD. It
  performs no additional network requests.

### Calling rule mode

```bash
# Inline JSON or a file path
sluice extract URL --schema '{"title": "h1"}'
sluice extract URL --schema ./schema.json --data-only

# Whole page instead of main content
sluice extract URL --schema ./schema.json --full
```

```python
result = app.extract(
    url,
    schema,
    use_llm=False,
    only_main=True,
    respect_robots=False,
)
```

MCP: `sluice_extract` with `url`, `schema`, optional `only_main`,
`respect_robots`, `max_tokens`. REST: `POST /v1/extract` with `url`, `schema`,
optional `useLlm` / `llm`, `onlyMain`, `respectRobots`, `maxTokens`.

## LLM mode

LLM mode hands the scraped Markdown and the schema to a model and asks for a
single JSON object. It works with any OpenAI-compatible `/chat/completions`
endpoint: OpenAI, Azure OpenAI, OpenRouter, Ollama, vLLM, LM Studio, and so on.

```bash
export SLUICE_LLM_API_KEY=sk-...
sluice extract https://example.com/article \
  --schema '{"title": "Article title", "summary": "One-sentence summary", "tags": ["topic tags"]}' \
  --llm --data-only
```

Or point at a local model:

```bash
sluice extract https://example.com/article --schema ./schema.json --llm \
  --llm-base-url http://localhost:11434/v1 --model llama3.1 --llm-key ollama
```

### How the schema is used

In LLM mode the schema is **not** a selector language — it is a description of
the output shape sent to the model inside the prompt. Use natural-language
descriptions as values, for example:

```json
{
  "title": "The article headline",
  "author": "Author's full name, or null",
  "published": "ISO-8601 publication date, or null",
  "summary": "Two-sentence summary",
  "tags": ["Up to five topic tags"]
}
```

The prompt includes the schema JSON and up to **30,000 characters** of the page
Markdown. The model is asked to reply with JSON only, use `null` for missing
values, and not add commentary. Sluice tolerates code fences around the JSON and
extracts the outermost `{...}` object when the model adds stray text, but a
reply that contains no JSON object raises `LLMError`.

### Configuration

| Setting | Environment | `sluice.toml` (`[llm]`) | Default |
| --- | --- | --- | --- |
| API key | `SLUICE_LLM_API_KEY` (falls back to `OPENAI_API_KEY`) | `api_key` | none |
| Base URL | `SLUICE_LLM_BASE_URL` | `base_url` | `https://api.openai.com/v1` |
| Model | `SLUICE_LLM_MODEL` | `model` | `gpt-4o-mini` |

CLI overrides: `--llm-key`, `--llm-base-url`, `--model`. SDK overrides:
`api_key=`, `llm_base_url=`, `model=`, `llm_timeout=60.0`.

| `sluice.toml` | Environment |
| --- | --- |
| `[llm] api_key = "sk-..."` | `SLUICE_LLM_API_KEY` |

The request uses `temperature: 0`, a bearer token, and retries once on HTTP 429
and 5xx responses or connection failures (with a short backoff). Missing keys,
unreachable endpoints, HTTP errors and unparseable output all raise `LLMError`
with code `llm_error` (HTTP 422 in the REST API).

### Prompt-injection warning

Pages you extract are untrusted input. The system prompt instructs the model to
extract only what the schema asks for, but a malicious page can still try to
steer the model. Validate and constrain any extracted data before acting on it
(for example, never feed an extracted URL or command directly into a shell or a
write operation without review).

## Debugging schemas

- Start narrow: one field, `--data-only`, and add fields as they work.
- `--full` reveals whether readability hid an element.
- `--json` output includes the full metadata block, useful for checking base
  URLs and title detection.
- Missing required fields report the field name and exit with code 1
  (`extraction_error`); invalid schema JSON on the CLI exits with code 2.
- In the REST API, invalid schemas return `422 extraction_error` with a
  descriptive message; a missing `schema` field returns `400 invalid_request`.
