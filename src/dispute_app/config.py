from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "sqlite+aiosqlite:///./data/disputes.db"
    checkpoint_url: str = "./data/checkpoints.db"
    app_mode: str = "local"  # local or aws
    api_key: str = "change-this-local-key"
    aws_region: str = "us-east-1"
    bedrock_model_id: str = ""
    bedrock_guardrail_id: str = ""
    bedrock_guardrail_version: str = ""
    opensearch_host: str = ""
    opensearch_index: str = "bank-policies"

    def validate_runtime(self) -> None:
        if self.app_mode not in {"local", "aws"}:
            raise ValueError("APP_MODE must be local or aws")
        if self.app_mode == "aws":
            missing = [name for name, value in {
                "BEDROCK_MODEL_ID": self.bedrock_model_id,
                "BEDROCK_GUARDRAIL_ID": self.bedrock_guardrail_id,
                "BEDROCK_GUARDRAIL_VERSION": self.bedrock_guardrail_version,
                "OPENSEARCH_HOST": self.opensearch_host,
            }.items() if not value]
            if missing:
                raise ValueError("AWS mode requires: " + ", ".join(missing))
            if not self.database_url.startswith("postgresql+asyncpg://") or not self.checkpoint_url.startswith("postgresql://"):
                raise ValueError("AWS mode requires PostgreSQL for cases and checkpoints")
            if self.api_key == "change-this-local-key":
                raise ValueError("Set a unique API_KEY in AWS mode")


@lru_cache
def get_settings() -> Settings:
    return Settings()
