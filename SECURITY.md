# Security policy

## Reporting a vulnerability

Please report vulnerabilities privately through GitHub Security Advisories:

https://github.com/Ru0k3/provider-neutral-agent-launch/security/advisories/new

Do not open a public issue, and do not include real API keys, tokens, or
personal data in a report. Include what you found, how to reproduce it with
test credentials, and the impact you believe it has. You should get an
acknowledgement within a few days; a fix or a written explanation follows
once the report is understood.

## Supported versions

Only the latest release on `main` is supported. There are no long-term
support branches; fixes land on `main` and are noted in `CHANGELOG.md`.

## Security posture of the reference service

The service in `examples/render-agent/` is a reference implementation, not
a turnkey production system. What it does enforce:

- Authentication fails closed. With `REQUIRE_API_KEY=true` and no keys
  configured, or a non-mock provider selected with no tenant keys configured, the service
  returns `503` instead of serving traffic. Mock mode without auth is for
  local development only.
- API keys are stored as SHA-256 hashes (`AGENT_API_KEYS`), compared in
  constant time, and scoped to a tenant. Optional `X-Tenant-ID` must match
  the authenticated tenant; `X-User-ID` isolates conversation history per
  user within a tenant.
- `/metrics` fails closed: it requires a valid key whenever keys are
  configured, `REQUIRE_API_KEY=true`, or a real provider is selected. `/health` returns only
  `{"status": "ok"}`.
- Input size caps, per-tenant+IP and per-tenant+user+IP rate limiting with `Retry-After`
  (rotating `X-User-ID` does not reset the limit), rate
  limiting of repeated failed authentication, and generic `502` provider
  errors that leak no internal detail.
- Provider keys travel in headers, never in URLs, and must come from the
  environment or a secret manager — never from committed files.

What a production deployment still needs beyond this reference: TLS
termination, a real secret manager with rotation, tool authorization and
approval workflows for external writes, backups, alerting, audit logging,
and an incident-response plan. The skill's security checklist covers these;
treat the example as the floor, not the ceiling.

## Secrets in this repository

CI runs a gitleaks scan over the full history on every change, and
`.gitignore` covers environment files, key material, and Terraform state
and variable files. If you believe a secret was committed, rotate it first,
then report it through the advisory link above.
