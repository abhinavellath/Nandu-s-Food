# Nandu's Food — AI Business Analyst (LangGraph + Bedrock)

Automated morning pipeline: ingest sales (DynamoDB) + budgets (S3) → ReAct investigation → insights → email (SES).

**Region:** `ap-south-1`

## Architecture

```
EventBridge (cron) / manual run
        │
        ▼
  LangGraph ReAct Agent (Bedrock Claude)
        │
        ├── query_dynamodb_sales
        ├── query_s3_budgets
        ├── execute_sql (DuckDB hydration layer)
        ├── save_insight / recall_insights (DynamoDB memory)
        └── send_executive_email (SES)
```

The agent is **schema-agnostic**: update `config/schemas.yaml` when the client shares real table layouts. No code changes required for new columns or tables.

## Quick start

```powershell
cd "c:\Users\user\Desktop\Nandu's Food"
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
# Edit .env with IAM keys, table names, S3 bucket, SES emails
```

Verify AWS access:

```powershell
python scripts/smoke_test_aws.py
```

Create the insights memory table (one-time):

```powershell
python scripts/create_memory_table.py
```

Seed demo data (one-time / refresh):

```powershell
python scripts/seed_sample_data.py 2026-06-18
python scripts/verify_data_setup.py
```

Run the agent:

```powershell
python scripts/run_agent.py
python scripts/run_agent.py 2026-06-18
```

Optional — enable email when ready:

```powershell
python scripts/setup_ses.py
```

## Configuration

| Env var | Purpose |
|---------|---------|
| `AWS_REGION` | `ap-south-1` |
| `AWS_PROFILE` | IAM user profile |
| `BEDROCK_MODEL_ID` | Bedrock model (Claude 3.5 Sonnet default) |
| `DYNAMODB_SALES_TABLE` | Sales transactions table |
| `S3_BUDGET_BUCKET` | Budget CSV bucket |
| `DYNAMODB_MEMORY_TABLE` | Insight persistence |
| `SES_SENDER_EMAIL` | Verified SES sender |
| `SES_RECIPIENT_EMAILS` | Comma-separated recipients |

## When client schema arrives

1. Update `config/schemas.yaml` with real tables, keys, attributes, relationships.
2. Set `DYNAMODB_SALES_TABLE`, `S3_BUDGET_BUCKET`, etc. in `.env`.
3. Re-run — the agent picks up new schema via `get_schema_context`.

## Hackathon demo slice

- 5–10 stores, one category, same-day-last-week comparison
- Agent tools work even with partial config (graceful `not_configured` responses)

## Scripts

| Script | When to use |
|--------|-------------|
| `run_agent.py` | **Main** — daily analysis pipeline |
| `seed_sample_data.py` | Load 30 days of demo sales + budgets |
| `verify_data_setup.py` | Confirm DynamoDB/S3 data before a run |
| `view_sales_data.py` | Inspect seeded sales for a date |
| `smoke_test_aws.py` | Verify AWS keys, Bedrock, DynamoDB |
| `create_memory_table.py` | One-time — insights memory table |
| `setup_ses.py` | One-time — verify email for SES send |
| `deploy_eventbridge_cron.py` | Deploy EventBridge cron + Lambda scheduler |

## EventBridge daily cron

Deploy automated morning runs (default **6:00 AM IST**):

```powershell
python scripts/deploy_eventbridge_cron.py
```

Custom schedule (EventBridge cron is **UTC**):

```powershell
python scripts/deploy_eventbridge_cron.py --schedule "cron(0 1 * * ? *)"
```

Reports from Lambda are uploaded to `s3://<S3_BUDGET_BUCKET>/reports/<date>/`.

Test Lambda manually:

```powershell
aws lambda invoke --function-name nandus-food-daily-analyst --region ap-south-1 response.json
```

## Project layout

```
config/schemas.yaml      # Schema registry (client updates this)
src/agent/graph.py       # LangGraph ReAct agent
src/tools/agent_tools.py # DynamoDB, S3, SQL, memory, SES tools
src/schema/registry.py   # Schema → prompt injection
src/pipeline/daily_run.py
scripts/run_agent.py
scripts/seed_sample_data.py
scripts/smoke_test_aws.py
```
