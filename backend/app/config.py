"""Application settings: secrets from the environment, everything else from app.toml."""

import os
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


class KnowledgeSettings(BaseModel):
    directory: Path
    max_characters: int = Field(gt=0)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_nested_delimiter="__", extra="ignore")

    # Environment variables.
    environment: Literal["dev", "staging", "prod"] = "prod"
    database_url: SecretStr
    encryption_key: SecretStr
    cookie_secure: bool = True

    # config/app.toml.
    business_name: str
    auth: AuthSettings
    worker: WorkerSettings
    knowledge: KnowledgeSettings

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
