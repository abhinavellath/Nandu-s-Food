"""Application settings loaded from environment."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env" if (PROJECT_ROOT / ".env").is_file() else None,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    lambda_function_name: str = "nandus-food-daily-analyst"
    eventbridge_schedule: str = "cron(30 0 * * ? *)"  # 6:00 AM IST (UTC+5:30)
    s3_reports_prefix: str = "reports/"

    aws_region: str = Field(default="ap-south-1", validation_alias="AWS_REGION")
    aws_profile: str | None = None
    aws_access_key_id: str | None = None
    aws_secret_access_key: str | None = None

    bedrock_model_id: str = "apac.anthropic.claude-3-5-sonnet-20240620-v1:0"

    dynamodb_sales_table: str = ""
    dynamodb_stock_table: str = ""
    dynamodb_memory_table: str = "agent-insights-memory"

    s3_budget_bucket: str = ""
    s3_budget_prefix: str = "budgets/"

    ses_sender_email: str = ""
    ses_recipient_emails: str = "ops@example.com"

    schema_config_path: str = "config/schemas.yaml"

    @property
    def schema_path(self) -> Path:
        path = Path(self.schema_config_path)
        return path if path.is_absolute() else PROJECT_ROOT / path

    @property
    def recipient_list(self) -> list[str]:
        return [e.strip() for e in self.ses_recipient_emails.split(",") if e.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
