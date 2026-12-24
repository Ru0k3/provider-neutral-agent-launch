## What changed

<!-- One or two sentences. Link the issue if there is one. -->

## Why

<!-- The problem this solves, or the hole it closes. -->

## How it was verified

<!-- Exact commands and results, for example:
     pytest -m "not integration" -q  ->  NN passed
     ruff check tests scripts examples
     docker compose config --quiet
     terraform -chdir=infra/terraform validate
-->

## Checklist

- [ ] Tests added or updated for the changed behavior
- [ ] No real credentials, keys, or personal data in the diff
- [ ] Model IDs, prices, and limits verified against current provider docs (or removed)
- [ ] README / CHANGELOG updated if behavior, layout, or commands changed
- [ ] External-write behavior still starts disabled, mocked, or dry-run by default
