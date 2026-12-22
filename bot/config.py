from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
import re
from pathlib import Path
from decimal import Decimal
from pydantic import Field, PositiveInt, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", hide_input_in_errors=True
    )
    bot_token: SecretStr = Field(min_length=1)
    admin_id: PositiveInt
    venice_api_key: SecretStr = Field(min_length=1)
    cryptopay_token: SecretStr = Field(min_length=1)
    price_usd: Decimal = Field(default=Decimal("1.00"), gt=0, decimal_places=2)
    daily_preview_cap: int = Field(default=20, ge=0)
    api_concurrency: PositiveInt = 2
    blur_radius: float = Field(default=5, ge=0)
    preview_ttl: PositiveInt = 120
    preview_timeout: PositiveInt = 2700
    file_ttl: PositiveInt = 172800
    db_path: Path = Path("data/bot.sqlite")
    storage_dir: Path = Path("storage")
    watermark: str = "PhotoForge"
    cryptopay_use_fiat: bool = False
    accepted_assets: str = "TON,USDT,TRX,LTC,BTC"
    tz: str = "UTC"

    @field_validator("accepted_assets")
    @classmethod
    def validate_assets(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Z]+(?:,[A-Z]+)*", value):
            raise ValueError("Expected comma-separated uppercase asset codes")
        return value

    @field_validator("tz")
    @classmethod
    def validate_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("Unknown time zone") from exc
        return value
