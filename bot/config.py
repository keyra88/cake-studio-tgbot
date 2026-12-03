"""Application settings loaded from environment / .env file."""

from typing import Any

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_EXAMPLE_BOT_TOKEN = "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENV: str = "development"

    BOT_TOKEN: SecretStr
    ADMIN_IDS: list[int] = []
    SUPER_ADMIN_IDS: list[int] = []

    DB_HOST: str = "localhost"
    DB_PORT: int = 5432
    DB_USER: str
    DB_PASS: SecretStr
    DB_NAME: str = "cake_studio"

    REDIS_URL: SecretStr = SecretStr("redis://localhost:6379/0")
    TIMEZONE: str = "Europe/Moscow"

    STUDIO_NAME: str = "Кондитерская студия «ЛЕТИ»"
    STUDIO_ADDRESS: str = "г. Санкт-Петербург, Арцеуловская аллея 19"
    STUDIO_MAP_URL: str = "https://yandex.ru/maps/-/CHr4aNPe"
    STUDIO_PHONE: str = "+7 (921) 309-28-56"
    MANAGER_HANDLE: str = "@manager_mashulialeti"
    WORKING_HOURS_TEXT: str = (
        "Пн–Пт 09:00–13:00, Сб-Вс 10:00–14:00 "
        "(время работы в выходные и праздничные дни может отличаться)"
    )
    CANCEL_WINDOW_HOURS: int = 2
    RESERVATION_TTL_MINUTES: int = 5

    def model_post_init(self, __context: Any) -> None:
        if self.ENV.lower() == "production":
            if self.BOT_TOKEN.get_secret_value() == _EXAMPLE_BOT_TOKEN:
                raise ValueError("BOT_TOKEN must not use the .env.example placeholder in production")
            if self.DB_PASS.get_secret_value() == "postgres":
                raise ValueError("DB_PASS must not be 'postgres' in production")

    @property
    def database_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.DB_USER}:{self.DB_PASS.get_secret_value()}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )


settings = Settings()
