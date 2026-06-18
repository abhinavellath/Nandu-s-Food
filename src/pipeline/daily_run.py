"""Daily morning pipeline entrypoint."""

from src.agent.graph import run_daily_analysis
from src.config.settings import PROJECT_ROOT, get_settings
from src.pipeline.output_writer import save_run_outputs


def main(run_date: str | None = None) -> None:
  settings = get_settings()
  if not settings.dynamodb_sales_table or not settings.s3_budget_bucket:
    print("WARNING: Data sources not configured in .env")
    print("  Run: python scripts/seed_sample_data.py", run_date or "")
    print()

  result = run_daily_analysis(run_date)
  messages = result.get("messages", [])
  analysis_date = result["run_date"]

  print(f"\n=== Analysis complete for {analysis_date} ===\n")

  if messages:
    paths = save_run_outputs(analysis_date, messages)
    final = messages[-1]
    content = getattr(final, "content", str(final))
    if isinstance(content, list):
      content = "\n".join(
        block.get("text", str(block)) if isinstance(block, dict) else str(block)
        for block in content
      )
    print(content)
    print(f"\n--- Saved to output/ ---")
    print(f"  HTML:     {paths['html']}")
    print(f"  Markdown: {paths['markdown']}")
    print(f"  JSON:     {paths['json']}")
  else:
    print("No messages returned.")
    (PROJECT_ROOT / "output").mkdir(parents=True, exist_ok=True)


if __name__ == "__main__":
  import sys

  date_arg = sys.argv[1] if len(sys.argv) > 1 else None
  main(date_arg)
