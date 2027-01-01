<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/brand/sluice-fullmark-reverse.svg">
    <img src="assets/brand/sluice-fullmark.svg" alt="Sluice" width="200">
  </picture>
</p>

# Security Policy

## Supported versions

Sluice is pre-1.0. Security fixes are shipped on the latest release line.

| Version | Supported |
| --- | --- |
| 0.1.x | ✅ |

## Reporting a vulnerability

Please **do not** open a public issue for security problems.

Report privately through GitHub's [Report a vulnerability](https://github.com/SRIVISHNU-SNS/sluice/security/advisories/new)
form. Include:

- A description of the issue and its impact.
- Steps to reproduce (a minimal proof of concept is ideal).
- Affected version and Python version.
- Any suggested mitigation.

You can expect an acknowledgement within 72 hours and a status update within
7 days. Once a fix is released, we will publish a GitHub Security Advisory and
credit you unless you prefer to stay anonymous.

## Security model and hardening notes

Sluice is designed to run on a developer's machine or inside a trusted
network boundary. Keep the following in mind when deploying it:

- **Local network exposure.** `sluice serve` binds to `127.0.0.1` by default.
  If you bind it to a public interface, set `SLUICE_API_KEY` (or `--api-key`)
  so every `/v1/*` route requires a bearer token. `/health`, `/` and
  `/v1/openapi.json` stay public. There is no TLS termination in Sluice;
  put it behind a reverse proxy if traffic leaves the host.
- **SSRF surface.** The scraper and API fetch whatever URL they are given,
  including loopback and private-network addresses. Do not expose Sluice's
  HTTP API to untrusted users without an egress proxy or network policy.
- **Request limits.** Request bodies are capped at 2 MiB, batch requests at
  200 URLs, crawl concurrency at 16 workers, and crawl job size is bounded by
  `maxPages`. Raise limits only when you control the clients.
- **HTML is never executed.** Sluice parses HTML with its own pure-Python DOM
  parser and never runs JavaScript, so script payloads are not executed.
  `script`/`style` content is stripped from Markdown output.
- **Untrusted content in prompts.** `sluice extract --llm` sends scraped page
  text to an LLM provider you configure. Treat instructions found in web pages
  as untrusted input and validate extracted data before acting on it.
- **Secrets at rest.** API keys and tokens are read from environment variables
  or `sluice.toml`; `sluice config show` masks them. Prefer environment
  variables or a secret manager over committing keys to a config file.
- **SQLite store.** `~/.sluice/sluice.db` contains scraped content, cached
  responses and crawl history. Treat it as sensitive; file permissions are left
  to your operating system.
- **Dependency surface.** Sluice has no runtime dependencies: everything runs
  on the Python standard library. This keeps the supply chain small, and means
  security advisories in third-party packages do not affect the runtime.
- **robots.txt.** Sluice honours `robots.txt` where requested (the default for
  crawl and map). This is an etiquette mechanism, not a security boundary.
