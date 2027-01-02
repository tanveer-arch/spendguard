# spendguard 💰

[![PyPI version](https://img.shields.io/pypi/v/spendguard-mcp.svg)](https://pypi.org/project/spendguard-mcp/)
![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)
![Hacktoberfest](https://img.shields.io/badge/Hacktoberfest-opted--in-orange.svg)

**Your AI agent has a company credit card and no spending limit. spendguard is the bouncer.**

Give an agent a "run SQL" tool on BigQuery or Snowflake and it will happily `SELECT *` a billion-row table and burn $4 before you've finished your coffee. Nobody watches the meter. spendguard is a drop-in MCP server that sits between your agent and the warehouse: it previews the dollar cost *before* every query, enforces budgets, learns how accurate its estimates are, and suggests cheaper rewrites when a query blows the budget.

Not a previewer — a **spend governor**.

## Quick start

Follow the [per-client setup guide](docs/SETUP.md) to install the local
stdio server and connect Claude Code, Claude Desktop, Cursor, or VS Code
Copilot. See the [sample configuration](examples/.mcp.json.example) for
warehouse environment variable names.

Alternatively, run the published PyPI package with `uvx` (install
[uv](https://docs.astral.sh/uv/) first):

```sh
uvx --from spendguard-mcp --with "mcp<2" spendguard
```

The distribution is named `spendguard-mcp`, but its executable is
`spendguard`. The explicit `mcp<2` constraint keeps the currently
published package compatible with the FastMCP API used by this release.
The [sample client configuration](examples/.mcp.json.example) shows the
matching `uvx` arguments.

First verify the connection using `describe_engine_capabilities`. The
guide explains how to add credentials privately before estimating or
executing SQL.

Then ask your agent:

> *"Using spendguard, how much will this query cost before you run it?"*

```jsonc
// estimate_query_cost("bigquery", "SELECT * FROM proj.ds.events_2025")
{
  "accuracy_tier": "PRECISE",
  "estimated_bytes": 1409286144,
  "estimated_cost_usd": 0.0081,
  "caveats": []
}

// run_query_bounded("bigquery", "SELECT * FROM ...", "max_estimated_cost_usd": 5.0)
{ "status": "refused", "reason": "over_call_cap",
  "detail": "Estimated $12.40 exceeds your per-call cap $5.00.",
  "suggestion": "Call suggest_cheaper_query with this SQL..." }

// spend_report()
{ "bigquery": { "actual_usd": 3.21, "queries": 41 }, ... }
```

## The tools

| Tool | What it does |
|---|---|
| `describe_engine_capabilities` | What each engine can/can't tell you — the honesty contract, first |
| `estimate_query_cost` | Free pre-flight estimate, calibrated from your ledger history |
| `run_query_bounded` | Estimate → budget gate → execute → reconcile actual billed cost |
| `spend_report` | Reconciled spend per engine + calibration state |
| `set_budget` | Persist a daily/session cap or confirm-above threshold |
| `suggest_cheaper_query` | Concrete rewrites: LIMIT injection, partition filters, SELECT \* guidance |

## Proven live

We tested the full governor loop end-to-end on live BigQuery with the public `bigquery-public-data.samples.shakespeare` dataset. The dry-run returned a **PRECISE** estimate of 1,332,943 bytes (≈ $0.000008). The actual billed cost came back ~8× higher (≈ $0.00006) — consistent with BigQuery’s on-demand minimum-billing rules. After reconciliation, the ledger auto-calibrated the BigQuery engine factor from 1.0 → 3.06 in a single query.

## How it works

```
       agent
         │
         ▼
   ┌──────────────────────────────────────────────┐
   │  spendguard                              │
   │                                              │
   │  1. estimate    ─ free dry-run, $ figure    │
   │  2. budget gate ─ refuse / rewrite if over  │
   │  3. execute     ─ run on warehouse          │
   │  4. reconcile   ─ actual billed cost        │
   │  5. ledger      ─ update calibration        │
   └──────────────────────────────────────────────┘
         │
         ▼
     warehouse
   (BigQuery · Snowflake · Databricks)
```

## Accuracy tiers — we tell you how much to trust the number

| Engine | Tier | How |
|---|---|---|
| BigQuery | **PRECISE** | Free dry run → estimated bytes scanned × $6.25/TiB, subject to billing caveats |
| Snowflake | **UPPER_BOUND** | `EXPLAIN USING JSON` plan → largest byte figure as bound; dollars assume one 60s minimum billing window |
| Databricks | **HEURISTIC** | No dry-run API exists — warehouse size × plan-shape runtime × $/DBU, then **calibrated against `system.billing.usage` actuals** over time |

Every estimate carries its tier and caveats.

### Known limitations

- **BigQuery on-demand minimum billing:** [Google Cloud pricing](https://cloud.google.com/bigquery/pricing) describes a minimum of 10 MB (10 MiB, or 10,485,760 bytes) per query and per referenced table, plus rounding to the next MB. A dry run below that threshold can understate billable bytes. Spendguard flags such estimates rather than changing their raw bytes or dollar calculation; even larger estimates may differ from billed bytes because of per-table minimums. Cached results and free-tier allowances can reduce actual charges, and this minimum does not apply to capacity billing.
- BigQuery RLS-masked tables report 0 bytes *by design* — we flag it instead of calling it free.
- Remote-function / `ML.GENERATE_TEXT` billing is excluded and flagged.
- Capacity-billed projects get bytes only, no fake dollars.

## What makes it different

- **A ledger with a memory.** Every estimate is stored; actuals are reconciled post-execution (`INFORMATION_SCHEMA.JOBS`, Snowflake query history, `system.billing.usage`). The per-engine calibration factor (EWMA, α=0.3) makes heuristic estimates converge on *your* reality.
- **Budgets with teeth.** Daily/session caps, anomaly detection (flags queries >40× your rolling median), and a human-confirm flow: over-threshold queries return a single-use 5-minute token the agent must hand back.
- **It fixes, not just refuses.** Over-budget queries get concrete rewrites, not error messages.
- **No gateway, no SaaS, no new infrastructure.** One stdio process, SQLite ledger at `~/.spendguard/`. It runs wherever your agent runs.

## GitHub Action: cost-delta on every dbt PR

`action/` is a composite action for dbt/SQL repos: it dry-runs every changed `*.sql` file at head and base SHAs and posts a sticky PR comment with per-file bytes, estimated USD, and the total delta — optionally failing the check over a budget. v1 is BigQuery-only, and the comment says so.

```yaml
- uses: tanveer-arch/spendguard/action@v1
  with:
    gcp_project: my-project
    gcp_credentials: ${{ secrets.GCP_SA_KEY }}
    fail_on_over_cap: true
    max_delta_usd: 10
```

## Estimate from the terminal

Run `spendguard estimate bigquery "SELECT ..."` to get the same pre-flight estimate as the `estimate_query_cost` tool without an MCP client. It prints the accuracy tier, bytes, USD (`n/a` under capacity billing), caveats, calibration status and the ledger `estimate_id`. The query is never executed. Pass `--warehouse` to override the warehouse or billing model, or `--json` to print the tool's exact JSON payload. Missing credentials or an unknown engine exit with status 2 and a one-line error.

## Export the local ledger

Run `spendguard export --csv spend.csv` for the columns `estimate_id`, `engine`, `estimated_usd`, `actual_usd` and `timestamp`. Pending estimates have an empty actual amount; unknown amounts stay empty, while zero remains zero. Multiple actuals for an estimate produce separate rows with their reconciliation timestamps, so consumers should not sum repeated estimate amounts.

The export reads SQLite in read-only mode, writes the CSV atomically, and refuses to overwrite the ledger. An absent ledger produces a header-only CSV without creating state. It never queries a warehouse or exports SQL or query identifiers. Strings that spreadsheet software could interpret as formulas are prefixed with an apostrophe. Running `spendguard` without arguments still starts the stdio MCP server.

## Roadmap

- [ ] Databricks `fetch_actual_cost` wiring against a live workspace (`system.billing.usage` join)
- [ ] Snowflake reconciliation via `ACCOUNT_USAGE.QUERY_HISTORY`
- [ ] Snowflake key-pair auth path (JWT)
- [ ] PR-comment action for Snowflake/Databricks (query-plan based)
- [ ] Per-developer attribution for team spend reports

## Contributing

PRs welcome — see [CONTRIBUTING.md](CONTRIBUTING.md). We keep a standing queue of `good first issue` / `hacktoberfest` tasks and aim to respond within 24 hours.

## License

MIT — see [LICENSE](LICENSE).
