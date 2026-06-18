#!/usr/bin/env python3
"""Check .env data config and whether sample records exist in AWS."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.aws.session import get_boto_session
from src.config.settings import get_settings


def main() -> None:
    settings = get_settings()
    print(f"Region: {settings.aws_region}")
    print(f"DYNAMODB_SALES_TABLE: {settings.dynamodb_sales_table or '(not set)'}")
    print(f"S3_BUDGET_BUCKET: {settings.s3_budget_bucket or '(not set)'}")

    if not settings.dynamodb_sales_table:
        print("\nFix: run  python scripts/seed_sample_data.py 2026-06-18")
        sys.exit(1)

    session = get_boto_session()
    ddb = session.client("dynamodb")
    try:
        ddb.describe_table(TableName=settings.dynamodb_sales_table)
        print(f"\nDynamoDB table OK: {settings.dynamodb_sales_table}")
        table = session.resource("dynamodb").Table(settings.dynamodb_sales_table)
        sample = table.scan(Limit=3).get("Items", [])
        print(f"Sample records found: {len(sample)} (scan limit 3)")
        if not sample:
            print("Table is empty — run: python scripts/seed_sample_data.py 2026-06-18")
    except ddb.exceptions.ResourceNotFoundException:
        print(f"\nTable missing — run: python scripts/seed_sample_data.py 2026-06-18")
        sys.exit(1)

    if not settings.s3_budget_bucket:
        print("\nS3 bucket not set — run: python scripts/seed_sample_data.py 2026-06-18")
        sys.exit(1)

    s3 = session.client("s3")
    try:
        s3.head_bucket(Bucket=settings.s3_budget_bucket)
        objs = s3.list_objects_v2(Bucket=settings.s3_budget_bucket, Prefix=settings.s3_budget_prefix)
        keys = [o["Key"] for o in objs.get("Contents", [])]
        print(f"S3 bucket OK: {settings.s3_budget_bucket}")
        print(f"Budget files: {keys or '(none)'}")
        if not keys:
            print("No budget CSV — run: python scripts/seed_sample_data.py 2026-06-18")
    except Exception as exc:
        print(f"\nS3 error: {exc}")
        print("Run: python scripts/seed_sample_data.py 2026-06-18")
        sys.exit(1)

    print("\nData setup looks good. Run: python scripts/run_agent.py 2026-06-18")


if __name__ == "__main__":
    main()
