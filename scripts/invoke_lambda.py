#!/usr/bin/env python3
"""Invoke the deployed daily analyst Lambda using credentials from .env."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from botocore.config import Config

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.aws.session import get_boto_session
from src.config.settings import get_settings

FUNCTION_NAME = "nandus-food-daily-analyst"
# Agent runs can take several minutes; default boto3 timeout is too short.
LAMBDA_CONFIG = Config(read_timeout=960, connect_timeout=60)


def main() -> None:
    parser = argparse.ArgumentParser(description="Invoke nandus-food-daily-analyst Lambda")
    parser.add_argument(
        "--run-date",
        help="Optional analysis date (YYYY-MM-DD). Defaults to today in the agent.",
    )
    parser.add_argument(
        "-o",
        "--output",
        default="out.json",
        help="File to write Lambda response payload (default: out.json)",
    )
    args = parser.parse_args()

    settings = get_settings()
    payload: dict[str, str] = {}
    if args.run_date:
        payload["run_date"] = args.run_date

    session = get_boto_session()
    lambda_client = session.client(
        "lambda",
        region_name=settings.aws_region,
        config=LAMBDA_CONFIG,
    )

    print(f"Invoking {FUNCTION_NAME} in {settings.aws_region}...")
    if payload:
        print(f"Payload: {json.dumps(payload)}")

    response = lambda_client.invoke(
        FunctionName=FUNCTION_NAME,
        InvocationType="RequestResponse",
        Payload=json.dumps(payload).encode("utf-8"),
    )

    status = response.get("StatusCode")
    function_error = response.get("FunctionError")
    raw_payload = response["Payload"].read().decode("utf-8")

    try:
        body = json.loads(raw_payload) if raw_payload else {}
    except json.JSONDecodeError:
        body = {"raw": raw_payload}

    out_path = Path(args.output)
    out_path.write_text(json.dumps(body, indent=2), encoding="utf-8")

    print(f"Status: {status}")
    if function_error:
        print(f"Function error: {function_error}", file=sys.stderr)
    print(json.dumps(body, indent=2))
    print(f"\nSaved to {out_path.resolve()}")

    if function_error or status != 200:
        sys.exit(1)


if __name__ == "__main__":
    main()
