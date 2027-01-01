from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://localhost:5432/medbrain"
    # HMAC key for patient pseudonyms. Changing it splits patients' histories.
    pseudonym_key: SecretStr | None = None
    # Patient facts are sent here. Keep it local.
    ollama_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:8b"
    ollama_timeout: float = 180


settings = Settings()
