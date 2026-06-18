#!/usr/bin/env python3
"""
View sales data seeded in DynamoDB.

Usage:
  python scripts/view_sales_data.py
  python scripts/view_sales_data.py 2026-06-18
  python scripts/view_sales_data.py 2026-06-18 STORE_01
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.aws.session import get_boto_session
from src.config.settings import get_settings


def _json_default(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    raise TypeError(f"Not serializable: {type(obj)}")


def _fetch_by_date(table, run_date: str, store_id: str | None = None) -> list[dict]:
    items: list[dict] = []
    kwargs: dict = {
        "FilterExpression": "transaction_date = :d",
        "ExpressionAttributeValues": {":d": run_date},
    }
    if store_id:
        kwargs["FilterExpression"] += " AND store_id = :s"
        kwargs["ExpressionAttributeValues"][":s"] = store_id

    response = table.scan(**kwargs)
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.scan(**kwargs, ExclusiveStartKey=response["LastEvaluatedKey"])
        items.extend(response.get("Items", []))
    return items


def _print_summary(items: list[dict], run_date: str) -> None:
    by_store: dict[str, float] = defaultdict(float)
    by_category: dict[str, float] = defaultdict(float)

    for item in items:
        by_store[item["store_id"]] += float(item["amount_inr"])
        by_category[item["category"]] += float(item["amount_inr"])

    print(f"\n=== Summary for {run_date} ===")
    print(f"Records: {len(items)}")
    print(f"Stores:  {len(by_store)}")
    print(f"\nSales by store (INR):")
    for store in sorted(by_store):
        print(f"  {store}: {by_store[store]:,.2f}")

    print(f"\nSales by category (INR):")
    for cat in sorted(by_category):
        print(f"  {cat}: {by_category[cat]:,.2f}")


def _print_table(items: list[dict]) -> None:
    if not items:
        print("No records found.")
        return

    rows = sorted(
        items,
        key=lambda x: (x["store_id"], x.get("category", "")),
    )
    print(f"\n{'store_id':<10} {'date':<12} {'category':<10} {'amount_inr':>12} {'qty_kg':>8}")
    print("-" * 56)
    for item in rows:
        print(
            f"{item['store_id']:<10} "
            f"{item['transaction_date']:<12} "
            f"{item['category']:<10} "
            f"{float(item['amount_inr']):>12,.2f} "
            f"{float(item['quantity_kg']):>8.2f}"
        )


def main() -> None:
    settings = get_settings()
    if not settings.dynamodb_sales_table:
        print("DYNAMODB_SALES_TABLE not set in .env")
        sys.exit(1)

    as_json = "--json" in sys.argv
    args = [a for a in sys.argv[1:] if a != "--json"]
    run_date = args[0] if len(args) > 0 else None
    store_id = args[1] if len(args) > 1 else None

    table = get_boto_session().resource("dynamodb").Table(settings.dynamodb_sales_table)
    print(f"Table: {settings.dynamodb_sales_table}")
    print(f"Region: {settings.aws_region}")

    if run_date:
        items = _fetch_by_date(table, run_date, store_id)
        if store_id:
            print(f"Filter: date={run_date}, store={store_id}")
        else:
            print(f"Filter: date={run_date}")
        _print_summary(items, run_date)
        if as_json:
            print(json.dumps(items, indent=2, default=_json_default))
        else:
            _print_table(items)
        return

    # No date — show available dates and counts
    print("\nScanning table for available dates...")
    all_items: list[dict] = []
    response = table.scan()
    all_items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"])
        all_items.extend(response.get("Items", []))

    dates: dict[str, int] = defaultdict(int)
    for item in all_items:
        dates[item["transaction_date"]] += 1

    print(f"\nTotal records: {len(all_items)}")
    print("Dates in table:")
    for d in sorted(dates):
        print(f"  {d}: {dates[d]} records")

    print("\nExamples:")
    print("  python scripts/view_sales_data.py 2026-06-18")
    print("  python scripts/view_sales_data.py 2026-06-18 STORE_01")
    print("  python scripts/view_sales_data.py --json 2026-06-18")


if __name__ == "__main__":
    main()
