# Databricks cost reconciliation

How `DatabricksEngine.fetch_actual_cost` should turn a statement ID into a
cost figure, and what that figure does and does not mean.

## The key constraint: there is no statement-level billing

`system.billing.usage` has no statement or query ID. A SQL warehouse is billed
for the time it is running, idle periods included, not per query. The only
link between a billing record and a warehouse is
`usage_metadata.warehouse_id`.

So "billed DBUs for a statement" can only be an **allocation** of the
warehouse's cost, never an exact reconciliation. The number must not be
presented as an invoice line.

References:

- [Billable usage system table](https://docs.databricks.com/aws/en/admin/system-tables/billing)
- [Query history system table](https://docs.databricks.com/aws/en/admin/system-tables/query-history)
- [Pricing system table](https://docs.databricks.com/aws/en/admin/system-tables/pricing)

## Approach

1. From `system.billing.usage`, compute the cost of each warehouse per hour.
2. From `system.query.history`, take the statements that ran on that warehouse
   in that hour.
3. Split the hour's cost between those statements, weighted by
   `total_task_duration_ms`.

## Query

Allocated list-price cost of each statement on a SQL warehouse, last 7 days:

```sql
WITH wh_hour_cost AS (
  SELECT u.workspace_id,
         u.usage_metadata.warehouse_id               AS warehouse_id,
         date_trunc('HOUR', u.usage_start_time)      AS hour,
         sum(u.usage_quantity)                       AS dbus,
         sum(u.usage_quantity * p.pricing.default)   AS cost_list_usd
  FROM system.billing.usage u
  JOIN system.billing.list_prices p
    ON  u.sku_name = p.sku_name AND u.cloud = p.cloud AND u.usage_unit = p.usage_unit
    AND u.usage_end_time >= p.price_start_time
    AND (p.price_end_time IS NULL OR u.usage_end_time < p.price_end_time)
  WHERE u.usage_metadata.warehouse_id IS NOT NULL
    AND u.usage_unit = 'DBU'
    AND u.usage_date >= current_date() - INTERVAL 7 DAYS
  GROUP BY ALL
),
q AS (
  SELECT workspace_id, statement_id, executed_by,
         compute.warehouse_id                        AS warehouse_id,
         date_trunc('HOUR', start_time)              AS hour,
         coalesce(total_task_duration_ms, 0)         AS task_ms
  FROM system.query.history
  WHERE compute.type = 'WAREHOUSE'
    AND start_time >= current_date() - INTERVAL 7 DAYS
)
SELECT q.statement_id, q.executed_by, q.warehouse_id, q.hour,
       c.dbus          * q.task_ms / nullif(sum(q.task_ms) OVER (PARTITION BY q.workspace_id, q.warehouse_id, q.hour), 0) AS allocated_dbus,
       c.cost_list_usd * q.task_ms / nullif(sum(q.task_ms) OVER (PARTITION BY q.workspace_id, q.warehouse_id, q.hour), 0) AS allocated_cost_list_usd
FROM q
JOIN wh_hour_cost c
  ON c.workspace_id = q.workspace_id AND c.warehouse_id = q.warehouse_id AND c.hour = q.hour;
```

For a single statement, filter the final result on `q.statement_id = :statement_id`
(keep the window function over the whole hour, otherwise the statement gets
the full hour's cost).

## Column mapping

| spendguard field | Source |
|---|---|
| statement id | `system.query.history.statement_id` |
| warehouse | `query.history.compute.warehouse_id` = `billing.usage.usage_metadata.warehouse_id` |
| time bucket | `date_trunc('HOUR', start_time)` vs `date_trunc('HOUR', usage_start_time)` |
| weight | `query.history.total_task_duration_ms` |
| DBUs | `billing.usage.usage_quantity` where `usage_unit = 'DBU'` |
| list price | `billing.list_prices.pricing.default` (USD, before any discount) |

## Limits

- **Idle time.** Idle time between queries is spread over the queries of that
  hour. An hour with billing but no query gets no statement at all. If the
  ledger must add up to the bill, keep that remainder as an explicit "idle"
  line per warehouse.
- **Hour boundaries.** A statement that crosses an hour boundary is counted
  entirely in its start hour. Good enough for a spend governor, not for exact
  accounting.
- **Weight.** `total_task_duration_ms` is summed over tasks, so it can be
  longer or shorter than wall-clock time. It is a better weight than
  `total_duration_ms` on a shared warehouse. Statements served from the result
  cache (`from_result_cache = true`) get close to zero, which is correct.
- **Latency.** Query history is typically available within about an hour,
  billing records within about 12 hours. Reconciliation should run on data
  older than a day.
- **Serverless notebooks and jobs.** Billing carries
  `usage_metadata.job_run_id` / `notebook_id`, not a warehouse, so allocate per
  run instead. If you control the statements, `query_tags` in query history is
  the documented hook to tag them with your own budget ID.
- **Price.** `pricing.default` is the list price in USD. Accounts with a
  negotiated discount or a pre-purchase pay less. If the account has the cost
  system table enabled (Beta), that is a better source for the actual rate.

## Validation status

Column names and join keys follow the Databricks system table documentation
linked above. The query has not yet been validated against a live workspace
by this project; treat it as the reference shape for the live implementation.
