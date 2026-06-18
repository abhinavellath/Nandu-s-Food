#!/usr/bin/env python3
"""
Create demo DynamoDB sales table + S3 budget bucket and load sample data.

After running, updates DYNAMODB_SALES_TABLE and S3_BUDGET_BUCKET in .env.

Usage:
  python scripts/seed_sample_data.py
  python scripts/seed_sample_data.py 2026-06-18
  python scripts/seed_sample_data.py 2026-06-18 30   # anchor + 30 days of daily data
"""

from __future__ import annotations

import csv
import io
import json
import random
import re
import sys
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.aws.session import get_boto_session
from src.config.settings import PROJECT_ROOT, get_settings

SALES_TABLE = "nandus-food-sales"
CATEGORIES = ["chicken", "fish", "mutton", "rtc", "eggs"]
STORE_COUNT = 50
HISTORY_DAYS = 30  # daily data: anchor day + previous 29 days
UNDERPERFORMER_COUNT = 20
OUTPERFORMER_COUNT = 5
NORMAL_COUNT = STORE_COUNT - UNDERPERFORMER_COUNT - OUTPERFORMER_COUNT  # 25 on-target
RANDOM_SEED = 42  # fixed so re-seeds are reproducible; tiers are not sequential by store ID
STORES = [f"STORE_{i:02d}" for i in range(1, STORE_COUNT + 1)]


def _assign_store_tiers() -> dict[str, str]:
    """Randomly assign stores to under / normal / over tiers (not by store number)."""
    rng = random.Random(RANDOM_SEED)
    shuffled = STORES.copy()
    rng.shuffle(shuffled)
    tiers: dict[str, str] = {}
    for store in shuffled[:UNDERPERFORMER_COUNT]:
        tiers[store] = "under"
    for store in shuffled[UNDERPERFORMER_COUNT : UNDERPERFORMER_COUNT + OUTPERFORMER_COUNT]:
        tiers[store] = "over"
    for store in shuffled[UNDERPERFORMER_COUNT + OUTPERFORMER_COUNT :]:
        tiers[store] = "normal"
    return tiers


def _daily_dates(anchor: str, days: int = HISTORY_DAYS) -> list[str]:
    """Every calendar day for the past `days` ending on anchor (inclusive)."""
    end = date.fromisoformat(anchor)
    start = end - timedelta(days=days - 1)
    dates: list[str] = []
    current = start
    while current <= end:
        dates.append(current.isoformat())
        current += timedelta(days=1)
    return dates


def _comparison_dates(anchor: str) -> list[str]:
    """Same-weekday dates used by the agent for trend analysis."""
    d = date.fromisoformat(anchor)
    return [
        anchor,
        (d - timedelta(days=7)).isoformat(),
        (d - timedelta(days=14)).isoformat(),
        (d - timedelta(days=28)).isoformat(),
    ]


def _target(store_idx: int, category: str) -> float:
    base = {"chicken": 1200, "fish": 900, "mutton": 1500, "rtc": 600, "eggs": 400}
    return base[category] * (0.8 + store_idx * 0.04)


def _actual(store: str, store_idx: int, category: str, tiers: dict[str, str]) -> float:
    """Sales amount based on randomly assigned store tier (stable across all dates)."""
    target = _target(store_idx, category)
    tier = tiers[store]
    if tier == "under":
        return target * random.uniform(0.55, 0.82)
    if tier == "over":
        return target * random.uniform(1.05, 1.18)
    # normal — meeting target, neither under nor over
    return target * random.uniform(0.95, 1.05)


def _ensure_sales_table(client) -> None:
    try:
        client.describe_table(TableName=SALES_TABLE)
        print(f"DynamoDB table exists: {SALES_TABLE}")
    except client.exceptions.ResourceNotFoundException:
        table_def = json.loads(
            (PROJECT_ROOT / "infra" / "dynamodb-sales-table.json").read_text(encoding="utf-8")
        )
        print(f"Creating DynamoDB table {SALES_TABLE}...")
        client.create_table(**table_def)
        client.get_waiter("table_exists").wait(TableName=SALES_TABLE)
        print(f"Created: {SALES_TABLE}")


def _clear_sales_table(dynamodb) -> int:
    table = dynamodb.Table(SALES_TABLE)
    deleted = 0
    response = table.scan(ProjectionExpression="store_id, sale_key")
    items = response.get("Items", [])
    while "LastEvaluatedKey" in response:
        response = table.scan(
            ProjectionExpression="store_id, sale_key",
            ExclusiveStartKey=response["LastEvaluatedKey"],
        )
        items.extend(response.get("Items", []))
    with table.batch_writer() as batch:
        for item in items:
            batch.delete_item(Key={"store_id": item["store_id"], "sale_key": item["sale_key"]})
            deleted += 1
    return deleted


