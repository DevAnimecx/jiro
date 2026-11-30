# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| 0.5.x   | ✅ |
| < 0.5   | ❌ |

## Reporting a Vulnerability

We take security seriously. If you discover a security vulnerability in Jiro,
please **do not open a public GitHub issue**.

Instead, report it privately:

- **GitHub Security Advisories**: use the "Security" tab → "Report a vulnerability"
- **Email**: security@blackvault.dev (PGP optional)

We will acknowledge within **48 hours**, aim for a fix within **7 days** for
critical issues, and coordinate a public disclosure after a patch is released.

## Scope

This policy covers the Jiro Search API and CLI (`jirosearch` on PyPI, the
`ghcr.io/devanimecx/jiro` container). There is no hosted service to report against.

## Security Features

- **Authentication** — API keys, JWT, and OIDC; disabled by default for
  localhost development.
- **Rate Limiting** — per-identity RPM, backed by Redis when configured.
- **SSRF Protection** — internal network access blocked on scrape.
- **RBAC** — role-based access control for shared deployments.
- **Audit Logging** — tamper-evident request/response audit chain.
- **Encryption** — field-level and secrets-at-rest encryption.

## Responsible Use Note

Jiro is a web-scraping and search tool. Users are responsible for complying with
each search engine's Terms of Service, `robots.txt`, and applicable law
(including GDPR/CCPA data-handling requirements). Jiro ships a compliance layer
(robots.txt parsing, ToS tracking, audit logging) to help — but compliance is
the operator's responsibility.

## Supply Chain

- Dependencies are pinned in `pyproject.toml`.
- Docker images are built from `python:3.11-slim` with reproducible layers.
- SBOM generation and image signing are not implemented yet.
