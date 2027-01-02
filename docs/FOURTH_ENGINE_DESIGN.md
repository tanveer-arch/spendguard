# Fourth engine design spike: Athena vs. DuckDB/MotherDuck

Status: proposal for maintainer review (issue #36). No adapter, registry,
dependency, pricing or runtime changes are included. The scope is to decide
what can be estimated honestly before execution and reconciled afterward.

## Recommendation

Implement an AWS Athena engine first, limited initially to Athena SQL engine
v3, standard on-demand scan-byte pricing, a configured region/workgroup, and
read-only queries over known S3-backed Glue tables. Athena exposes a measured
scan-byte statistic keyed by execution ID, which maps more cleanly to the
existing ledger than shared compute time does. Use **HEURISTIC** for pre-flight
estimates, including estimates with missing costs. Do not extend the existing
PRECISE (BigQuery), UPPER_BOUND (Snowflake), or HEURISTIC (Databricks) claims.

Defer local DuckDB and managed MotherDuck until the project can distinguish
local resource consumption, per-query metered compute, and allocated
instance-level spend. Athena's preview DuckDB compute engine, reservations,
Spark, federated queries and other billing modes are outside the initial scope.

## Comparison

| Criterion | Athena v3, on-demand SQL | DuckDB (local) | MotherDuck (managed) |
|---|---|---|---|
| Pre-flight signal | EXPLAIN IO / plan and catalog/file metadata; no guaranteed byte total | EXPLAIN estimated cardinalities, file metadata where known | Plan and workload history; local/cloud split and compute time uncertain |
| Billing unit | Bytes scanned, service rounding and regional rate | CPU, memory, disk, network on user's infrastructure; no universal query tariff | Compute mode and size; per-query CU time (Pulse) or active instance time; storage separate |
| Honest estimate tier | HEURISTIC | HEURISTIC (USD unknown without explicit cost model) | HEURISTIC |
| Post-run signal | GetQueryExecution statistics by query execution ID | Profiling/memory/time; not invoice amounts | Query history, execution/active time and billing usage; attribution depends on compute mode |
| Dependency footprint | Optional boto3/botocore and transitive HTTP/auth stack; no warehouse driver | Optional duckdb native wheel; platform/architecture dependent | DuckDB wheel plus MotherDuck extension, network/token and compatibility requirements |
| First release suitability | High for bounded byte-priced scope | Low for dollar-budget governance | Medium after billing attribution validation |

## Mapping to the existing interface

Verified against `src/spendguard/engines/base.py`, `src/spendguard/models.py`,
`src/spendguard/tools/run.py` and the existing Databricks adapter.

- `Engine.estimate(sql, warehouse=None) -> Estimate`: never execute the
  submitted statement. Return engine name, tier, nullable estimated bytes/USD,
  caveats and SQL hash. Interpret warehouse as a configured Athena workgroup
  (not an arbitrary credential or region override).
- `Engine.execute(sql, max_rows=1000, **kwargs) -> tuple[list[dict], str]`:
  submit only after budget authorization; return capped rows and the actual
  query execution ID. Row limit is a retrieval limit, not a scan/spend limit.
- `Engine.fetch_actual_cost(query_id) -> ActualCost`: retrieve measured usage
  and rate-derived charge where supported; document that this is not the
  customer's invoice. The current model has nullable billed bytes and USD.
- `MissingCredentialsError`: actionable missing SDK, profile/region or
  credentials error when a method needs them, not on import. No network or
  credentials at import time. Distinguish permission errors from no data.

## Athena estimate design

1. Resolve configured workgroup, region, catalog/database and pricing mode. Only
   allow the v3 on-demand scan model in the first implementation; if unknown,
   leave cost unknown.
2. Inspect a validated single read-only query using EXPLAIN (TYPE IO, FORMAT
   JSON) where supported; do not run EXPLAIN ANALYZE, a LIMIT probe, or the
   original query. EXPLAIN may access Glue metadata (which can incur charges).
   Reject multiple statements and unsupported syntax; never pass unvalidated
   user SQL through a metadata-query wrapper.
3. Resolve referenced tables and known partition locations using bounded
   catalog/metadata lookups. For supported plain S3 tables, sum selected
   physical object sizes only where planning and listing assumptions are
   defensible; handle repeated scans, partition predicates, missing statistics,
   stale metadata, compression, column pruning and file format caveats.
   Counts or optimizer row estimates alone do not imply bytes. Do not infer
   precise bytes from logical cardinalities. Bound pagination/time; if coverage
   is incomplete or data uses unsupported formats/sources, return null.
4. For a known estimated scan size, convert using the region's verified pricing
   units and rate, rounding up to the service's MB unit with its 10 MB minimum
   for chargeable scans. For example, with illustrative 10 MB minimum and rate
   R per TB, a known 2 MB chargeable estimate maps to 10 MB × R / (MB per TB).
   Keep units explicit and validate the unit conversion against AWS billing
   examples before hard-coding it; missing price means null, not zero.
5. Always label the estimate HEURISTIC. Explain that object sizes can over- or
   under-estimate actual scan volume, that caching and partition/column pruning
   alter cost, and that ancillary AWS charges are excluded. A workgroup bytes
   cutoff is a runtime protection mechanism, not an estimate or a guaranteed
   dollar cap; canceled queries may still incur charges.

### Execution and reconciliation

Use StartQueryExecution, bounded polling of GetQueryExecution, cancellation
with StopQueryExecution on timeout, and paginated GetQueryResults up to max_rows.
Use the configured workgroup and result location; respect enforced workgroup
settings. Use idempotency tokens for submission retries. Do not fetch entire
result sets before applying the row cap.

For the returned execution ID, read query status, effective engine, workgroup
and Statistics.DataScannedInBytes. Validate billing mode at execution time
rather than assuming the current config applies to a historical run. Read
ResultReuseInformation.ReusedPreviousResult where present. For a supported,
chargeable execution with observed bytes and verified execution-region rate,
apply the published minimum and rounding to derive the scan charge. Preserve
the measured raw bytes separately from billing-rounded bytes (document which
is recorded in billed_bytes). Reused results and non-chargeable statements
must follow documented pricing rules, not the 10 MB minimum mechanically.
Failed and canceled executions differ; never invent a zero or invoice total
when status or usage is incomplete. Exclude S3, Glue, transfer and other
ancillary costs; discounts, credits, taxes and reservations are not observable
from query statistics. Reconcile aggregate scan charges with AWS Cost and
Usage Reports only as a later validation step, not as a promised per-query join.
Keep unknown values null and mark pending/unsupported reconciliation explicitly.

## DuckDB and MotherDuck alternative

For local DuckDB, EXPLAIN gives plan/cardinality hints, and post-run profiling
can measure execution and resource metrics. Neither gives a universal USD
price. An explicitly configured CPU/time/storage tariff might produce a
directional local allocation, not a vendor invoice. Leave USD null by default;
a local run can still consume paid VM/storage/network resources. Avoid
EXPLAIN ANALYZE and external table functions during estimation; even binding
or discovering remote sources can require I/O, so restrict the supported
statements and sources before planning.

MotherDuck adds managed compute and hybrid local/cloud execution. Estimate
cloud compute time from plan and historical workload, selected instance/mode,
and verified rate; do not claim an exact pre-flight runtime. Pulse's metered
compute differs from continuously active instances, for which idle and shared
time cannot be assigned exactly to each query. Query history and usage views
can support reconciliation only after verifying permissions, identifiers,
units, retention, lag, instance-mode billing, and local/cloud split. For
per-query metering, match the service query ID and observed billing units
where available. Otherwise allocate active instance cost with explicit
weights and idle remainder; do not present it as actual query billing.
Storage is not per-query compute. Without attributable usage and rate,
`ActualCost.billed_cost_usd` stays null. No reconciliation is wired by this
proposal.

## Integration and safety gates for an implementation PR

- Add an optional SDK extra (e.g. `athena` for boto3), pinned/tested with
  supported Python versions. Compare wheel size and cold import cost in CI
  rather than asserting an unmeasured size. Do not impose extra dependencies
  on existing engines. Use normal AWS credential provider chain, least-privilege
  workgroup/catalog/result permissions, and no committed credentials.
- Prefer a validated rate table per region with provenance/date and configurable
  overrides; verify against provider pricing, with no default for unknown
  regions or billing modes. No cloud calls in offline unit tests.
- Existing run_query_bounded skips its per-call cap comparison when the
  estimate is null. Before enabling this adapter for bounded execution,
  explicitly verify that unknown-cost decisions fail closed or require
  informed approval; no bypass of a caller's hard cap. Unknown actuals must not
  be counted as zero or train the ledger calibration. The current runner
  reports "reconciled" on any successful fetch call; improve this contract in
  the implementation PR so null actuals remain pending/unavailable.
- Keep SQL hashes for ledger attribution; avoid logging raw SQL, IDs or
  credentials. A query ID is returned only where the existing API contract
  needs it; do not persist new sensitive identifiers in logs.
- Do not register a new engine or expose it to agent execution until the
  maintainer approves this design and the supported pricing path, guardrail
  behavior and live reconciliation have been validated.

## Proposed test matrix (future implementation)

| Offline mocked test | Expected behavior |
|---|---|
| Import with no SDK/credentials | Import succeeds; method gives actionable missing-credential/dependency error |
| EXPLAIN IO with known partitions | Metadata-only operation, HEURISTIC, no original-query submission |
| Unknown table, partial listing, unsupported billing mode | Null cost and explanatory caveat; no fabricated bytes |
| Known bytes below/equal/above rounding boundary | Correct rounding/minimum and explicit regional rate |
| Unknown regional price | Nullable USD, not zero |
| Unknown estimate with caller hard cap | Reject before submission |
| Paged results, max_rows, timeout and retry | Capped retrieval, cancel timeout, no duplicate launch |
| Measured scan bytes, reused result, missing statistics | Appropriate scan calculation or explicit unknown; no empty-to-zero coercion |
| Failed/canceled query and rate-mode mismatch | Apply only supported documented charges or leave unknown |
| Missing actual and repeated reconciliation | No calibration from unknown, no double-counting |
| Existing engines | Unchanged tiers and behavior |

Live verification (requires maintainer-approved, budget-limited AWS account):
compare known small partitioned/unpartitioned sample scans with query
statistics and billed usage, verify cutoff/cancel and result reuse, check
matching region and pricing units, and measure dependency installation size.
No live resources or paid tests have been run for this doc.

## References

- [Athena pricing](https://aws.amazon.com/athena/pricing/)
- [Athena EXPLAIN and EXPLAIN ANALYZE](https://docs.aws.amazon.com/athena/latest/ug/athena-explain-statement.html)
- [Athena query statistics](https://docs.aws.amazon.com/athena/latest/APIReference/API_QueryExecutionStatistics.html)
- [Athena result reuse](https://docs.aws.amazon.com/athena/latest/ug/reusing-query-results.html)
- [Athena data usage controls](https://docs.aws.amazon.com/athena/latest/ug/workgroups-setting-control-limits-cloudwatch.html)
- [Boto3 GetQueryExecution](https://docs.aws.amazon.com/boto3/latest/reference/services/athena/client/get_query_execution.html)
- [DuckDB query profiling](https://duckdb.org/docs/stable/sql/statements/profiling)
- [MotherDuck pricing](https://motherduck.com/product/pricing/)
- [MotherDuck compute monitoring and query history](https://motherduck.com/blog/april-2026-product-roundup/)

Decision requested: approve the scoped Athena design, or prioritize a
MotherDuck-specific metering study. A separate implementation issue/PR follows
approval; this spike does not change current runtime behavior.
