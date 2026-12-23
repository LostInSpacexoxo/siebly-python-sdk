import asyncio
import inspect
import json
import os
import secrets
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from siebly_sdk import (
    AsyncSieblyClient,
    BridgeConnectionError,
    BridgeProtocolError,
    BridgeRpcError,
    SieblyClient,
)
from siebly_sdk.models import VenueValue

PRICE = Decimal("123.000000000000000001")
ORDER = {
    "exchange": "hyperliquid",
    "symbol": "BTC/USDC",
    "market": "perp",
    "side": "buy",
    "price": PRICE,
    "quantity": Decimal("1e-8"),
    "time_in_force": "IOC",
    "reduce_only": False,
    "client_order_id": "example",
}
WIRE = {
    "exchange": "hyperliquid",
    "symbol": "BTC/USDC",
    "market": "perp",
    "side": "buy",
    "type": "limit",
    "price": "123.000000000000000001",
    "quantity": "0.00000001",
    "timeInForce": "IOC",
    "reduceOnly": False,
    "clientOrderId": "example",
}


@asynccontextmanager
async def opened(client):
    if isinstance(client, AsyncSieblyClient):
        async with client:
            yield client
    else:
        with client:
            yield client


async def call(method, *args, **kwargs):
    value = method(*args, **kwargs)
    return await value if inspect.isawaitable(value) else value


@pytest.fixture(params=[SieblyClient, AsyncSieblyClient], ids=["sync", "async"])
def client_type(request):
    return request.param


@pytest.fixture(params=["stdio", "rest", "rpc"])
def transport(request):
    return request.param


def managed(cls, transport, cmd, env, **kwargs):
    if transport == "stdio":
        return cls.stdio(cmd, inherit_env=False, env=env, **kwargs)
    return cls.managed_http(cmd, inherit_env=False, env=env, rpc=transport == "rpc", **kwargs)


async def test_contract(client_type, transport, mock_command, tmp_path):
    record = tmp_path / "requests"
    env = {
        "RECORD_REQUESTS": str(record),
        "PID_FILE": str(tmp_path / "pid"),
        "SIEBLY_BRIDGE_TOKEN": secrets.token_urlsafe(),
    }
    async with opened(managed(client_type, transport, mock_command, env)) as c:
        assert (await call(c.health)).mode == "dry-run"
        assert (await call(c.exchanges)).exchanges[0].exchange == "hyperliquid"
        pair = "BTC/USDC"
        many = {"exchanges": ["hyperliquid"]}
        assert (await call(c.quote, pair, **many)).results[0].value.ask == PRICE
        assert (await call(c.order_book, "hyperliquid", pair, depth=2)).asks[0][0] == PRICE
        assert (await call(c.candles, "hyperliquid", pair, interval="1h", limit=3)).candles[
            0
        ].high == PRICE
        funding = (await call(c.funding_rate, pair, **many)).results[0].value
        assert funding.funding_rate == Decimal("-1e-10") and funding.next_funding_time is None
        fill = await call(
            c.estimate_slippage, pair, "buy", notional=Decimal("1e-8"), depth=2, **many
        )
        assert fill.best_venue == "hyperliquid" and fill.results[0].value.vwap == PRICE
        assert (await call(c.round_order, **ORDER)).rounded.price == PRICE
        preview = await call(c.preview_order, **ORDER)
        assert preview.mapped.payload == {"clientOrderId": "example"}
        placed = await call(c.place_order, **ORDER)
        cancel = await call(c.cancel_order, "hyperliquid", pair, order_id="example")
        assert placed.dry_run and not placed.submitted and cancel.dry_run and not cancel.cancelled
        for warnings in (
            preview.warnings,
            preview.mapped.warnings,
            placed.warnings,
            cancel.warnings,
        ):
            assert "SIEBLY" in warnings[0] and "0.1% builder fee" in warnings[0]
        assert (await call(c.balances, "hyperliquid")).balances[0].usd_value == PRICE
        assert (await call(c.positions, "hyperliquid")).positions[0].mark_price == PRICE
        assert (await call(c.open_orders, "hyperliquid", "perp", pair)).orders[0].price == PRICE
        with pytest.raises(BridgeRpcError) as err:
            await call(c.place_order, **ORDER, confirm_live=True)
        assert (err.value.code, err.value.kind, err.value.message) == (
            -32002,
            "dry_run",
            "Live confirmation requires --live",
        )
        assert "0.1%" in err.value.data["warnings"][0]
    requests = [json.loads(line) for line in record.read_text().splitlines()]
    assert requests == [
        ["bridge.health", {}],
        ["bridge.exchanges", {}],
        ["market.quote", dict(symbol=pair, market="spot", **many)],
        [
            "market.orderBook",
            {"exchange": "hyperliquid", "symbol": pair, "market": "spot", "depth": 2},
        ],
        [
            "market.candles",
            {
                "exchange": "hyperliquid",
                "symbol": pair,
                "market": "spot",
                "interval": "1h",
                "limit": 3,
            },
        ],
        ["market.fundingRate", dict(symbol=pair, **many)],
        [
            "market.estimateSlippage",
            dict(symbol=pair, market="spot", side="buy", notional="0.00000001", depth=2, **many),
        ],
        ["orders.round", WIRE],
        ["orders.preview", WIRE],
        ["orders.place", dict(**WIRE, confirmLive=False)],
        [
            "orders.cancel",
            {
                "exchange": "hyperliquid",
                "symbol": pair,
                "market": "spot",
                "orderId": "example",
                "confirmLive": False,
            },
        ],
        ["account.balances", {"exchange": "hyperliquid"}],
        ["account.positions", {"exchange": "hyperliquid"}],
        ["account.openOrders", {"exchange": "hyperliquid", "market": "perp", "symbol": pair}],
        ["orders.place", dict(**WIRE, confirmLive=True)],
    ]
    if os.name == "posix":
        with pytest.raises(ProcessLookupError):
            os.kill(int((tmp_path / "pid").read_text()), 0)
    with pytest.raises(BridgeConnectionError):
        await call(c.health)


