from pydantic import model_validator
from pydantic_settings import BaseSettings

INSECURE_SECRET_KEY = "dev-secret-key-change-in-production"


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///../../data/trailguard.db"
    SECRET_KEY: str = INSECURE_SECRET_KEY
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30
    CORS_ORIGINS: str = "http://localhost:3000"
    LLM_PROVIDER: str = ""
    LLM_API_KEY: str = ""
    DEMO_MODE: bool = True
    UPLOAD_MAX_SIZE_MB: int = 50
    STRUCTURING_THRESHOLD: float = 10000.0
    STRUCTURING_WINDOW_HOURS: int = 24

    model_config = {"env_file": ".env", "case_sensitive": False}

    @model_validator(mode="after")
    def validate_secret_key(self):
        if self.SECRET_KEY == INSECURE_SECRET_KEY and not self.DEMO_MODE:
            raise ValueError(
                "SECRET_KEY must be set to a strong secret when DEMO_MODE is disabled"
            )
        return self


settings = Settings()
