"""Public client factories and the typed bridge operations."""

from collections.abc import Callable, Coroutine, Mapping, Sequence
from contextlib import ExitStack
from decimal import Decimal
from functools import wraps
from threading import RLock
from types import TracebackType
from typing import Any, Concatenate, Literal, Self

import httpx
from anyio.from_thread import BlockingPortal, start_blocking_portal
from pydantic import ValidationError

from . import models as m
from ._transport import Transport, command
from .errors import BridgeConnectionError, BridgeProtocolError


class _Factory:
    def __init__(self, transport: Transport) -> None:
        self._transport = transport

    @classmethod
    def stdio(
        cls,
        bridge_command: Sequence[str] | None = None,
        *,
        env: Mapping[str, str] | None = None,
        inherit_env: bool = True,
        live: bool = False,
        max_notional_usd: Decimal | None = None,
        max_open_orders: int | None = None,
        timeout: float = 30,
    ) -> Self:
        """Spawn a managed NDJSON bridge on first use or context entry."""
        argv = command(bridge_command, "stdio", live, max_notional_usd, max_open_orders)
        return cls(
            Transport(http=False, argv=argv, env=env, inherit_env=inherit_env, timeout=timeout)
        )

    @classmethod
    def http(
        cls,
        base_url: str = "http://127.0.0.1:8765",
        *,
        auth_token: str | None = None,
        rpc: bool = False,
        timeout: float = 30,
    ) -> Self:
        """Connect to a running bridge. Select its /rpc endpoint with rpc=True."""
        url = httpx.URL(base_url)
        if (
            url.scheme not in ("http", "https")
            or not url.host
            or url.userinfo
            or url.query
            or url.fragment
        ):
            raise ValueError(
                "Expected an HTTP(S) bridge URL without credentials, query or fragment"
            )
        return cls(
            Transport(http=True, base_url=base_url, rpc=rpc, auth_token=auth_token, timeout=timeout)
        )

    @classmethod
    def managed_http(
        cls,
        bridge_command: Sequence[str] | None = None,
        *,
        env: Mapping[str, str] | None = None,
        inherit_env: bool = True,
        live: bool = False,
        max_notional_usd: Decimal | None = None,
        max_open_orders: int | None = None,
        auth_token: str | None = None,
        rpc: bool = False,
        timeout: float = 30,
    ) -> Self:
        """Spawn an HTTP bridge on an OS-selected loopback port and own its lifetime."""
        argv = command(bridge_command, "http", live, max_notional_usd, max_open_orders)
        return cls(
            Transport(
                http=True,
                argv=argv,
                env=env,
                inherit_env=inherit_env,
                auth_token=auth_token,
                rpc=rpc,
                timeout=timeout,
            )
        )

    @property
    def base_url(self) -> str | None:
        """Bound URL after HTTP startup, or None for stdio."""
        return self._transport.base_url


