## Summary

<!-- Describe what changed and why. Link the issue with "Closes #N" or "Fixes #N". -->

## Approach & plan

<!-- Briefly explain the implementation approach and any trade-offs. -->

## Tests

<!-- List tests run and their results (never claim checks you did not run). -->

- [ ] `pytest -q`
- [ ] `ruff check src tests`

## Screenshots (if UI / output changed)

<!-- Optional: attach screenshots or CLI output for visible changes. -->

## Checklist

- [ ] I read `CONTRIBUTING.md` before starting.
- [ ] I linked the related issue (`Closes #N`).
- [ ] Accuracy tiers remain truthful (BigQuery `PRECISE` / Snowflake `UPPER_BOUND` / Databricks `HEURISTIC`).
- [ ] Unknown cost/tokens are never rendered or serialized as `$0` / `0`.
- [ ] No secrets, credentials, or raw SQL/query IDs are logged or committed.