def _seed_sales(dynamodb, dates: list[str], tiers: dict[str, str]) -> int:
    table = dynamodb.Table(SALES_TABLE)
    count = 0
    with table.batch_writer() as batch:
        for day in dates:
            for s_idx, store in enumerate(STORES, start=1):
                for cat in CATEGORIES:
                    amount = _actual(store, s_idx, cat, tiers)
                    batch.put_item(
                        Item={
                            "store_id": store,
                            "sale_key": f"{day}#{cat}",
                            "transaction_date": day,
                            "category": cat,
                            "amount_inr": Decimal(str(round(amount, 2))),
                            "quantity_kg": Decimal(str(round(amount / 80, 2))),
                        }
                    )
                    count += 1
    return count


def _budget_rows(dates: list[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for day in dates:
        for s_idx, store in enumerate(STORES, start=1):
            for cat in CATEGORIES:
                rows.append(
                    {
                        "store_id": store,
                        "budget_date": day,
                        "target_amount_inr": str(round(_target(s_idx, cat), 2)),
                        "category": cat,
                    }
                )
    return rows


def _ensure_bucket(s3, bucket: str) -> None:
    try:
        s3.head_bucket(Bucket=bucket)
        print(f"S3 bucket exists: {bucket}")
    except Exception:
        print(f"Creating S3 bucket {bucket}...")
        settings = get_settings()
        if settings.aws_region == "us-east-1":
            s3.create_bucket(Bucket=bucket)
        else:
            s3.create_bucket(
                Bucket=bucket,
                CreateBucketConfiguration={"LocationConstraint": settings.aws_region},
            )
        print(f"Created: {bucket}")


def _upload_budgets(s3, bucket: str, rows: list[dict[str, str]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf, fieldnames=["store_id", "budget_date", "target_amount_inr", "category"]
    )
    writer.writeheader()
    writer.writerows(rows)
    key = "budgets/daily_targets.csv"
    s3.put_object(Bucket=bucket, Key=key, Body=buf.getvalue().encode("utf-8"))
    return key


def _update_env(table: str, bucket: str) -> None:
    env_path = PROJECT_ROOT / ".env"
    text = env_path.read_text(encoding="utf-8")
    text = re.sub(r"^DYNAMODB_SALES_TABLE=.*$", f"DYNAMODB_SALES_TABLE={table}", text, flags=re.M)
    text = re.sub(r"^S3_BUDGET_BUCKET=.*$", f"S3_BUDGET_BUCKET={bucket}", text, flags=re.M)
    env_path.write_text(text, encoding="utf-8")
    print(f"Updated .env: DYNAMODB_SALES_TABLE={table}, S3_BUDGET_BUCKET={bucket}")


def _tier_summary(tiers: dict[str, str]) -> tuple[list[str], list[str], list[str]]:
    under = sorted(s for s, t in tiers.items() if t == "under")
    normal = sorted(s for s, t in tiers.items() if t == "normal")
    over = sorted(s for s, t in tiers.items() if t == "over")
    return under, normal, over


def main() -> None:
    anchor = sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat()
    days = int(sys.argv[2]) if len(sys.argv) > 2 else HISTORY_DAYS
    dates = _daily_dates(anchor, days)
    compare = _comparison_dates(anchor)
    tiers = _assign_store_tiers()
    under, normal, over = _tier_summary(tiers)
    settings = get_settings()
    session = get_boto_session()
    sts = session.client("sts")
    account_id = sts.get_caller_identity()["Account"]
    bucket = f"nandus-food-demo-{account_id}"

    ddb = session.client("dynamodb")
    dynamodb = session.resource("dynamodb")
    s3 = session.client("s3")

    _ensure_sales_table(ddb)
    cleared = _clear_sales_table(dynamodb)
    if cleared:
        print(f"Cleared {cleared} existing sales record(s)")
    n = _seed_sales(dynamodb, dates, tiers)
    print(f"Seeded {n} sales records")
    print(f"  Date range: {dates[0]} → {dates[-1]} ({len(dates)} days)")

    _ensure_bucket(s3, bucket)
    key = _upload_budgets(s3, bucket, _budget_rows(dates))
    print(f"Uploaded s3://{bucket}/{key}")

    _update_env(SALES_TABLE, bucket)

    print(
        f"\nDemo scenario for {anchor}:"
        f"\n  - {STORE_COUNT} stores × {len(CATEGORIES)} categories × {len(dates)} days = {n} records"
        f"\n  - Daily history: {dates[0]} to {dates[-1]}"
        f"\n  - Agent trend dates (same weekday): {', '.join(compare)}"
        f"\n  - {UNDERPERFORMER_COUNT} underperform (random): {', '.join(under)}"
        f"\n  - {NORMAL_COUNT} on-target (random): {', '.join(normal)}"
        f"\n  - {OUTPERFORMER_COUNT} outperform (random): {', '.join(over)}"
        f"\n\nNext: python scripts/view_sales_data.py {anchor}"
        f"\n      python scripts/run_agent.py {anchor}"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        sys.exit(1)
