"""Offline unit tests for engine estimate parsing with mocked cloud SDKs."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

from spendguard.engines.base import MissingCredentialsError
from spendguard.engines.bigquery import BigQueryEngine
from spendguard.engines.databricks import DatabricksEngine, complexity_seconds
from spendguard.engines.snowflake import SnowflakeEngine, _max_bytes_in_plan
from spendguard.models import AccuracyTier
from spendguard.pricing import bigquery as bq_pricing
from spendguard.pricing import databricks as dbx_pricing
from spendguard.pricing import snowflake as sf_pricing

FIXTURES = Path(__file__).parent / "fixtures"


def _install_fake_bigquery(monkeypatch, *, total_bytes_processed=0, total_bytes_billed=None):
    captured: dict = {}

    class FakeQueryJobConfig:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

    class FakeJob:
        def __init__(self):
            self.total_bytes_processed = total_bytes_processed
            self.total_bytes_billed = total_bytes_billed
            self.job_id = "bq-job-123"

        def result(self, max_results=None):
            return [{"n": 1}]

    class FakeClient:
        def __init__(self, project=None):
            captured["project"] = project

        def query(self, sql, job_config=None):
            captured["sql"] = sql
            captured["job_config"] = job_config
            return FakeJob()

        def get_job(self, query_id):
            captured["get_job_id"] = query_id
            return FakeJob()

    google_mod = ModuleType("google")
    cloud_mod = ModuleType("google.cloud")
    bq_mod = ModuleType("google.cloud.bigquery")
    bq_mod.Client = FakeClient
    bq_mod.QueryJobConfig = FakeQueryJobConfig
    cloud_mod.bigquery = bq_mod
    google_mod.cloud = cloud_mod

    monkeypatch.setitem(sys.modules, "google", google_mod)
    monkeypatch.setitem(sys.modules, "google.cloud", cloud_mod)
    monkeypatch.setitem(sys.modules, "google.cloud.bigquery", bq_mod)
    return captured


def _install_fake_snowflake(monkeypatch, *, explain_payload, warehouses=None):
    captured: dict = {"queries": [], "closed": False}

    class FakeCursor:
        def __init__(self):
            self._last_sql = ""
            self.description = [("COL",)]
            self.sfqid = "sf-qid-456"

        def execute(self, sql):
            self._last_sql = sql
            captured["queries"].append(sql)

        def fetchone(self):
            if self._last_sql.startswith("EXPLAIN USING JSON "):
                return (explain_payload,)
            return None

        def fetchall(self):
            if self._last_sql == "SHOW WAREHOUSES":
                return warehouses if warehouses is not None else []
            return []

        def fetchmany(self, n):
            return [(1,)]

        def close(self):
            pass

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            captured["closed"] = True

    def fake_connect(**kwargs):
        captured["connect_kwargs"] = kwargs
        return FakeConn()

    sf_mod = ModuleType("snowflake")
    conn_mod = ModuleType("snowflake.connector")
    conn_mod.connect = fake_connect
    sf_mod.connector = conn_mod

    monkeypatch.setitem(sys.modules, "snowflake", sf_mod)
    monkeypatch.setitem(sys.modules, "snowflake.connector", conn_mod)
    return captured


def _install_fake_databricks(monkeypatch, *, explain_lines):
    captured: dict = {"queries": [], "closed": False}

    class FakeCursor:
        def __init__(self):
            self.description = [("COL",)]
            self.statement_id = "dbx-stmt-789"

        def execute(self, sql):
            captured["queries"].append(sql)

        def fetchall(self):
            return [(line,) for line in explain_lines]

        def fetchmany(self, n):
            return [(1,)]

        def close(self):
            pass

    class FakeConn:
        def cursor(self):
            return FakeCursor()

        def close(self):
            captured["closed"] = True

    dbx_mod = ModuleType("databricks")
    sql_mod = ModuleType("databricks.sql")
    sql_mod.connect = lambda **kwargs: (
        captured.setdefault("connect_kwargs", kwargs),
        FakeConn(),
    )[1]
    dbx_mod.sql = sql_mod

    monkeypatch.setitem(sys.modules, "databricks", dbx_mod)
    monkeypatch.setitem(sys.modules, "databricks.sql", sql_mod)
    return captured


# ---------------------------------------------------------------------------
# BigQuery dry-run parsing
# ---------------------------------------------------------------------------


def test_bigquery_dry_run_on_demand_precise(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-proj")
    monkeypatch.delenv("BIGQUERY_BILLING_MODEL", raising=False)
    one_tib = 1024**4
    captured = _install_fake_bigquery(monkeypatch, total_bytes_processed=one_tib)

    est = BigQueryEngine().estimate("SELECT * FROM dataset.events")

    assert est.engine == "bigquery"
    assert est.accuracy_tier is AccuracyTier.PRECISE
    assert est.estimated_bytes == one_tib
    assert est.estimated_cost_usd == pytest.approx(bq_pricing.bytes_to_usd(one_tib))
    assert captured["project"] == "test-proj"
    assert captured["job_config"].kwargs == {"dry_run": True, "use_query_cache": False}


def test_bigquery_dry_run_zero_bytes_rls_and_remote_fn_caveats(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-proj")
    _install_fake_bigquery(monkeypatch, total_bytes_processed=None)

    est = BigQueryEngine().estimate(
        "SELECT ML.GENERATE_TEXT(MODEL `p.m`, TABLE `p.t`) FROM t"
    )

    assert est.accuracy_tier is AccuracyTier.PRECISE
    assert est.estimated_bytes == 0
    assert est.estimated_cost_usd == 0.0
    joined = " ".join(est.caveats).lower()
    assert "row-level-security" in joined
    assert "remote functions" in joined or "vertex ai" in joined
    assert "10 mb minimum" in joined


def test_bigquery_capacity_billing_returns_none_cost(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-proj")
    _install_fake_bigquery(monkeypatch, total_bytes_processed=50 * 1024**3)

    est = BigQueryEngine().estimate("SELECT 1", warehouse="capacity")

    assert est.accuracy_tier is AccuracyTier.PRECISE
    assert est.estimated_bytes == 50 * 1024**3
    assert est.estimated_cost_usd is None
    assert any("capacity" in c.lower() for c in est.caveats)


def test_bigquery_fetch_actual_cost_handles_billed_and_none(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "test-proj")
    _install_fake_bigquery(monkeypatch, total_bytes_billed=1024**4)
    actual = BigQueryEngine().fetch_actual_cost("bq-job-123")
    assert actual.billed_bytes == 1024**4
    assert actual.billed_cost_usd == pytest.approx(bq_pricing.bytes_to_usd(1024**4))

    _install_fake_bigquery(monkeypatch, total_bytes_billed=None)
    actual_none = BigQueryEngine().fetch_actual_cost("bq-job-123")
    assert actual_none.billed_bytes is None
    assert actual_none.billed_cost_usd is None


def test_bigquery_missing_credentials_raises(monkeypatch):
    monkeypatch.delenv("GOOGLE_APPLICATION_CREDENTIALS", raising=False)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT", raising=False)
    _install_fake_bigquery(monkeypatch)

    with pytest.raises(MissingCredentialsError):
        BigQueryEngine().estimate("SELECT 1")


# ---------------------------------------------------------------------------
# Snowflake EXPLAIN JSON parsing
# ---------------------------------------------------------------------------


def test_snowflake_explain_json_upper_bound(monkeypatch):
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "acct")
    monkeypatch.setenv("SNOWFLAKE_USER", "user")
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "pw")
    monkeypatch.setenv("SNOWFLAKE_WAREHOUSE", "ANALYTICS_WH")
    plan_text = (FIXTURES / "snowflake_explain.json").read_text()
    captured = _install_fake_snowflake(
        monkeypatch,
        explain_payload=plan_text,
        warehouses=[("ANALYTICS_WH", "STARTED", "STANDARD", "LARGE")],
    )

    est = SnowflakeEngine().estimate("SELECT COUNT(*) FROM events")

    assert est.engine == "snowflake"
    assert est.accuracy_tier is AccuracyTier.UPPER_BOUND
    assert est.estimated_bytes == 5368709120
    assert est.estimated_cost_usd == pytest.approx(
        sf_pricing.runtime_cost_usd("LARGE", 60.0)
    )
    assert captured["queries"][0] == "EXPLAIN USING JSON SELECT COUNT(*) FROM events"
    assert "SHOW WAREHOUSES" in captured["queries"]
    assert captured["closed"] is True


def test_snowflake_explain_json_without_bytes_preserves_none(monkeypatch):
    monkeypatch.setenv("SNOWFLAKE_ACCOUNT", "acct")
    monkeypatch.setenv("SNOWFLAKE_USER", "user")
    monkeypatch.setenv("SNOWFLAKE_PASSWORD", "pw")
    monkeypatch.delenv("SNOWFLAKE_WAREHOUSE", raising=False)
    monkeypatch.delenv("SNOWFLAKE_WAREHOUSE_SIZE", raising=False)
    plan_text = (FIXTURES / "snowflake_explain_no_bytes.json").read_text()
    _install_fake_snowflake(monkeypatch, explain_payload=plan_text)

    est = SnowflakeEngine().estimate("SELECT 1")

    assert est.accuracy_tier is AccuracyTier.UPPER_BOUND
    assert est.estimated_bytes is None
    assert est.estimated_cost_usd == pytest.approx(
        sf_pricing.runtime_cost_usd("XSMALL", 60.0)
    )
    assert any("no byte figures" in c.lower() for c in est.caveats)


def test_snowflake_max_bytes_in_plan_nested():
    assert _max_bytes_in_plan(json.loads((FIXTURES / "snowflake_explain.json").read_text())) == 5368709120
    assert _max_bytes_in_plan({"Operations": []}) is None


def test_snowflake_missing_credentials_and_actuals(monkeypatch):
    monkeypatch.delenv("SNOWFLAKE_ACCOUNT", raising=False)
    monkeypatch.delenv("SNOWFLAKE_USER", raising=False)
    _install_fake_snowflake(monkeypatch, explain_payload="{}")

    with pytest.raises(MissingCredentialsError):
        SnowflakeEngine().estimate("SELECT 1")
    with pytest.raises(NotImplementedError):
        SnowflakeEngine().fetch_actual_cost("sf-qid-456")


# ---------------------------------------------------------------------------
# Databricks plan-shape heuristic parsing
# ---------------------------------------------------------------------------


def test_databricks_explain_plan_shape_heuristic(monkeypatch):
    monkeypatch.setenv("DATABRICKS_SERVER_HOSTNAME", "ws.cloud.databricks.com")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setenv("DATABRICKS_TOKEN", "dapi-test")
    monkeypatch.setenv("DATABRICKS_TIER", "standard")
    plan_lines = (FIXTURES / "databricks_explain.txt").read_text().splitlines()
    captured = _install_fake_databricks(monkeypatch, explain_lines=plan_lines)

    est = DatabricksEngine().estimate("SELECT COUNT(*) FROM events", warehouse="MEDIUM")

    expected_seconds = complexity_seconds("\n".join(plan_lines))
    assert expected_seconds > 5.0
    assert est.engine == "databricks"
    assert est.accuracy_tier is AccuracyTier.HEURISTIC
    assert est.estimated_bytes is None
    assert est.estimated_cost_usd == pytest.approx(
        dbx_pricing.runtime_cost_usd("MEDIUM", expected_seconds / 60.0, tier="standard")
    )
    assert captured["queries"] == ["EXPLAIN SELECT COUNT(*) FROM events"]
    assert captured["closed"] is True


def test_databricks_minimal_plan_floors_complexity_and_preserves_none_bytes(monkeypatch):
    monkeypatch.setenv("DATABRICKS_SERVER_HOSTNAME", "ws.cloud.databricks.com")
    monkeypatch.setenv("DATABRICKS_HTTP_PATH", "/sql/1.0/warehouses/abc")
    monkeypatch.setenv("DATABRICKS_TOKEN", "dapi-test")
    _install_fake_databricks(monkeypatch, explain_lines=["LocalRelation [1]"])

    est = DatabricksEngine().estimate("SELECT 1")

    assert complexity_seconds("LocalRelation [1]") == 5.0
    assert est.accuracy_tier is AccuracyTier.HEURISTIC
    assert est.estimated_bytes is None
    assert est.estimated_cost_usd == pytest.approx(
        dbx_pricing.runtime_cost_usd("X-SMALL", 5.0 / 60.0, tier="standard")
    )


def test_databricks_missing_credentials_and_actuals(monkeypatch):
    monkeypatch.delenv("DATABRICKS_TOKEN", raising=False)
    _install_fake_databricks(monkeypatch, explain_lines=[])

    with pytest.raises(MissingCredentialsError):
        DatabricksEngine().estimate("SELECT 1")
    with pytest.raises(NotImplementedError):
        DatabricksEngine().fetch_actual_cost("dbx-stmt-789")
