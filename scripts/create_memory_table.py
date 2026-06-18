#!/usr/bin/env python3
"""Create the agent-insights-memory DynamoDB table using project .env credentials."""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.aws.session import get_boto_session
from src.config.settings import get_settings


def main() -> None:
    settings = get_settings()
    table_def_path = Path(__file__).resolve().parent.parent / "infra" / "dynamodb-memory-table.json"
    table_def = json.loads(table_def_path.read_text(encoding="utf-8"))
    table_name = settings.dynamodb_memory_table
    table_def["TableName"] = table_name

    client = get_boto_session().client("dynamodb")

    try:
        client.describe_table(TableName=table_name)
        print(f"Table already exists: {table_name}")
        return
    except client.exceptions.ResourceNotFoundException:
        pass

    print(f"Creating table {table_name} in {settings.aws_region}...")
    client.create_table(**table_def)
    waiter = client.get_waiter("table_exists")
    waiter.wait(TableName=table_name)
    print(f"Created: {table_name}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Failed: {exc}", file=sys.stderr)
        sys.exit(1)
