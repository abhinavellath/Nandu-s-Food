"""Agent tools — DynamoDB, S3 budgets, Text-to-SQL, memory, SES."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import duckdb
from langchain_core.tools import tool

from src.aws.session import get_boto_session
from src.config.settings import get_settings
from src.memory.store import InsightMemoryStore
from src.schema.registry import SchemaRegistry

_registry = SchemaRegistry()
_memory = InsightMemoryStore()

# In-process DuckDB used as a schema-agnostic SQL execution layer.
# Tables are hydrated on demand from DynamoDB / S3.
_duck: duckdb.DuckDBPyConnection | None = None
_hydrated_for: str | None = None


def _get_duck() -> duckdb.DuckDBPyConnection:
  global _duck
  if _duck is None:
    _duck = duckdb.connect(":memory:")
  return _duck


def _decimal_default(obj: Any) -> Any:
  if isinstance(obj, Decimal):
    return float(obj)
  raise TypeError(f"Object of type {type(obj)} is not JSON serializable")


def _comparison_dates(anchor: str) -> list[str]:
  d = datetime.fromisoformat(anchor).date()
  return [
    anchor,
    (d - timedelta(days=7)).isoformat(),
    (d - timedelta(days=14)).isoformat(),
    (d - timedelta(days=28)).isoformat(),
  ]


def _to_float(value: Any) -> float | None:
  if value is None:
    return None
  if isinstance(value, Decimal):
    return float(value)
  return float(value)


def _scan_all_items(
  table,
  filter_expression: str | None = None,
  expression_values: dict | None = None,
) -> list[dict]:
  items: list[dict] = []
  kwargs: dict[str, Any] = {}
  if filter_expression:
    kwargs["FilterExpression"] = filter_expression
    kwargs["ExpressionAttributeValues"] = expression_values or {}
  response = table.scan(**kwargs)
  items.extend(response.get("Items", []))
  while "LastEvaluatedKey" in response:
    response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"], **kwargs)
    items.extend(response.get("Items", []))
  return items


def _create_table_from_rows(
  conn: duckdb.DuckDBPyConnection,
  table: str,
  rows: list[dict[str, Any]],
  columns: list[tuple[str, str]],
) -> None:
  ddl = ", ".join(f"{name} {dtype}" for name, dtype in columns)
  conn.execute(f"CREATE OR REPLACE TABLE {table} ({ddl})")
  if not rows:
    return
  col_names = [name for name, _ in columns]
  placeholders = ", ".join("?" for _ in columns)
  insert_sql = f"INSERT INTO {table} ({', '.join(col_names)}) VALUES ({placeholders})"
  for row in rows:
    values: list[Any] = []
    for name, dtype in columns:
      val = row.get(name)
      if dtype == "DOUBLE":
        val = _to_float(val)
      values.append(val)
    conn.execute(insert_sql, values)


def _hydrate_analytics_tables(run_date: str) -> None:
  """Load all seeded sales + budgets into DuckDB (full history for SQL queries)."""
  global _hydrated_for
  if _hydrated_for == run_date:
    return

  settings = get_settings()
  session = get_boto_session()
  conn = _get_duck()

  sales_rows: list[dict[str, Any]] = []
  if settings.dynamodb_sales_table:
    table = session.resource("dynamodb").Table(settings.dynamodb_sales_table)
    sales_rows = _scan_all_items(table)

  budget_rows: list[dict[str, Any]] = []
  if settings.s3_budget_bucket:
    s3 = session.client("s3")
    listed = s3.list_objects_v2(Bucket=settings.s3_budget_bucket, Prefix=settings.s3_budget_prefix)
    for obj in listed.get("Contents", []):
      if not obj["Key"].endswith(".csv"):
        continue
      body = s3.get_object(Bucket=settings.s3_budget_bucket, Key=obj["Key"])["Body"].read()
      reader = csv.DictReader(io.StringIO(body.decode("utf-8")))
      budget_rows.extend(list(reader))

  _create_table_from_rows(
    conn,
    "sales",
    sales_rows,
    [
      ("store_id", "VARCHAR"),
      ("transaction_date", "VARCHAR"),
      ("category", "VARCHAR"),
      ("amount_inr", "DOUBLE"),
      ("quantity_kg", "DOUBLE"),
    ],
  )
  _create_table_from_rows(
    conn,
    "budgets",
    budget_rows,
    [
      ("store_id", "VARCHAR"),
      ("budget_date", "VARCHAR"),
      ("target_amount_inr", "DOUBLE"),
      ("category", "VARCHAR"),
    ],
  )

  _hydrated_for = run_date


@tool
def get_schema_context() -> str:
  """Return the current database schema, relationships, and analytics rules."""
  return _registry.format_for_prompt()


@tool
def query_dynamodb_sales(
  run_date: str,
  store_id: str | None = None,
  category: str | None = None,
  limit: int = 100,
) -> str:
  """
  Fetch raw sales transactions from DynamoDB for a given date.
  Optional filters: store_id, category.
  Returns summary + sample; use execute_sql for full cross-store analysis.
  """
  settings = get_settings()
  if not settings.dynamodb_sales_table:
    return json.dumps(
      {
        "status": "not_configured",
        "message": "DYNAMODB_SALES_TABLE is not set. Update .env when schema is available.",
        "run_date": run_date,
      }
    )

  table = get_boto_session().resource("dynamodb").Table(settings.dynamodb_sales_table)
  filter_expr = "transaction_date = :d"
  expr_values: dict[str, Any] = {":d": run_date}
  if store_id:
    filter_expr += " AND store_id = :s"
    expr_values[":s"] = store_id
  if category:
    filter_expr += " AND category = :c"
    expr_values[":c"] = category

  items = _scan_all_items(table, filter_expr, expr_values)
  sample = items[: min(5, limit)]
  return json.dumps(
    {
      "run_date": run_date,
      "total_records": len(items),
      "unique_stores": len({i["store_id"] for i in items}),
      "categories": sorted({i["category"] for i in items}),
      "sample_records": sample,
      "hint": "Use execute_sql for budget vs actual across all stores and week-on-week trends.",
    },
    default=_decimal_default,
  )


@tool
def query_s3_budgets(run_date: str, store_id: str | None = None) -> str:
  """
  Load budget/target records from S3 CSV files for a given date.
  Optional filter: store_id.
  """
  settings = get_settings()
  if not settings.s3_budget_bucket:
    return json.dumps(
      {
        "status": "not_configured",
        "message": "S3_BUDGET_BUCKET is not set. Update .env when budget files are available.",
        "run_date": run_date,
      }
    )

  s3 = get_boto_session().client("s3")
  rows: list[dict[str, str]] = []
  listed = s3.list_objects_v2(Bucket=settings.s3_budget_bucket, Prefix=settings.s3_budget_prefix)
  for obj in listed.get("Contents", []):
    if not obj["Key"].endswith(".csv"):
      continue
    body = s3.get_object(Bucket=settings.s3_budget_bucket, Key=obj["Key"])["Body"].read()
    reader = csv.DictReader(io.StringIO(body.decode("utf-8")))
    for row in reader:
      if row.get("budget_date") != run_date:
        continue
      if store_id and row.get("store_id") != store_id:
        continue
      rows.append(row)

  return json.dumps(
    {
      "run_date": run_date,
      "count": len(rows),
      "unique_stores": len({r["store_id"] for r in rows}),
      "sample_budgets": rows[:5],
      "hint": "Use execute_sql for full budget vs actual analysis.",
    }
  )


@tool
def get_performance_summary(run_date: str) -> str:
  """
  Store-level performance summary for a date: total stores, underperformer count,
  on-target count, outperformers, and top 10 worst stores. Use before writing the email.
  """
  _hydrate_analytics_tables(run_date)
  conn = _get_duck()
  query = f"""
    WITH store_totals AS (
      SELECT
        s.store_id,
        SUM(s.amount_inr) AS actual_sales,
        SUM(b.target_amount_inr) AS target_sales,
        (SUM(s.amount_inr) / SUM(b.target_amount_inr) - 1) * 100 AS performance_pct
      FROM sales s
      JOIN budgets b
        ON s.store_id = b.store_id
       AND s.transaction_date = b.budget_date
       AND s.category = b.category
      WHERE s.transaction_date = '{run_date}'
      GROUP BY s.store_id
    )
    SELECT * FROM store_totals ORDER BY performance_pct ASC
  """
  rel = conn.execute(query)
  columns = [col[0] for col in rel.description]
  rows = [dict(zip(columns, row)) for row in rel.fetchall()]

  under = [r for r in rows if r["performance_pct"] < -1]
  on_target = [r for r in rows if -1 <= r["performance_pct"] <= 1]
  over = [r for r in rows if r["performance_pct"] > 1]

  return json.dumps(
    {
      "run_date": run_date,
      "total_stores": len(rows),
      "underperforming_stores": len(under),
      "on_target_stores": len(on_target),
      "outperforming_stores": len(over),
      "top_10_underperformers": under[:10],
      "top_5_outperformers": sorted(over, key=lambda r: r["performance_pct"], reverse=True)[:5],
    },
    default=str,
  )


@tool
def execute_sql(query: str, run_date: str) -> str:
  """
  Execute a read-only SQL query against hydrated sales and budgets tables.
  Tables: sales (store_id, transaction_date, category, amount_inr, quantity_kg),
  budgets (store_id, budget_date, target_amount_inr, category).
  Data includes full daily history loaded from DynamoDB/S3 (typically last 30 days).
  Only SELECT statements allowed.
  """
  normalized = query.strip().lower()
  if not (normalized.startswith("select") or normalized.startswith("with")):
    return json.dumps({"error": "Only SELECT queries (optionally WITH ... SELECT) are permitted."})
  if any(kw in normalized for kw in ("insert ", "update ", "delete ", "drop ", "alter ", "create ", "truncate ")):
    return json.dumps({"error": "Mutating DDL/DML statements are not permitted."})

  try:
    _hydrate_analytics_tables(run_date)
    conn = _get_duck()
    rel = conn.execute(query)
    columns = [col[0] for col in rel.description]
    rows = [dict(zip(columns, row)) for row in rel.fetchall()]
    return json.dumps(rows, default=str)
  except Exception as exc:
    return json.dumps({"error": str(exc), "query": query})


@tool
def save_insight(
  run_date: str,
  insight_type: str,
  summary: str,
  evidence: str,
  store_id: str | None = None,
  recommendation: str | None = None,
) -> str:
  """
  Persist a structured business insight to long-term memory (DynamoDB).
  insight_type examples: underperformance, stock_out, upward_trend, investigation_needed.
  """
  payload = {
    "summary": summary,
    "evidence": evidence,
    "recommendation": recommendation,
  }
  try:
    insight_id = _memory.save_insight(run_date, insight_type, payload, store_id)
    return json.dumps({"status": "saved", "insight_id": insight_id})
  except Exception as exc:
    return json.dumps({"status": "error", "message": str(exc)})


@tool
def recall_insights(run_date: str, limit: int = 10) -> str:
  """Recall insights previously saved for a given run date."""
  try:
    items = _memory.query_recent(run_date, limit=limit)
    return json.dumps(items, default=str)
  except Exception as exc:
    return json.dumps({"status": "error", "message": str(exc)})


@tool
def send_executive_email(subject: str, body_html: str, body_text: str | None = None) -> str:
  """
  Send the daily executive summary via Amazon SES.
  body_html should be formatted HTML; body_text is optional plain-text fallback.
  If SES is unavailable or addresses are unverified, saves the email locally instead.
  """
  from datetime import date as date_cls

  from src.pipeline.output_writer import get_output_dir

  settings = get_settings()
  output_dir = get_output_dir()
  output_dir.mkdir(parents=True, exist_ok=True)
  safe_subject = "".join(c if c.isalnum() or c in "-_" else "_" for c in subject[:60])
  preview_path = output_dir / f"executive_summary_{date_cls.today().isoformat()}_{safe_subject}.html"
  preview_path.write_text(body_html, encoding="utf-8")

  if not settings.ses_sender_email:
    return json.dumps(
      {
        "status": "not_configured",
        "message": "SES_SENDER_EMAIL not set. Email saved locally only.",
        "subject": subject,
        "saved_to": str(preview_path),
        "preview": (body_text or body_html)[:500],
      }
    )

  try:
    ses = get_boto_session().client("ses", region_name=settings.aws_region)
    response = ses.send_email(
      Source=settings.ses_sender_email,
      Destination={"ToAddresses": settings.recipient_list},
      Message={
        "Subject": {"Data": subject, "Charset": "UTF-8"},
        "Body": {
          "Html": {"Data": body_html, "Charset": "UTF-8"},
          "Text": {"Data": body_text or body_html, "Charset": "UTF-8"},
        },
      },
    )
    return json.dumps(
      {
        "status": "sent",
        "message_id": response["MessageId"],
        "saved_to": str(preview_path),
      }
    )
  except Exception as exc:
    return json.dumps(
      {
        "status": "skipped",
        "message": (
          f"SES send failed ({exc}). Verify sender/recipient in SES console (ap-south-1). "
          "Email saved locally."
        ),
        "subject": subject,
        "saved_to": str(preview_path),
      }
    )


def get_all_tools() -> list:
  return [
    get_schema_context,
    get_performance_summary,
    query_dynamodb_sales,
    query_s3_budgets,
    execute_sql,
    save_insight,
    recall_insights,
    send_executive_email,
  ]
