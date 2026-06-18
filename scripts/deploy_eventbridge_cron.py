#!/usr/bin/env python3
"""
Deploy EventBridge cron + Lambda for daily morning analysis.

Creates:
  - IAM role for Lambda
  - Lambda function (packages src + dependencies)
  - EventBridge rule on a schedule (default 6:00 AM IST)
  - Permission for EventBridge to invoke Lambda

Usage:
  python scripts/deploy_eventbridge_cron.py
  python scripts/deploy_eventbridge_cron.py --schedule "cron(0 1 * * ? *)"   # 6:30 AM IST

Requires .env with AWS credentials and service configuration.
"""

from __future__ import annotations

import argparse
import io
import json
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.aws.session import get_boto_session
from src.config.settings import PROJECT_ROOT, get_settings

FUNCTION_NAME = "nandus-food-daily-analyst"
ROLE_NAME = "nandus-food-lambda-analyst-role"
RULE_NAME = "nandus-food-daily-morning-schedule"
HANDLER = "bootstrap.handler"
RUNTIME = "python3.11"
TIMEOUT = 900
MEMORY = 1024
ZIP_DIRECT_LIMIT = 50 * 1024 * 1024  # 50 MB
LAMBDA_PLATFORM = "manylinux2014_x86_64"
LAMBDA_PYTHON_VERSION = "3.11"


def _install_lambda_dependencies(build_dir: Path) -> None:
    """Install Linux x86_64 wheels so the package runs on Lambda (not local OS)."""
    req_file = PROJECT_ROOT / "requirements.txt"
    base_cmd = [
        sys.executable,
        "-m",
        "pip",
        "install",
        "-r",
        str(req_file),
        "-t",
        str(build_dir),
        "--platform",
        LAMBDA_PLATFORM,
        "--python-version",
        LAMBDA_PYTHON_VERSION,
        "--implementation",
        "cp",
        "--upgrade",
        "--no-cache-dir",
    ]
    print(f"Installing Linux ({LAMBDA_PLATFORM}) dependencies for Lambda...")
    try:
        subprocess.check_call(base_cmd + ["--only-binary", ":all:", "-q"])
    except subprocess.CalledProcessError:
        print("Retrying without --only-binary...")
        subprocess.check_call(base_cmd + ["-q"])


def _verify_lambda_native_modules(build_dir: Path) -> None:
    """Fail fast if Windows binaries were packaged by mistake."""
    checks = {
        "pydantic_core": "_pydantic_core",
        "duckdb": "duckdb",
    }
    for pkg, stem in checks.items():
        pkg_dir = build_dir / pkg
        if not pkg_dir.is_dir():
            continue
        if list(pkg_dir.glob(f"{stem}*.pyd")):
            raise RuntimeError(
                f"{pkg} has Windows (.pyd) binaries. "
                "Upgrade pip and redeploy: python -m pip install --upgrade pip"
            )
        if pkg == "pydantic_core" and not list(pkg_dir.glob(f"{stem}*.so")):
            raise RuntimeError(
                "pydantic_core Linux (.so) extension missing from deployment package."
            )


def _prune_package_dir(build_dir: Path) -> None:
    for path in build_dir.rglob("__pycache__"):
        shutil.rmtree(path, ignore_errors=True)
    for path in build_dir.rglob("*.py[co]"):
        path.unlink(missing_ok=True)

# Lambda sets these automatically; passing them causes InvalidParameterValueException.
RESERVED_LAMBDA_ENV_KEYS = frozenset(
    {
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_LAMBDA_FUNCTION_NAME",
        "AWS_LAMBDA_FUNCTION_VERSION",
        "AWS_LAMBDA_FUNCTION_MEMORY_SIZE",
        "AWS_LAMBDA_LOG_GROUP_NAME",
        "AWS_LAMBDA_LOG_STREAM_NAME",
        "LAMBDA_TASK_ROOT",
        "LAMBDA_RUNTIME_DIR",
        "_HANDLER",
    }
)


def _lambda_env_vars() -> dict[str, str]:
    settings = get_settings()
    env = {
        "BEDROCK_MODEL_ID": settings.bedrock_model_id,
        "DYNAMODB_SALES_TABLE": settings.dynamodb_sales_table,
        "DYNAMODB_MEMORY_TABLE": settings.dynamodb_memory_table,
        "S3_BUDGET_BUCKET": settings.s3_budget_bucket,
        "S3_BUDGET_PREFIX": settings.s3_budget_prefix,
        "SES_SENDER_EMAIL": settings.ses_sender_email,
        "SES_RECIPIENT_EMAILS": settings.ses_recipient_emails,
        "SCHEMA_CONFIG_PATH": "config/schemas.yaml",
        "S3_REPORTS_PREFIX": settings.s3_reports_prefix,
    }
    return {k: v for k, v in env.items() if v and k not in RESERVED_LAMBDA_ENV_KEYS}


