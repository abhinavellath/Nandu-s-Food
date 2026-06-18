"""AWS Lambda entrypoint for EventBridge scheduled daily analysis."""

from __future__ import annotations

import json
import os
from typing import Any

from src.agent.graph import run_daily_analysis
from src.aws.session import get_boto_session
from src.config.settings import get_settings
from src.pipeline.output_writer import save_run_outputs


def _upload_reports_to_s3(paths: dict[str, str], run_date: str) -> list[str]:
    """Upload report artifacts to S3 when running on Lambda."""
    settings = get_settings()
    bucket = settings.s3_budget_bucket
    if not bucket or not paths:
        return []

    prefix = os.environ.get("S3_REPORTS_PREFIX", "reports/")
    s3 = get_boto_session().client("s3")
    uploaded: list[str] = []

    for key, local_path in paths.items():
        if not os.path.isfile(local_path):
            continue
        s3_key = f"{prefix}{run_date}/{os.path.basename(local_path)}"
        s3.upload_file(local_path, bucket, s3_key)
        uploaded.append(f"s3://{bucket}/{s3_key}")

    return uploaded


def handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """
    EventBridge cron target. Optional event: {"run_date": "2026-06-18"}.
    Reports saved to /tmp/output on Lambda and uploaded to S3 when configured.
    """
    os.environ.setdefault("SCHEMA_CONFIG_PATH", "config/schemas.yaml")
    os.environ.setdefault("OUTPUT_DIR", "/tmp/output")

    run_date = event.get("run_date") if isinstance(event, dict) else None
    result = run_daily_analysis(run_date)
    messages = result.get("messages", [])
    analysis_date = result["run_date"]

    response: dict[str, Any] = {
        "status": "ok",
        "run_date": analysis_date,
        "message_count": len(messages),
    }

    if messages:
        paths = save_run_outputs(analysis_date, messages)
        response["local_paths"] = paths
        response["s3_paths"] = _upload_reports_to_s3(paths, analysis_date)
    else:
        response["status"] = "no_messages"

    print(json.dumps(response, indent=2))
    return response