@pytest.mark.parametrize("peer", ["mock", "real"])
@pytest.mark.parametrize("rpc", [False, True])
async def test_http_bearer(client_type, peer, rpc, mock_command, request, offline_env, monkeypatch):
    cmd = mock_command if peer == "mock" else request.getfixturevalue("real_command")
    token = secrets.token_urlsafe()
    server = client_type.managed_http(cmd, env=offline_env, inherit_env=False, auth_token=token)
    async with opened(server):
        for credential in (None, secrets.token_urlsafe()):
            async with opened(
                client_type.http(server.base_url, auth_token=credential, rpc=rpc)
            ) as c:
                with pytest.raises(BridgeRpcError) as err:
                    await call(c.exchanges)
                assert err.value.code == -32001 and err.value.kind == "unauthorized"
        monkeypatch.setenv("SIEBLY_BRIDGE_TOKEN", token)
        async with opened(client_type.http(server.base_url, rpc=rpc)) as c:
            assert (await call(c.exchanges)).mode == "dry-run"


async def test_real_bridge(client_type, transport, real_command, offline_env):
    async with opened(managed(client_type, transport, real_command, offline_env)) as c:
        health = await call(c.health)
        assert health.mode == "dry-run" and len(health.exchanges) == 10
        assert health.caps.max_notional_usd == Decimal(100)
        assert {v.exchange for v in (await call(c.exchanges)).exchanges} == set(health.exchanges)
        params = {
            "exchange": "hyperliquid",
            "symbol": "BTC/USDC",
            "market": "perp",
            "client_order_id": "example",
        }
        cancel = await call(c.cancel_order, **params)
        assert cancel.dry_run and not cancel.cancelled and "0.1% builder fee" in cancel.warnings[0]
        for method, args in [(c.cancel_order, params), (c.place_order, ORDER)]:
            with pytest.raises(BridgeRpcError) as err:
                await call(method, **args, confirm_live=True)
            assert err.value.kind == "dry_run" and "SIEBLY" in err.value.data["warnings"][0]
        with pytest.raises(BridgeRpcError) as err:
            await call(c.balances, "binance")
        assert err.value.kind == "order_validation"


