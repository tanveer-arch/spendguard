# Pricing Table Verification Process

`spendguard` ships conservative default rates so offline cost estimates work out
of the box, while allowing users to override contract rates where applicable.
All default pricing constants must cite an official vendor source URL and
verification date in code.

## Verified Defaults (Last Verified: 2027-01-02)

| Engine | Constant(s) | Default | Official Vendor Source | Notes |
| --- | --- | --- | --- | --- |
| BigQuery | `USD_PER_TIB` | `$6.25 / TiB` | https://cloud.google.com/bigquery/pricing | US multi-region on-demand rate; free 1 TiB/month is not subtracted, and 10 MB minimum is surfaced as a caveat. |
| Snowflake | `CREDITS_PER_HOUR`, `USD_PER_CREDIT` | `1..512 credits/hr`, `$2.00 / credit` | https://docs.snowflake.com/en/user-guide/cost-understanding-compute | Standard / Gen1 warehouse credit burn rates; `USD_PER_CREDIT` is a configurable Standard-edition baseline. |
| Databricks | `DBU_PER_HOUR`, `USD_PER_DBU` | `0.25..64.0 DBU/hr`, `$0.40 / DBU` | https://www.databricks.com/product/pricing | SQL warehouse DBU burn rates; `USD_PER_DBU` is a configurable mid-range default across Classic (`~$0.22`), Pro (`~$0.55`), and Serverless (`~$0.70`) in AWS US East. |

## How to Verify and Update Defaults

1. Check the official vendor pricing page (not third-party blogs or aggregators).
2. Update the constant only when the published list rate or tier schedule changed.
3. Record the official URL and `Verified on: YYYY-MM-DD` comment directly above the constant in `src/spendguard/pricing/{bigquery,snowflake,databricks}.py` and update the table above.
4. Update or add unit tests in `tests/test_pricing.py` and run `pytest tests/test_pricing.py` and `ruff check .`.
