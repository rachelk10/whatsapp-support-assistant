"""Application settings: secrets from the environment, everything else from app.toml."""

import os
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

DEFAULT_CONFIG_FILE = Path(__file__).resolve().parent.parent / "config" / "app.toml"


class AuthSettings(BaseModel):
    session_days: int = Field(gt=0)
    min_password_length: int = Field(ge=8)
    failure_window_minutes: int = Field(gt=0)
    max_failures_per_account: int = Field(gt=0)
    max_failures_per_ip: int = Field(gt=0)
    # Development only: no two-step authentication for anyone. Refused in other environments.
    skip_mfa: bool = False


class WorkerSettings(BaseModel):
    heartbeat_seconds: float = Field(gt=0)
    heartbeat_max_age_seconds: int = Field(gt=0)
    poll_seconds: float = Field(gt=0)
    timer_scan_seconds: float = Field(gt=0)


class KnowledgeSettings(BaseModel):
    directory: Path
    max_characters: int = Field(gt=0)


class LLMSettings(BaseModel):
    provider: Literal["openai"]
    # A dated snapshot, so the model does not change under the bot.
    model: str
    timeout_seconds: float = Field(gt=0)
    # US dollars per million tokens, for LLMCallLog.cost_estimate.
    input_price_per_million: Decimal = Field(ge=0)
    output_price_per_million: Decimal = Field(ge=0)
    # Calls stop when the estimated cost of the current month reaches the cap.
    monthly_cost_cap: Decimal = Field(gt=0)
    history_messages: int = Field(gt=0)


class PipelineSettings(BaseModel):
    debounce_seconds: float = Field(ge=0)
    stuck_minutes: int = Field(gt=0)
    max_attempts: int = Field(gt=0)
    # How many times the answer is prepared again when the customer writes meanwhile.
    max_restarts: int = Field(ge=0)
    rate_limit_per_hour: int = Field(gt=0)
    rate_limit_per_day: int = Field(gt=0)
    inactive_days: int = Field(gt=0)
    # A message that waited longer (counted from the end of a closure) is not answered.
    backlog_max_age_hours: float = Field(gt=0)


class WorkflowSettings(BaseModel):
    idle_partial_hours: float = Field(gt=0)
    same_request_days: int = Field(gt=0)
    max_asks_per_field: int = Field(gt=0)
    # Related details asked in one question. The name is always asked alone.
    fields_per_question: int = Field(ge=1, le=2)
    # Flows asked about once, in general, instead of detail after detail.
    general_ask_flows: list[str] = []
    max_unclear: int = Field(gt=0)
    # Times she may press for a price the knowledge base does not have before a handoff.
    price_presses: int = Field(gt=0)
    summary_value_characters: int = Field(gt=0)
    # The model's summary of an inquiry for the secretary.
    bot_summary_delay_seconds: float = Field(ge=0)
    bot_summary_messages: int = Field(gt=0)
    bot_summary_characters: int = Field(gt=0)


class OutboxSettings(BaseModel):
    # Seconds to wait before each further attempt. Its length is the number of retries.
    backoff_seconds: list[float] = Field(min_length=1)


class AlertSettings(BaseModel):
    # Defaults. A row in bot_settings with the same key (set on the settings screen) wins.
    # Urgent inquiries and the daily summary.
    alert_email: str = ""
    # Failures: messages that could not be processed or sent, the model not responding.
    admin_email: str = ""
    # Israel time, "HH:MM".
    daily_summary_time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    # The same failure is emailed at most once in this period.
    failure_alert_minutes: int = Field(gt=0)
    # Seconds to wait before each further attempt. Its length is the number of retries.
    backoff_seconds: list[float] = Field(min_length=1)
    # Template file of the emails.
    emails_file: Path = Path(__file__).resolve().parent.parent / "config" / "emails.toml"


class SMTPSettings(BaseModel):
    """Environment variables only (SMTP__HOST and so on). No host: email is off."""

    host: str | None = None
    port: int = 587
    # none (a local test server such as Mailpit), starttls, or ssl.
    security: Literal["none", "starttls", "ssl"] = "starttls"
    username: str | None = None
    password: SecretStr | None = None
    from_address: str = "bot@localhost"
    timeout_seconds: float = 20


class AnswerCheckSettings(BaseModel):
    max_characters: int = Field(gt=0)
    # Phone numbers, emails and links the bot may always give, besides the knowledge base.
    allowed_contacts: list[str]
    # Wording of a promise. Allowed only when it appears in the knowledge base.
    promise_phrases: list[str]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_nested_delimiter="__", extra="ignore")

    # Environment variables.
    environment: Literal["dev", "staging", "prod"] = "prod"
    database_url: SecretStr
    encryption_key: SecretStr
    cookie_secure: bool = True
    openai_api_key: SecretStr | None = None
    smtp: SMTPSettings = SMTPSettings()
    # The address of the secretary interface, for links in emails.
    public_url: str = "http://localhost:8080"

    # config/app.toml.
    business_name: str
    auth: AuthSettings
    worker: WorkerSettings
    knowledge: KnowledgeSettings
    llm: LLMSettings
    pipeline: PipelineSettings
    workflow: WorkflowSettings
    outbox: OutboxSettings
    alerts: AlertSettings
    answer_checks: AnswerCheckSettings
    # Default wording of the customer-facing templates. A row in message_templates overrides it.
    templates_file: Path = Path(__file__).resolve().parent.parent / "config" / "templates.toml"
    # Hebrew names of the collected details and their values, for summaries.
    labels_file: Path = Path(__file__).resolve().parent.parent / "config" / "labels.toml"

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        config_file = os.environ.get("CONFIG_FILE", DEFAULT_CONFIG_FILE)
        return (
            init_settings,
            env_settings,
            TomlConfigSettingsSource(settings_cls, toml_file=config_file),
        )


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    check_settings(settings)
    return settings


def check_settings(settings: Settings) -> None:
    # Checked here and not in a validator, whose error message would include the secrets.
    if settings.auth.skip_mfa and settings.environment != "dev":
        raise RuntimeError("AUTH__SKIP_MFA is allowed only when ENVIRONMENT=dev")
