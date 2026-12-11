from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Database
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/opspilot"
    database_url_sync: str = "postgresql+psycopg://postgres:postgres@localhost:5432/opspilot"

    # Security & Auth
    opspilot_api_secret: str = "opspilot-dev-hmac-secret"
    opspilot_secret: str = ""
    mcp_auth_token: str = "opspilot-mcp-rbac-token"
    control_plane_jwt_secret: str = "opspilot-jwt-secret"
    control_plane_admin_user: str = "admin"
    control_plane_admin_password: str = "opspilot-admin-dev"
    control_plane_admin_password_hash: str = ""
    cron_secret: str = ""
    mcp_server_url: str = ""
    cors_origins: str = ""
    supabase_url: str = "https://mwljacrqiuqqvbwxrgbq.supabase.co"
    supabase_publishable_key: str = "sb_publishable_20C6aKfwLOVuVLTnaLEsxw_5BGhZJSf"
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
