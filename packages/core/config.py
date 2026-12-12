from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = ""
    database_url_sync: str = ""
    database_host: str = ""
    database_port: int = 5432
    database_name: str = ""
    database_user: str = ""
    database_password: str = ""
    db_pool_size: int = Field(default=5, ge=1)
    db_max_overflow: int = Field(default=5, ge=0)
    db_pool_timeout_seconds: int = Field(default=30, ge=1)
    db_pool_recycle_seconds: int = Field(default=1800, ge=1)

    # Security & Auth
    opspilot_api_secret: str = ""
    opspilot_secret: str = ""
    mcp_auth_token: str = ""
    control_plane_jwt_secret: str = ""
    enable_local_operator_auth: bool = False
    control_plane_admin_user: str = "admin"
    control_plane_admin_password: str = ""
    control_plane_admin_password_hash: str = ""
    cron_secret: str = ""
    mcp_server_url: str = ""
    cors_origins: str = ""
    cognito_region: str = ""
    cognito_user_pool_id: str = ""
    cognito_app_client_id: str = ""
    google_allowed_emails: str = ""

    # LLMs & Embeddings
    gemini_api_key: str = ""
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    primary_model: str = "gemini-3.5-flash-lite"
    shadow_model: str = "gemini-4-hydrogen"
    embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768

    # Agent Guardrails
    max_critic_loops: int = 3
    max_tool_calls: int = 6

    # Langfuse
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://jp.cloud.langfuse.com"
    langfuse_environment: str = "dev"

    # Channels
    slack_app_id: str = ""
    slack_client_id: str = ""
    slack_client_secret: str = ""
    slack_signing_secret: str = ""
    slack_app_token: str = ""
    slack_bot_token: str = ""
    telegram_bot_token: str = ""
    telegram_webhook_secret: str = ""
    discord_webhook_secret: str = ""
    gmail_imap_host: str = "imap.gmail.com"
    gmail_imap_user: str = ""
    gmail_imap_app_password: str = ""

    # SaaS & n8n
    n8n_base_url: str = ""
    n8n_api_key: str = ""
    n8n_webhook_secret: str = ""
    jira_base_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""
    hubspot_access_token: str = ""

    @model_validator(mode="after")
    def resolve_database_urls(self):
        if self.database_host:
            if not all(
                (self.database_name, self.database_user, self.database_password)
            ):
                raise ValueError(
                    "DATABASE_NAME, DATABASE_USER, and DATABASE_PASSWORD are required "
                    "when DATABASE_HOST is configured."
                )
            common = {
                "username": self.database_user,
                "password": self.database_password,
                "host": self.database_host,
                "port": self.database_port,
                "database": self.database_name,
                "query": {"sslmode": "require"},
            }
            if not self.database_url:
                self.database_url = URL.create("postgresql+asyncpg", **common).render_as_string(
                    hide_password=False
                )
            if not self.database_url_sync:
                self.database_url_sync = URL.create("postgresql+psycopg", **common).render_as_string(
                    hide_password=False
                )

        if not self.database_url:
            self.database_url = "postgresql+asyncpg://postgres:postgres@localhost:5432/opspilot"
        if not self.database_url_sync:
            parsed_url = make_url(self.database_url)
            self.database_url_sync = parsed_url.set(
                drivername="postgresql+psycopg"
            ).render_as_string(hide_password=False)
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
