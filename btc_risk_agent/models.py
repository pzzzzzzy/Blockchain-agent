from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, model_validator


SUPPORTED_BASE_ASSETS = ("BTC", "ETH", "SOL", "XRP", "ADA", "DOGE", "LTC", "LINK", "AVAX", "DOT")
DEFAULT_COMPARISON_PAIRS = [f"{asset}-USD" for asset in SUPPORTED_BASE_ASSETS]


class Venue(str, Enum):
    COINBASE = "coinbase"
    KRAKEN = "kraken"


class Side(str, Enum):
    BUY = "buy"
    SELL = "sell"


class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"


class RiskPreference(str, Enum):
    CONSERVATIVE = "conservative"
    BALANCED = "balanced"
    AGGRESSIVE = "aggressive"


class GateStatus(str, Enum):
    PASS = "PASS"
    DEGRADED = "DEGRADED"
    FAIL = "FAIL"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    UNKNOWN = "unknown"


class AssessmentRequest(BaseModel):
    pair: str = Field(default="BTC-USD", description="Supported base asset quoted in USD")
    side: Side
    amount: float = Field(gt=0)
    amount_unit: str = Field(default="USD", description="BTC or quote currency")
    venue: Venue
    order_type: OrderType = OrderType.MARKET
    limit_price: Optional[float] = Field(default=None, gt=0)
    max_total_cost_pct: float = Field(default=0.30, gt=0)
    trading_fee_pct: Optional[float] = Field(
        default=None,
        ge=0,
        description="Exact user fee tier. If omitted, a conservative public default is used.",
    )
    involves_onchain_transfer: bool = False
    expected_confirmation_minutes: Optional[int] = Field(default=None, gt=0)
    risk_preference: RiskPreference = RiskPreference.BALANCED

    @model_validator(mode="after")
    def validate_request(self) -> "AssessmentRequest":
        pair = self.pair.upper()
        if "-" not in pair:
            raise ValueError("pair must use BASE-QUOTE format")
        base, quote = pair.split("-", 1)
        if base not in SUPPORTED_BASE_ASSETS or quote != "USD":
            raise ValueError(f"supported pairs: {', '.join(DEFAULT_COMPARISON_PAIRS)}")
        if self.amount_unit.upper() not in {base, quote}:
            raise ValueError(f"amount_unit must be {base} or {quote}")
        if self.order_type == OrderType.LIMIT and self.limit_price is None:
            raise ValueError("limit_price is required for a limit order")
        self.pair = pair
        self.amount_unit = self.amount_unit.upper()
        return self


class BookLevel(BaseModel):
    price: float
    quantity: float


class QuoteTimestampType(str, Enum):
    EXCHANGE = "exchange"
    LOCAL_RECEIPT = "local_receipt"


class MarketQuote(BaseModel):
    price: float
    source: str
    timestamp: datetime
    timestamp_type: QuoteTimestampType
    received_at: Optional[datetime] = None


class OrderBookSnapshot(BaseModel):
    source: str
    pair: str
    bids: List[BookLevel]
    asks: List[BookLevel]
    source_time: datetime
    fetched_at: datetime
    timestamp_type: QuoteTimestampType = QuoteTimestampType.EXCHANGE

    @property
    def mid(self) -> float:
        return (self.bids[0].price + self.asks[0].price) / 2

    def to_quote(self) -> MarketQuote:
        return MarketQuote(
            price=self.mid,
            source=self.source,
            timestamp=self.source_time,
            timestamp_type=self.timestamp_type,
            received_at=self.fetched_at,
        )


class Candle(BaseModel):
    timestamp: datetime  # Opening time of the candle interval.
    open: float
    high: float
    low: float
    close: float
    volume: float


class CandleSeries(BaseModel):
    source: str
    pair: str
    interval_seconds: int
    candles: List[Candle]
    fetched_at: datetime


class ChainSnapshot(BaseModel):
    source: str
    count: int
    vsize: int
    total_fee_sats: int
    fee_histogram: List[List[float]] = Field(default_factory=list)
    fastest_fee: Optional[float] = None
    half_hour_fee: Optional[float] = None
    hour_fee: Optional[float] = None
    economy_fee: Optional[float] = None
    minimum_fee: Optional[float] = None
    projected_blocks: List[Dict[str, Any]] = Field(default_factory=list)
    recent_blocks: List[Dict[str, Any]] = Field(default_factory=list)
    fetched_at: datetime


