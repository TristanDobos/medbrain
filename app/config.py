from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://localhost:5432/medbrain"
    # HMAC key for patient pseudonyms. Changing it splits patients' histories.
    pseudonym_key: SecretStr | None = None


settings = Settings()
