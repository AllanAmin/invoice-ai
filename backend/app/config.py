"""All settings come from environment variables (.env), never from the code."""
from pydantic import Field
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str
    redis_url: str
    jwt_secret: str = Field(min_length=32)
    admin_email: str
    admin_password: str = Field(min_length=12)
    cookie_secure: bool = False
    token_minutes: int = 8 * 60
    max_failed_logins: int = 5
    login_block_seconds: int = 15 * 60
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_backup_model: str = "gemini-3.1-flash-lite"  # when the first one is busy
    gemini_embedding_model: str = "gemini-embedding-001"
    ai_parallel_requests: int = 4
    storage_dir: str = "/storage"
    max_file_mb: int = 200
    max_request_mb: int = 1000
    max_files_per_upload: int = 50


settings = Settings()
