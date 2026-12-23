"""Python representations of the bridge v0.1.0 wire contract."""

import re
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    PlainSerializer,
    model_validator,
)
from pydantic.alias_generators import to_camel

type Exchange = Literal[
    "gateio",
    "kucoin",
    "coinbase",
    "kraken",
    "htx",
    "hyperliquid",
    "binance",
    "bybit",
    "okx",
    "bitget",
]
type Market = Literal["spot", "perp"]
type Side = Literal["buy", "sell"]
type Interval = Literal["1m", "5m", "15m", "1h", "4h", "1d"]
type TimeInForce = Literal["GTC", "IOC", "FOK", "POST_ONLY"]
type Mode = Literal["dry-run", "live"]
type Symbol = Annotated[
    str, Field(max_length=80, pattern=r"^[A-Za-z0-9]+/[A-Za-z0-9]+(:[A-Za-z0-9]+)?$")
]
type OrderId = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,128}$")]
type Depth = Annotated[int, Field(ge=1, le=100)]
type Venues = Annotated[list[Exchange], Field(min_length=1, max_length=10)]


def _decimal(value: object) -> Decimal:
    if isinstance(value, Decimal) and value.is_finite():
        return value
    if isinstance(value, str) and re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", value):
        try:
            return Decimal(value)
        except InvalidOperation:
            pass
    raise ValueError("Expected a finite Decimal or a decimal string")


def _amount(value: Decimal) -> Decimal:
    # Bound fixed-point conversion before expanding an exponent.
    if value <= 0 or not -78 <= value.adjusted() < 80:
        raise ValueError("Expected a positive amount fitting an 80-character decimal string")
    if len(format(value, "f")) > 80:
        raise ValueError("Amount exceeds 80 characters")
    return value


type Number = Annotated[Decimal, BeforeValidator(_decimal)]
type Amount = Annotated[
    Number, AfterValidator(_amount), PlainSerializer(lambda v: format(v, "f"), return_type=str)
]


class Model(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, extra="forbid", strict=True
    )


class EmptyRequest(Model):
    pass


class FundingRequest(Model):
    symbol: Symbol
    exchanges: Venues | None = None
    market: Literal["perp"] | None = None


class QuoteRequest(Model):
    symbol: Symbol
    market: Market = "spot"
    exchanges: Venues | None = None


class Instrument(Model):
    exchange: Exchange
    symbol: Symbol
    market: Market


class InstrumentRequest(Instrument):
    market: Market = "spot"


class OrderBookRequest(InstrumentRequest):
    depth: Depth | None = None


class CandlesRequest(InstrumentRequest):
    interval: Interval = "1m"
    limit: Annotated[int, Field(ge=1, le=500)] | None = None


class SlippageRequest(QuoteRequest):
    side: Side
    quantity: Amount | None = None
    notional: Amount | None = None
    depth: Depth | None = None

    @model_validator(mode="after")
    def check_size(self) -> Self:
        if (self.quantity is None) == (self.notional is None):
            raise ValueError("Supply exactly one of quantity and notional")
        return self


class OrderRequest(InstrumentRequest):
    side: Side
    price: Amount
    quantity: Amount
    type: Literal["limit"] = "limit"
    time_in_force: TimeInForce | None = None
    reduce_only: bool | None = None
    client_order_id: OrderId | None = None


class PlaceRequest(OrderRequest):
    confirm_live: bool = False


class CancelRequest(InstrumentRequest):
    order_id: OrderId | None = None
    client_order_id: OrderId | None = None
    confirm_live: bool = False

    @model_validator(mode="after")
    def check_id(self) -> Self:
        if (self.order_id is None) == (self.client_order_id is None):
            raise ValueError("Supply exactly one of order_id and client_order_id")
        return self


class AccountRequest(Model):
    exchange: Exchange


class OpenOrdersRequest(AccountRequest):
    market: Market | None = None
    symbol: Symbol | None = None


class Caps(Model):
    max_notional_usd: Number
    max_open_orders: int


class Health(Model):
    ok: Literal[True]
    mode: Mode
    version: str
    exchanges: list[Exchange]
    caps: Caps


class Venue(Model):
    exchange: Exchange
    markets: list[Market]
    env: list[str]