def _trust_policy() -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": {"Service": "lambda.amazonaws.com"},
                "Action": "sts:AssumeRole",
            }
        ],
    }


def _execution_policy() -> dict:
    return {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": [
                    "logs:CreateLogGroup",
                    "logs:CreateLogStream",
                    "logs:PutLogEvents",
                ],
                "Resource": "arn:aws:logs:*:*:*",
            },
            {
                "Effect": "Allow",
                "Action": ["bedrock:*"],
                "Resource": "*",
            },
            {
                "Effect": "Allow",
                "Action": ["dynamodb:*"],
                "Resource": "*",
            },
            {
                "Effect": "Allow",
                "Action": ["s3:*"],
                "Resource": "*",
            },
            {
                "Effect": "Allow",
                "Action": ["ses:SendEmail", "ses:SendRawEmail"],
                "Resource": "*",
            },
        ],
    }


def _ensure_role(iam) -> str:
    try:
        role = iam.get_role(RoleName=ROLE_NAME)
        return role["Role"]["Arn"]
    except iam.exceptions.NoSuchEntityException:
        pass

    print(f"Creating IAM role {ROLE_NAME}...")
    role = iam.create_role(
        RoleName=ROLE_NAME,
        AssumeRolePolicyDocument=json.dumps(_trust_policy()),
        Description="Lambda role for Nandu's Food daily analyst",
    )
    role_arn = role["Role"]["Arn"]
    iam.put_role_policy(
        RoleName=ROLE_NAME,
        PolicyName="nandus-food-lambda-policy",
        PolicyDocument=json.dumps(_execution_policy()),
    )
    print("Waiting for role propagation...")
    time.sleep(10)
    return role_arn


def _build_zip(build_dir: Path) -> Path:
    if build_dir.exists():
        shutil.rmtree(build_dir)
    build_dir.mkdir(parents=True)

    print("Installing dependencies (may take a few minutes)...")
    _install_lambda_dependencies(build_dir)
    _verify_lambda_native_modules(build_dir)
    _prune_package_dir(build_dir)

    # Application code
    shutil.copytree(PROJECT_ROOT / "src", build_dir / "src")
    shutil.copytree(PROJECT_ROOT / "config", build_dir / "config")

    bootstrap = '''
import os
os.environ.setdefault("SCHEMA_CONFIG_PATH", "config/schemas.yaml")
os.environ.setdefault("OUTPUT_DIR", "/tmp/output")
from src.pipeline.lambda_handler import handler
'''
    (build_dir / "bootstrap.py").write_text(bootstrap.strip() + "\n", encoding="utf-8")

    zip_path = PROJECT_ROOT / "build" / "lambda_package.zip"
    zip_path.parent.mkdir(exist_ok=True)
    print("Creating deployment zip...")
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in build_dir.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(build_dir))
    print(f"Package size: {zip_path.stat().st_size / 1024 / 1024:.1f} MB")
    return zip_path


def _code_create_args(zip_path: Path, zip_bytes: bytes, settings) -> dict:
    if len(zip_bytes) > ZIP_DIRECT_LIMIT:
        if not settings.s3_budget_bucket:
            raise RuntimeError("Package >50MB — set S3_BUDGET_BUCKET in .env for S3 deploy")
        s3 = get_boto_session().client("s3")
        key = "lambda/nandus-food-daily-analyst.zip"
        s3.upload_file(str(zip_path), settings.s3_budget_bucket, key)
        return {"S3Bucket": settings.s3_budget_bucket, "S3Key": key}
    return {"ZipFile": zip_bytes}


def _code_update_args(zip_path: Path, zip_bytes: bytes, settings) -> dict:
    if len(zip_bytes) > ZIP_DIRECT_LIMIT:
        if not settings.s3_budget_bucket:
            raise RuntimeError("Package >50MB — set S3_BUDGET_BUCKET in .env for S3 deploy")
        s3 = get_boto_session().client("s3")
        key = "lambda/nandus-food-daily-analyst.zip"
        s3.upload_file(str(zip_path), settings.s3_budget_bucket, key)
        return {"S3Bucket": settings.s3_budget_bucket, "S3Key": key}
    return {"ZipFile": zip_bytes}


def _wait_for_lambda_ready(lambda_client, label: str = "Lambda") -> None:
    print(f"Waiting for {label} to become active...")
    for _ in range(60):
        cfg = lambda_client.get_function_configuration(FunctionName=FUNCTION_NAME)
        state = cfg.get("State")
        status = cfg.get("LastUpdateStatus")
        if state == "Active" and status in ("Successful", None):
            return
        if status == "Failed":
            raise RuntimeError(f"Lambda update failed: {cfg.get('LastUpdateStatusReason')}")
        time.sleep(5)
    raise RuntimeError(f"Timed out waiting for {label} to become active")


