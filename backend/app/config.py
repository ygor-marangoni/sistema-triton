from functools import lru_cache
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg://triton:triton_dev@localhost:5433/triton"
    secret_key: str = "development-only-change-this-secret-key"
    cors_origins: str = "http://localhost:5173"
    cookie_secure: bool = False
    app_env: str = "development"
    cookie_name: str = "triton_session"
    media_storage_directory: str = "private_uploads"
    ocr_enabled: bool = False
    ocr_tesseract_command: str = ""
    ocr_pdf_renderer_command: str = ""
    ocr_languages: str = "por+eng"
    ocr_timeout_seconds: int = Field(default=30, ge=1, le=180)

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    @model_validator(mode="after")
    def secure_runtime(self):
        if len(self.secret_key) < 32:
            raise ValueError("SECRET_KEY precisa ter ao menos 32 caracteres")
        if self.app_env.lower() not in {"development", "local", "test"}:
            known_placeholders = ("development-only", "replace-with", "change-this")
            if any(marker in self.secret_key.lower() for marker in known_placeholders) or not self.cookie_secure:
                raise ValueError("Ambiente compartilhado exige SECRET_KEY próprio e COOKIE_SECURE=true")
        return self

    @property
    def origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