class Exchanges(Model):
    mode: Mode
    caps: Caps
    exchanges: list[Venue]


class VenueValue[T](Model):
    exchange: Exchange
    value: T


class VenueError(Model):
    exchange: Exchange
    error: str


class Across[T](Model):
    results: list[VenueValue[T] | VenueError]


class Quote(Model):
    symbol: str
    market: Market
    instrument: str
    bid: Number | None
    ask: Number | None
    last: Number | None
    spread_bps: Number | None


class FundingRate(Model):
    exchange: Exchange
    symbol: str
    mark_price: Number | None
    index_price: Number | None
    funding_rate: Number | None
    predicted_funding_rate: Number | None
    next_funding_time: int | None


class FillEstimate(Model):
    best_bid: Number | None
    best_ask: Number | None
    mid_price: Number | None
    spread_bps: Number | None
    vwap: Number | None
    worst_price: Number | None
    slippage_vs_best_bps: Number | None
    slippage_vs_mid_bps: Number | None
    filled_base: Number
    filled_quote: Number
    unfilled_base: Number | None
    unfilled_quote: Number | None
    levels_consumed: int
    fully_filled: bool


class Slippage(Across[FillEstimate]):
    best_venue: Exchange | None


type Level = Annotated[tuple[Number, Number], Field(strict=False)]


class OrderBook(Instrument):
    instrument: str
    bids: list[Level]
    asks: list[Level]
    midpoint: Number | None
    spread_bps: Number | None


class Candle(Model):
    open_time: int
    close_time: int
    open: Number
    high: Number
    low: Number
    close: Number
    volume: Number
    quote_volume: Number | None


class Candles(Instrument):
    exchange_symbol: str
    interval: Interval
    candles: list[Candle]


class Pair(Model):
    base: str
    quote: str
    market: Market


class TickBand(Model):
    above: Number
    tick: Number


class InstrumentRules(Model):
    exchange: Exchange
    market: Market
    symbol: Pair
    exchange_symbol: str
    tick_size: Number
    step_size: Number
    min_notional: Number | None = None
    min_quantity: Number | None = None
    min_notional_usd: Number | None = None
    contract_size: Number | None = None
    price_decimals: int
    quantity_decimals: int
    tick_bands: list[TickBand] | None = None


class Risk(Caps):
    reference_price: Number
    notional_usd: Number
    within_cap: bool


class RoundedOrder(Model):
    rules: InstrumentRules
    rounded: OrderRequest
    valid: bool
    risk: Risk


class MappedOrder(Model):
    exchange: Exchange
    market: Market
    sdk_package: str
    client_class: str
    method: str
    payload: dict[str, JsonValue]
    warnings: list[str]


class OrderPreview(RoundedOrder):
    mapped: MappedOrder
    warnings: list[str]


class PlacedOrder(OrderPreview):
    dry_run: bool
    submitted: bool
    order_id: str | None = None
    open_orders: int | None = None


class CancelledOrder(Instrument):
    dry_run: bool
    cancelled: bool
    order_id: str | None = None
    client_order_id: str | None = None
    warnings: list[str]


class Balance(Model):
    exchange: Exchange
    asset: str
    free: Number
    locked: Number
    total: Number
    usd_value: Number | None


class Balances(Model):
    balances: list[Balance]


class Position(Model):
    exchange: Exchange
    symbol: str | None
    exchange_symbol: str
    base: str
    side: Literal["long", "short"]
    contracts: Number
    base_size: Number
    entry_price: Number | None
    mark_price: Number
    notional_usd: Number
    unrealized_pnl_usd: Number | None
    leverage: Number | None
    liquidation_price: Number | None
    mode: str | None = None


class Positions(Model):
    positions: list[Position]


class OpenOrder(Model):
    exchange: Exchange
    market: Market
    symbol: str | None
    exchange_symbol: str
    order_id: str
    client_order_id: str | None
    side: Side
    type: str
    price: Number | None
    quantity: Number
    filled: Number
    remaining: Number
    quantity_unit: Literal["base", "quote", "contracts"]
    reduce_only: bool
    created_at: str | None
    margin_mode: Literal["isolated", "cross"] | None = None


class OpenOrders(Model):
    orders: list[OpenOrder]
