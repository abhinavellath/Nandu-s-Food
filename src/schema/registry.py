"""Schema registry — makes the agent work with any client-provided layout."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from src.config.settings import get_settings


class SchemaRegistry:
    """Loads and formats schema metadata for prompts and tool validation."""

    def __init__(self, config_path: Path | None = None) -> None:
        settings = get_settings()
        self.config_path = config_path or settings.schema_path
        self._config: dict[str, Any] = {}
        self.reload()

    def reload(self) -> None:
        if not self.config_path.exists():
            self._config = {"version": 1, "sources": {}, "relationships": [], "analytics_rules": {}}
            return
        with self.config_path.open(encoding="utf-8") as f:
            self._config = yaml.safe_load(f) or {}

    @property
    def analytics_rules(self) -> dict[str, Any]:
        return self._config.get("analytics_rules", {})

    def get_table_env_key(self, source_path: str) -> str | None:
        """Resolve dotted path like 'dynamodb.sales' to table_env variable name."""
        node: Any = self._config.get("sources", {})
        for part in source_path.split("."):
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        if isinstance(node, dict):
            return node.get("table_env")
        return None

    def format_for_prompt(self) -> str:
        """Human-readable schema context injected into the agent system prompt."""
        lines = [
            "## Data sources (schema registry)",
            "Use these definitions when forming hypotheses and SQL.",
            "",
        ]

        sources = self._config.get("sources", {})
        for source_type, tables in sources.items():
            if source_type.endswith("_optional"):
                continue
            lines.append(f"### {source_type.upper()}")
            if not isinstance(tables, dict):
                continue
            for name, meta in tables.items():
                if not isinstance(meta, dict):
                    continue
                lines.append(f"**{name}** — {meta.get('description', 'No description')}")
                if "key_schema" in meta:
                    ks = meta["key_schema"]
                    lines.append(
                        f"  Keys: {ks.get('partition_key')} (PK), {ks.get('sort_key', '—')} (SK)"
                    )
                for attr in meta.get("attributes", []):
                    lines.append(
                        f"  - {attr['name']} ({attr.get('type', '?')}): {attr.get('description', '')}"
                    )
                for col in meta.get("columns", []):
                    lines.append(f"  - {col['name']} ({col.get('type', '?')})")
                bucket_env = meta.get("bucket_env")
                if bucket_env:
                    lines.append(f"  S3 bucket env: {bucket_env}, prefix env: {meta.get('prefix_env')}")
                lines.append("")

        relationships = self._config.get("relationships", [])
        if relationships:
            lines.append("### Relationships")
            for rel in relationships:
                lines.append(f"- {rel['from']} → {rel['to']} via `{rel.get('join', '?')}`")
            lines.append("")

        rules = self.analytics_rules
        if rules:
            lines.append("### Analytics rules")
            lines.append(f"- Comparisons: {', '.join(rules.get('comparisons', []))}")
            lines.append(f"- Focus: {rules.get('focus', 'all stores')}")
            lines.append(f"- Categories: {', '.join(rules.get('categories', []))}")

        return "\n".join(lines)

    def to_json(self) -> str:
        return json.dumps(self._config, indent=2)

    def list_dynamodb_sources(self) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        for key, tables in self._config.get("sources", {}).items():
            if not key.startswith("dynamodb"):
                continue
            if isinstance(tables, dict):
                result.update(tables)
        return result
