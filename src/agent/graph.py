"""LangGraph ReAct agent backed by Amazon Bedrock."""

from __future__ import annotations

from datetime import date

from langchain_aws import ChatBedrockConverse
from langgraph.prebuilt import create_react_agent

from src.agent.prompts import ANALYST_SYSTEM_PROMPT, DAILY_TASK_TEMPLATE
from src.aws.session import get_boto_session
from src.config.settings import get_settings
from src.memory.store import InsightMemoryStore
from src.schema.registry import SchemaRegistry
from src.tools.agent_tools import get_all_tools


def build_llm() -> ChatBedrockConverse:
  settings = get_settings()
  session = get_boto_session()
  # Pass explicit client so Bedrock uses the same .env credentials as other tools.
  client = session.client("bedrock-runtime", region_name=settings.aws_region)
  return ChatBedrockConverse(
    model=settings.bedrock_model_id,
    region_name=settings.aws_region,
    temperature=0.2,
    client=client,
  )


def build_analyst_agent():
  """Create a ReAct agent with all operational tools."""
  registry = SchemaRegistry()
  system_prompt = ANALYST_SYSTEM_PROMPT.format(schema_context=registry.format_for_prompt())
  llm = build_llm()
  tools = get_all_tools()
  return create_react_agent(llm, tools, prompt=system_prompt)


def run_daily_analysis(run_date: str | None = None) -> dict:
  """Execute the full morning pipeline via the ReAct agent."""
  analysis_date = run_date or date.today().isoformat()
  cleared = InsightMemoryStore().clear_run_date(analysis_date)
  if cleared:
    print(f"Cleared {cleared} prior insight(s) for {analysis_date}")
  agent = build_analyst_agent()
  task = DAILY_TASK_TEMPLATE.format(run_date=analysis_date)
  result = agent.invoke({"messages": [("user", task)]})
  return {
    "run_date": analysis_date,
    "messages": result.get("messages", []),
  }
