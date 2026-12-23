"""Opt-in public exchange probe. Start four keyless, dry-run bridge processes."""

import asyncio
import json
import os
import shlex
import sys
from collections.abc import Awaitable, Callable
from decimal import Decimal
from typing import get_args

from siebly_sdk import AsyncSieblyClient, SieblyClient, SieblyError
from siebly_sdk.models import (
    Across,
    Exchange,
    Model,
    PlacedOrder,
    RoundedOrder,
    VenueError,
    VenueValue,
)


class ProbeError(Exception):
    """An operation returned a result that failed the public probe."""


async def resolve[T](value: T | Awaitable[T]) -> T:
    if isinstance(value, Awaitable):
        return await value
    return value


async def exercise(client: SieblyClient | AsyncSieblyClient, label: str) -> int:
    venues = await resolve(client.exchanges())
    if venues.mode != "dry-run" or {v.exchange for v in venues.exchanges} != set(
        get_args(Exchange.__value__)
    ):
        raise RuntimeError("Expected a dry-run bridge with all ten exchanges enabled")
    failures = 0
    for venue in venues.exchanges:
        failures += await exercise_venue(client, label, venue.exchange)
    return failures


async def exercise_venue(
    client: SieblyClient | AsyncSieblyClient, label: str, exchange: Exchange
) -> int:
    failures = 0
    currency = {"coinbase": "USD", "kraken": "USD", "hyperliquid": "USDC"}.get(exchange, "USDT")
    symbol = f"BTC/{currency}"
    perp_symbol = "BTC/USDC" if exchange == "coinbase" else symbol

    async def probe[T: Model](operation: str, run: Callable[[], T | Awaitable[T]]) -> T | None:
        nonlocal failures
        try:
            result = await resolve(run())
            if isinstance(result, Across):
                if len(result.results) != 1 or result.results[0].exchange != exchange:
                    raise ProbeError("Missing or unexpected venue result")
                if isinstance(result.results[0], VenueError):
                    raise ProbeError(result.results[0].error)
            if isinstance(result, RoundedOrder) and not result.valid:
                raise ProbeError("Order exceeds dry-run limits")
            if isinstance(result, PlacedOrder) and (result.submitted or not result.dry_run):
                raise ProbeError("Expected dry-run placement")
            print(
                json.dumps(
                    {
                        "client": label,
                        "exchange": exchange,
                        "operation": operation,
                        "status": "ok",
                    }
                ),
                flush=True,
            )
            return result
        except (SieblyError, ValueError, ProbeError) as exc:
            failures += 1
            print(
                json.dumps(
                    {
                        "client": label,
                        "exchange": exchange,
                        "operation": operation,
                        "error": str(exc),
                    }
                ),
                file=sys.stderr,
                flush=True,
            )
            return None

    top = await probe("quote", lambda: client.quote(symbol, exchanges=[exchange]))
    book = await probe("order_book", lambda: client.order_book(exchange, symbol, depth=5))
    await probe("candles", lambda: client.candles(exchange, symbol, limit=3))
    await probe("funding_rate", lambda: client.funding_rate(perp_symbol, exchanges=[exchange]))
    await probe(
        "estimate_slippage",
        lambda: client.estimate_slippage(symbol, "buy", notional=Decimal(50), exchanges=[exchange]),
    )
    # Keep exercising the dry-run order contract even if the public book failed.
    price = Decimal(100000)
    if book and book.asks:
        price = book.asks[0][0]
    elif top and isinstance(top.results[0], VenueValue) and top.results[0].value.ask:
        price = top.results[0].value.ask
    quantity = (Decimal(50) / price).quantize(Decimal("0.000000000001"))
    await probe("round_order", lambda: client.round_order(exchange, symbol, "buy", price, quantity))
    await probe(
        "preview_order", lambda: client.preview_order(exchange, symbol, "buy", price, quantity)
    )
    await probe("place_order", lambda: client.place_order(exchange, symbol, "buy", price, quantity))
    return failures


async def main() -> int:
    command = shlex.split(os.environ.get("SIEBLY_BRIDGE_CMD", "siebly-sdk-bridge"))
    env = {"PATH": os.environ["PATH"]}
    failures = 0
    for transport in ("stdio", "http"):
        sync = SieblyClient.stdio if transport == "stdio" else SieblyClient.managed_http
        with sync(command, inherit_env=False, env=env, timeout=90) as client:
            failures += await exercise(client, f"sync/{transport}")
        asynchronous = (
            AsyncSieblyClient.stdio if transport == "stdio" else AsyncSieblyClient.managed_http
        )
        async with asynchronous(command, inherit_env=False, env=env, timeout=90) as async_client:
            failures += await exercise(async_client, f"async/{transport}")
    print(f"{failures} failed operations", flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