class SourceCheck(BaseModel):
    name: str
    status: GateStatus
    detail: str
    observed: Optional[float] = None
    threshold: Optional[float] = None


class QualityResult(BaseModel):
    status: GateStatus
    confidence: float = Field(ge=0, le=1)
    checks: List[SourceCheck]


class RiskFinding(BaseModel):
    category: Literal["execution", "volatility", "settlement", "evidence"]
    level: RiskLevel
    title: str
    summary: str
    metrics: Dict[str, Any]
    threshold: str
    source: List[str]
    data_time: Optional[datetime]
    recommendations: List[str]
    resolution_conditions: List[str]
    confidence: float = Field(ge=0, le=1)


class LLMNarrative(BaseModel):
    provider: str
    model: str
    used_llm: bool
    executive_summary: str
    risk_explanations: Dict[str, str]
    action_plan: List[str]
    caveats: List[str]
    fallback_reason: Optional[str] = None


class BatchNarrative(BaseModel):
    provider: str
    model: str
    used_llm: bool
    executive_summary: str
    fallback_reason: Optional[str] = None


class RankedRisk(BaseModel):
    rank: Optional[int]
    pair: str
    risk_score: float = Field(ge=0, le=100)
    overall_level: Optional[RiskLevel] = None
    recommendation: Optional[str] = None


class AssessmentResponse(BaseModel):
    assessment_id: str
    created_at: datetime
    request: AssessmentRequest
    gate: QualityResult
    overall_level: RiskLevel
    recommendation: str
    findings: List[RiskFinding]
    llm_narrative: Optional[LLMNarrative] = None
    evidence: Dict[str, Any]
    report_markdown: str
    limitations: List[str]


class BatchAssessmentRequest(BaseModel):
    pairs: List[str] = Field(default_factory=lambda: list(DEFAULT_COMPARISON_PAIRS), min_length=2, max_length=20)
    side: Side = Side.BUY
    amount_per_pair: float = Field(default=10_000, gt=0)
    venue: Venue = Venue.KRAKEN
    order_type: OrderType = OrderType.MARKET
    limit_price: Optional[float] = Field(default=None, gt=0)
    max_total_cost_pct: float = Field(default=0.8, gt=0)
    trading_fee_pct: Optional[float] = Field(default=None, ge=0)
    involves_onchain_transfer: bool = False
    expected_confirmation_minutes: Optional[int] = Field(default=None, gt=0)
    risk_preference: RiskPreference = RiskPreference.BALANCED

    @model_validator(mode="after")
    def validate_batch(self) -> "BatchAssessmentRequest":
        normalized = []
        for pair in self.pairs:
            value = pair.upper()
            if value not in DEFAULT_COMPARISON_PAIRS:
                raise ValueError(f"unsupported comparison pair: {value}")
            if value not in normalized:
                normalized.append(value)
        if len(normalized) < 2:
            raise ValueError("at least two unique pairs are required")
        if self.order_type == OrderType.LIMIT and self.limit_price is None:
            raise ValueError("limit_price is required for a limit order")
        self.pairs = normalized
        return self


class ScoreContribution(BaseModel):
    key: Literal["execution", "volatility", "settlement", "evidence"]
    component_score: float = Field(ge=0, le=100)
    weight: float = Field(gt=0, le=1)
    contribution_points: float = Field(ge=0, le=100)
    basis: Literal["calculated", "fallback"]
    reason_code: str


class PairComparison(BaseModel):
    rank: Optional[int]
    pair: str
    risk_score: float = Field(ge=0, le=100)
    assessment: AssessmentResponse
    score_breakdown: List[ScoreContribution] = Field(default_factory=list)


class BatchAssessmentResponse(BaseModel):
    batch_id: str
    created_at: datetime
    request: BatchAssessmentRequest
    lowest_risk_pair: Optional[str]
    highest_risk_pair: Optional[str]
    comparisons: List[PairComparison]
    llm_narrative: Optional[BatchNarrative] = None
    report_markdown: str
    report_html: str
    limitations: List[str]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
