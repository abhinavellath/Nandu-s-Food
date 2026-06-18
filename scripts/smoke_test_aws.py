#!/usr/bin/env python3
"""Verify AWS IAM access for ap-south-1."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.aws.session import get_boto_session
from src.config.settings import get_settings


def main() -> None:
  settings = get_settings()
  session = get_boto_session()
  print(f"Region: {settings.aws_region}")
  if settings.aws_access_key_id:
    masked = settings.aws_access_key_id[:4] + "..." + settings.aws_access_key_id[-4:]
    print(f"Auth: access key from .env ({masked})")
  elif settings.aws_profile:
    print(f"Auth: profile {settings.aws_profile}")
  else:
    print("Auth: default credential chain (no keys in .env)")

  sts = session.client("sts")
  identity = sts.get_caller_identity()
  print(f"Account: {identity['Account']}")
  print(f"ARN: {identity['Arn']}")

  bedrock = session.client("bedrock", region_name=settings.aws_region)
  models = bedrock.list_foundation_models(byOutputModality="TEXT")
  count = len(models.get("modelSummaries", []))
  print(f"Bedrock text models available: {count}")

  if settings.bedrock_model_id:
    runtime = session.client("bedrock-runtime", region_name=settings.aws_region)
    try:
      runtime.converse(
        modelId=settings.bedrock_model_id,
        messages=[{"role": "user", "content": [{"text": "ping"}]}],
        inferenceConfig={"maxTokens": 8, "temperature": 0},
      )
      print(f"Bedrock converse OK: {settings.bedrock_model_id}")
    except Exception as exc:
      print(f"Bedrock converse check failed: {exc}")
      print("Enable model access in Bedrock console for ap-south-1, or update BEDROCK_MODEL_ID.")

  dynamodb = session.client("dynamodb")
  tables = dynamodb.list_tables().get("TableNames", [])
  print(f"DynamoDB tables: {len(tables)}")
  for name in tables[:10]:
    print(f"  - {name}")

  if settings.s3_budget_bucket:
    s3 = session.client("s3")
    s3.head_bucket(Bucket=settings.s3_budget_bucket)
    print(f"S3 budget bucket OK: {settings.s3_budget_bucket}")
  else:
    print("S3 budget bucket: not configured")

  print("\nSmoke test passed.")


if __name__ == "__main__":
  try:
    main()
  except Exception as exc:
    print(f"Smoke test failed: {exc}", file=sys.stderr)
    sys.exit(1)
