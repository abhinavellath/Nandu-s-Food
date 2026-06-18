"""Persist agent run results to the output/ folder."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from src.config.settings import PROJECT_ROOT


def get_output_dir() -> Path:
    override = os.environ.get("OUTPUT_DIR")
    if override:
        return Path(override)
    return PROJECT_ROOT / "output"


def _message_text(content: Any) -> str:
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                parts.append(block.get("text", json.dumps(block)))
            else:
                parts.append(str(block))
        return "\n".join(parts)
    return str(content)


def _message_role(msg: Any) -> str:
    return getattr(msg, "type", None) or getattr(msg, "role", None) or msg.__class__.__name__


def save_run_outputs(run_date: str, messages: list[Any]) -> dict[str, str]:
    """Write markdown, HTML, and JSON artifacts. Returns paths as strings."""
    output_dir = get_output_dir()
    output_dir.mkdir(parents=True, exist_ok=True)

    serializable: list[dict[str, str]] = []
    md_lines = [f"# Daily Analysis — {run_date}", ""]

    final_text = ""
    for msg in messages:
        role = _message_role(msg)
        text = _message_text(getattr(msg, "content", msg))
        serializable.append({"role": role, "content": text})
        if text.strip():
            md_lines.append(f"## {role}")
            md_lines.append(text)
            md_lines.append("")
        if role in ("ai", "assistant") and text.strip():
            final_text = text

    md_path = output_dir / f"run_report_{run_date}.md"
    md_path.write_text("\n".join(md_lines), encoding="utf-8")

    json_path = output_dir / f"run_report_{run_date}.json"
    json_path.write_text(json.dumps(serializable, indent=2, ensure_ascii=False), encoding="utf-8")

    html_body = final_text or "\n".join(md_lines)
    html = f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><title>Daily Analysis {run_date}</title></head>
<body>
<h1>Daily Analysis — {run_date}</h1>
<pre style="font-family: sans-serif; white-space: pre-wrap;">{_escape_html(html_body)}</pre>
</body>
</html>"""
    html_path = output_dir / f"executive_summary_{run_date}.html"
    html_path.write_text(html, encoding="utf-8")

    return {
        "markdown": str(md_path),
        "html": str(html_path),
        "json": str(json_path),
    }


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