def _update_lambda_configuration(lambda_client, role_arn: str, env_vars: dict) -> None:
    for attempt in range(12):
        try:
            lambda_client.update_function_configuration(
                FunctionName=FUNCTION_NAME,
                Runtime=RUNTIME,
                Role=role_arn,
                Handler=HANDLER,
                Timeout=TIMEOUT,
                MemorySize=MEMORY,
                Environment={"Variables": env_vars},
            )
            return
        except lambda_client.exceptions.ResourceConflictException:
            if attempt == 11:
                raise
            print("Lambda still updating, retrying configuration...")
            time.sleep(10)


def _deploy_lambda_code(lambda_client, zip_path: Path, role_arn: str, env_vars: dict) -> None:
    settings = get_settings()
    zip_bytes = zip_path.read_bytes()

    try:
        lambda_client.get_function(FunctionName=FUNCTION_NAME)
        print(f"Updating Lambda {FUNCTION_NAME}...")
        code_update = _code_update_args(zip_path, zip_bytes, settings)
        lambda_client.update_function_code(FunctionName=FUNCTION_NAME, **code_update)
        _wait_for_lambda_ready(lambda_client, "code update")
        _update_lambda_configuration(lambda_client, role_arn, env_vars)
    except lambda_client.exceptions.ResourceNotFoundException:
        print(f"Creating Lambda {FUNCTION_NAME}...")
        code = _code_create_args(zip_path, zip_bytes, settings)
        lambda_client.create_function(
            FunctionName=FUNCTION_NAME,
            Runtime=RUNTIME,
            Role=role_arn,
            Handler=HANDLER,
            Timeout=TIMEOUT,
            MemorySize=MEMORY,
            Environment={"Variables": env_vars},
            Code=code,
        )

    _wait_for_lambda_ready(lambda_client)


def _setup_eventbridge(events, lambda_client, schedule: str, account_id: str) -> None:
    settings = get_settings()
    fn_arn = lambda_client.get_function(FunctionName=FUNCTION_NAME)["Configuration"]["FunctionArn"]

    print(f"EventBridge schedule: {schedule}")
    events.put_rule(
        Name=RULE_NAME,
        ScheduleExpression=schedule,
        State="ENABLED",
        Description="Daily morning AI business analyst for Nandu's Food",
    )
    events.put_targets(
        Rule=RULE_NAME,
        Targets=[
            {
                "Id": "DailyAnalystLambda",
                "Arn": fn_arn,
                "Input": json.dumps({}),
            }
        ],
    )

    try:
        lambda_client.add_permission(
            FunctionName=FUNCTION_NAME,
            StatementId="EventBridgeInvoke",
            Action="lambda:InvokeFunction",
            Principal="events.amazonaws.com",
            SourceArn=f"arn:aws:events:{settings.aws_region}:{account_id}:rule/{RULE_NAME}",
        )
    except lambda_client.exceptions.ResourceConflictException:
        pass

    print(f"Rule enabled: {RULE_NAME}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Deploy EventBridge cron + Lambda")
    parser.add_argument(
        "--schedule",
        default=get_settings().eventbridge_schedule,
        help='EventBridge cron (default: 6:00 AM IST = cron(30 0 * * ? *))',
    )
    args = parser.parse_args()

    session = get_boto_session()
    sts = session.client("sts")
    account_id = sts.get_caller_identity()["Account"]
    iam = session.client("iam")
    lambda_client = session.client("lambda")
    events = session.client("events")

    build_dir = PROJECT_ROOT / "build" / "package"
    zip_path = _build_zip(build_dir)
    role_arn = _ensure_role(iam)
    env_vars = _lambda_env_vars()
    _deploy_lambda_code(lambda_client, zip_path, role_arn, env_vars)
    _setup_eventbridge(events, lambda_client, args.schedule, account_id)

    settings = get_settings()
    print(
        f"\nDeployment complete."
        f"\n  Lambda:     {FUNCTION_NAME}"
        f"\n  Schedule:   {args.schedule}"
        f"\n  Region:     {settings.aws_region}"
        f"\n  Reports S3: s3://{settings.s3_budget_bucket}/{settings.s3_reports_prefix}<date>/"
        f"\n\nTest manually (uses .env credentials):"
        f"\n  python scripts/invoke_lambda.py"
        f"\n  python scripts/invoke_lambda.py --run-date 2026-06-18"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Deploy failed: {exc}", file=sys.stderr)
        sys.exit(1)
