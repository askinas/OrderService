from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Order & Checkout Service"
    app_env: str = "development"

    # Default targets MariaDB / MySQL via aiomysql.
    # Can be overridden with e.g. mysql+aiomysql://... or sqlite+aiosqlite:///./test.db
    database_url: str = "mysql+aiomysql://checkout_user:checkout_pass@127.0.0.1:3306/order_checkout"

    db_pool_size: int = 20
    db_max_overflow: int = 10
    db_pool_timeout: int = 5
    db_echo: bool = False

    # Flaw 2: artificial per-item product revalidation latency (ms)
    product_revalidate_delay_ms: int = 150

    # Flaw 1 & 3: small async yield between read-check and write-commit
    # simulating network/payment/service latency so TOCTOU races trigger reliably.
    voucher_check_to_write_delay_ms: int = 25
    checkout_processing_delay_ms: int = 15


@lru_cache
def get_settings() -> Settings:
    return Settings()