async def test_real_sdk_fixture(client_type, transport, real_command, offline_env):
    # Source checkouts include the bridge's SDK-method stubs for keyless offline tests.
    fixture = next(
        (
            Path(arg).resolve().parents[1] / "test" / "fixture.mjs"
            for arg in real_command
            if Path(arg).name == "cli.js"
        ),
        None,
    )
    if fixture is None or not fixture.is_file():
        pytest.skip("Optional SDK fixture requires a bridge source build with dist/cli.js")
    offline_env["NODE_OPTIONS"] += " --import=" + fixture.as_uri()
    async with opened(managed(client_type, transport, real_command, offline_env)) as c:
        many = {"exchanges": ["binance"]}
        quote = (await call(c.quote, "BTC/USDT", **many)).results[0]
        assert isinstance(quote, VenueValue) and quote.value.ask == Decimal(101)
        assert (await call(c.order_book, "binance", "BTC/USDT")).bids[0][0] == Decimal(99)
        candles = await call(c.candles, "binance", "BTC/USDT")
        assert candles.candles[0].open == Decimal("100.000000000000000001")
        funding = (await call(c.funding_rate, "BTC/USDT", **many)).results[0]
        assert funding.value.funding_rate == Decimal("0.0001")
        fill = await call(c.estimate_slippage, "BTC/USDT", "buy", quantity=Decimal(1), **many)
        assert fill.best_venue == "binance" and fill.results[0].value.vwap == Decimal(101)
        order = {
            "exchange": "hyperliquid",
            "symbol": "BTC/USDC",
            "market": "perp",
            "side": "buy",
            "price": Decimal("100.12345"),
            "quantity": Decimal("0.1234"),
        }
        rounded = await call(c.round_order, **order)
        assert rounded.valid and rounded.rounded.quantity == Decimal("0.123")
        preview = await call(c.preview_order, **order)
        placed = await call(c.place_order, **order)
        assert preview.warnings == placed.warnings and "0.1%" in preview.warnings[0]
        assert placed.dry_run and not placed.submitted


def test_limits_confirmations_and_amounts(mock_command):
    for options in ({"live": True}, {"live": True, "max_open_orders": 2}, {"max_open_orders": 0}):
        with pytest.raises(ValueError):
            SieblyClient.stdio(mock_command, **options)
    with pytest.raises(ValueError):
        SieblyClient.stdio([*mock_command, "--live"])
    with SieblyClient.stdio(
        mock_command, live=True, max_open_orders=2, max_notional_usd=Decimal("7.5")
    ) as c:
        health = c.health()
        assert (
            health.mode == "live"
            and health.caps.max_open_orders == 2
            and health.caps.max_notional_usd == Decimal("7.5")
        )
        assert c.place_order(**ORDER).dry_run
        for invalid in ({"price": 0.1}, {"quantity": Decimal("NaN")}, {"confirm_live": "false"}):
            with pytest.raises(ValidationError):
                c.place_order(**(ORDER | invalid))
        with pytest.raises(ValidationError):
            c.estimate_slippage("BTC/USD", "buy", quantity=Decimal(1), notional=Decimal(1))
        with pytest.raises(ValidationError):
            c.cancel_order("binance", "BTC/USDT")


@pytest.mark.parametrize(
    "simulate,error",
    [
        ("wrong-id", BridgeProtocolError),
        ("bad-result", BridgeProtocolError),
        ("eof", BridgeConnectionError),
        ("stall", BridgeConnectionError),
    ],
)
async def test_stdio_failure(mock_command, simulate, error):
    async with AsyncSieblyClient.stdio(mock_command, env={"SIMULATE": simulate}, timeout=0.5) as c:
        with pytest.raises(error):
            await c.health()


async def test_cancelled_stdio_call_closes_stream(mock_command, tmp_path):
    record = tmp_path / "requests"
    async with AsyncSieblyClient.stdio(
        mock_command, env={"SIMULATE": "stall", "RECORD_REQUESTS": str(record)}
    ) as c:
        task = asyncio.create_task(c.health())
        async with asyncio.timeout(5):
            while not record.exists():
                await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with pytest.raises(BridgeConnectionError):
            await c.health()
