from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    request_timeout_seconds: float = float(os.getenv("REQUEST_TIMEOUT_SECONDS", "12"))
    book_max_age_seconds: float = float(os.getenv("BOOK_MAX_AGE_SECONDS", "2"))
    chain_max_age_seconds: float = float(os.getenv("CHAIN_MAX_AGE_SECONDS", "60"))
    candle_seconds: int = int(os.getenv("CANDLE_SECONDS", "300"))
    use_kraken_websocket: bool = os.getenv("USE_KRAKEN_WEBSOCKET", "false").lower() == "true"
    book_min_coverage_ratio: float = float(os.getenv("BOOK_MIN_COVERAGE_RATIO", "1.2"))
    cross_source_deviation_pct: float = float(os.getenv("CROSS_SOURCE_DEVIATION_PCT", "0.5"))
    cross_quote_max_age_seconds: float = float(os.getenv("CROSS_QUOTE_MAX_AGE_SECONDS", "5"))
    cross_quote_max_skew_seconds: float = float(os.getenv("CROSS_QUOTE_MAX_SKEW_SECONDS", "2"))
    volatility_high_percentile: float = float(os.getenv("VOLATILITY_HIGH_PERCENTILE", "90"))
    volatility_elevated_percentile: float = float(os.getenv("VOLATILITY_ELEVATED_PERCENTILE", "75"))
    min_history_days: int = int(os.getenv("MIN_HISTORY_DAYS", "30"))
    history_db_path: str = os.getenv("HISTORY_DB_PATH", "data/risk_history.db")
    llm_provider: str = os.getenv("LLM_PROVIDER", "ollama")
    llm_base_url: str = os.getenv("LLM_BASE_URL", "http://127.0.0.1:11434")
    llm_model: str = os.getenv("LLM_MODEL", "deepseek-r1:1.5b-local")
    llm_timeout_seconds: float = float(os.getenv("LLM_TIMEOUT_SECONDS", "120"))


settings = Settings()
