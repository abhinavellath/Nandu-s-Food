"""Long-term insight memory backed by DynamoDB."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from src.aws.session import get_boto_session
from src.config.settings import get_settings


class InsightMemoryStore:
  def __init__(self) -> None:
    settings = get_settings()
    self.table_name = settings.dynamodb_memory_table
    self._client = get_boto_session().client("dynamodb")

  def save_insight(
    self,
    run_date: str,
    insight_type: str,
    payload: dict[str, Any],
    store_id: str | None = None,
  ) -> str:
    insight_id = f"{run_date}#{insight_type}#{store_id or 'global'}"
    item = {
      "insight_id": {"S": insight_id},
      "run_date": {"S": run_date},
      "insight_type": {"S": insight_type},
      "store_id": {"S": store_id or "global"},
      "payload": {"S": json.dumps(payload, default=str)},
      "created_at": {"S": datetime.now(timezone.utc).isoformat()},
    }
    self._client.put_item(TableName=self.table_name, Item=item)
    return insight_id

  def clear_run_date(self, run_date: str) -> int:
    """Delete all insights for a run date (call before a fresh analysis)."""
    items = self._scan_all_for_date(run_date)
    for item in items:
      self._client.delete_item(
        TableName=self.table_name,
        Key={"insight_id": {"S": item["insight_id"]["S"]}},
      )
    return len(items)

  def _scan_all_for_date(self, run_date: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    response = self._client.scan(
      TableName=self.table_name,
      FilterExpression="begins_with(insight_id, :prefix)",
      ExpressionAttributeValues={":prefix": {"S": f"{run_date}#"}},
    )
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
      response = self._client.scan(
        TableName=self.table_name,
        FilterExpression="begins_with(insight_id, :prefix)",
        ExpressionAttributeValues={":prefix": {"S": f"{run_date}#"}},
        ExclusiveStartKey=response["LastEvaluatedKey"],
      )
      items.extend(response.get("Items", []))
    return items

  def query_recent(self, run_date: str, limit: int = 20) -> list[dict[str, Any]]:
    items = self._scan_all_for_date(run_date)
    items.sort(key=lambda x: x.get("created_at", {}).get("S", ""), reverse=True)
    return [self._deserialize(item) for item in items[:limit]]
  @staticmethod
  def _deserialize(item: dict[str, Any]) -> dict[str, Any]:
    return {
      "insight_id": item["insight_id"]["S"],
      "run_date": item["run_date"]["S"],
      "insight_type": item["insight_type"]["S"],
      "store_id": item["store_id"]["S"],
      "payload": json.loads(item["payload"]["S"]),
      "created_at": item["created_at"]["S"],
    }