class AsyncSieblyClient(_Factory):
    """Asyncio client. Use an async context manager or await aclose() after use."""

    async def __aenter__(self) -> Self:
        await self._transport.open()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._transport.close()

    async def _call[T: m.Model](self, method: str, request: m.Model, result: type[T]) -> T:
        raw = await self._transport.call(
            method, request.model_dump(mode="json", by_alias=True, exclude_none=True)
        )
        try:
            return result.model_validate(raw, by_alias=True, by_name=False)
        except ValidationError:
            raise BridgeProtocolError(f"Result does not match the {method} contract") from None

    async def health(self) -> m.Health:
        return await self._call("bridge.health", m.EmptyRequest(), m.Health)

    async def exchanges(self) -> m.Exchanges:
        return await self._call("bridge.exchanges", m.EmptyRequest(), m.Exchanges)

    async def quote(
        self, symbol: str, market: m.Market = "spot", exchanges: list[m.Exchange] | None = None
    ) -> m.Across[m.Quote]:
        return await self._call(
            "market.quote",
            m.QuoteRequest(symbol=symbol, market=market, exchanges=exchanges),
            m.Across[m.Quote],
        )

    async def order_book(
        self, exchange: m.Exchange, symbol: str, market: m.Market = "spot", depth: int | None = None
    ) -> m.OrderBook:
        return await self._call(
            "market.orderBook",
            m.OrderBookRequest(exchange=exchange, symbol=symbol, market=market, depth=depth),
            m.OrderBook,
        )

    async def candles(
        self,
        exchange: m.Exchange,
        symbol: str,
        market: m.Market = "spot",
        interval: m.Interval = "1m",
        limit: int | None = None,
    ) -> m.Candles:
        return await self._call(
            "market.candles",
            m.CandlesRequest(
                exchange=exchange, symbol=symbol, market=market, interval=interval, limit=limit
            ),
            m.Candles,
        )

    async def funding_rate(
        self, symbol: str, exchanges: list[m.Exchange] | None = None
    ) -> m.Across[m.FundingRate]:
        return await self._call(
            "market.fundingRate",
            m.FundingRequest(symbol=symbol, exchanges=exchanges),
            m.Across[m.FundingRate],
        )

    async def estimate_slippage(
        self,
        symbol: str,
        side: m.Side,
        market: m.Market = "spot",
        quantity: Decimal | None = None,
        notional: Decimal | None = None,
        exchanges: list[m.Exchange] | None = None,
        depth: int | None = None,
    ) -> m.Slippage:
        return await self._call(
            "market.estimateSlippage",
            m.SlippageRequest(
                symbol=symbol,
                side=side,
                market=market,
                quantity=quantity,
                notional=notional,
                exchanges=exchanges,
                depth=depth,
            ),
            m.Slippage,
        )

    async def round_order(
        self,
        exchange: m.Exchange,
        symbol: str,
        side: m.Side,
        price: Decimal,
        quantity: Decimal,
        market: m.Market = "spot",
        *,
        type: Literal["limit"] = "limit",
        time_in_force: m.TimeInForce | None = None,
        reduce_only: bool | None = None,
        client_order_id: str | None = None,
    ) -> m.RoundedOrder:
        return await self._call(
            "orders.round",
            m.OrderRequest(
                exchange=exchange,
                symbol=symbol,
                side=side,
                price=price,
                quantity=quantity,
                market=market,
                type=type,
                time_in_force=time_in_force,
                reduce_only=reduce_only,
                client_order_id=client_order_id,
            ),
            m.RoundedOrder,
        )

    async def preview_order(
        self,
        exchange: m.Exchange,
        symbol: str,
        side: m.Side,
        price: Decimal,
        quantity: Decimal,
        market: m.Market = "spot",
        *,
        type: Literal["limit"] = "limit",
        time_in_force: m.TimeInForce | None = None,
        reduce_only: bool | None = None,
        client_order_id: str | None = None,
    ) -> m.OrderPreview:
        return await self._call(
            "orders.preview",
            m.OrderRequest(
                exchange=exchange,
                symbol=symbol,
                side=side,
                price=price,
                quantity=quantity,
                market=market,
                type=type,
                time_in_force=time_in_force,
                reduce_only=reduce_only,
                client_order_id=client_order_id,
            ),
            m.OrderPreview,
        )

    async def place_order(
        self,
        exchange: m.Exchange,
        symbol: str,
        side: m.Side,
        price: Decimal,
        quantity: Decimal,
        market: m.Market = "spot",
        *,
        type: Literal["limit"] = "limit",
        time_in_force: m.TimeInForce | None = None,
        reduce_only: bool | None = None,
        client_order_id: str | None = None,
        confirm_live: bool = False,
    ) -> m.PlacedOrder:
        return await self._call(
            "orders.place",
            m.PlaceRequest(
                exchange=exchange,
                symbol=symbol,
                side=side,
                price=price,
                quantity=quantity,
                market=market,
                type=type,
                time_in_force=time_in_force,
                reduce_only=reduce_only,
                client_order_id=client_order_id,
                confirm_live=confirm_live,
            ),
            m.PlacedOrder,
        )

    async def cancel_order(
        self,
        exchange: m.Exchange,
        symbol: str,
        market: m.Market = "spot",
        *,
        order_id: str | None = None,
        client_order_id: str | None = None,
        confirm_live: bool = False,
    ) -> m.CancelledOrder:
        return await self._call(
            "orders.cancel",
            m.CancelRequest(
                exchange=exchange,
                symbol=symbol,
                market=market,
                order_id=order_id,
                client_order_id=client_order_id,
                confirm_live=confirm_live,
            ),
            m.CancelledOrder,
        )

    async def balances(self, exchange: m.Exchange) -> m.Balances:
        return await self._call("account.balances", m.AccountRequest(exchange=exchange), m.Balances)

    async def positions(self, exchange: m.Exchange) -> m.Positions:
        return await self._call(
            "account.positions", m.AccountRequest(exchange=exchange), m.Positions
        )

    async def open_orders(
        self, exchange: m.Exchange, market: m.Market | None = None, symbol: str | None = None
    ) -> m.OpenOrders:
        return await self._call(
            "account.openOrders",
            m.OpenOrdersRequest(exchange=exchange, market=market, symbol=symbol),
            m.OpenOrders,
        )


def _sync[**P, T](
    method: Callable[Concatenate[AsyncSieblyClient, P], Coroutine[Any, Any, T]],
) -> Callable[Concatenate["SieblyClient", P], T]:
    """Keep the async operation's parameters and result type on the blocking facade."""

    @wraps(method)
    def call(self: "SieblyClient", /, *args: P.args, **kwargs: P.kwargs) -> T:
        async def invoke() -> T:
            return await method(self._client, *args, **kwargs)

        with self._lock:
            return self._get_portal().call(invoke)

    return call


class SieblyClient(_Factory):
    """Blocking client backed by one owned asyncio loop. Close it after use."""

    def __init__(self, transport: Transport) -> None:
        super().__init__(transport)
        self._client = AsyncSieblyClient(transport)
        self._stack = ExitStack()
        self._portal: BlockingPortal | None = None
        self._lock = RLock()
        self._closed = False

    def _get_portal(self) -> BlockingPortal:
        if self._closed:
            raise BridgeConnectionError("Client is closed")
        if self._portal is None:
            self._portal = self._stack.enter_context(start_blocking_portal())
        return self._portal

    def __enter__(self) -> Self:
        with self._lock:
            try:
                self._get_portal().call(self._transport.open)
            except BaseException:
                self.close()
                raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            try:
                if self._portal is not None:
                    self._portal.call(self._client.aclose)
            finally:
                self._stack.close()
                self._portal = None

    health = _sync(AsyncSieblyClient.health)
    exchanges = _sync(AsyncSieblyClient.exchanges)
    quote = _sync(AsyncSieblyClient.quote)
    order_book = _sync(AsyncSieblyClient.order_book)
    candles = _sync(AsyncSieblyClient.candles)
    funding_rate = _sync(AsyncSieblyClient.funding_rate)
    estimate_slippage = _sync(AsyncSieblyClient.estimate_slippage)
    round_order = _sync(AsyncSieblyClient.round_order)
    preview_order = _sync(AsyncSieblyClient.preview_order)
    place_order = _sync(AsyncSieblyClient.place_order)
    cancel_order = _sync(AsyncSieblyClient.cancel_order)
    balances = _sync(AsyncSieblyClient.balances)
    positions = _sync(AsyncSieblyClient.positions)
    open_orders = _sync(AsyncSieblyClient.open_orders)
