# siebly-python-sdk

Install the Python 3.13+ client from GitHub with pip or uv, then install the bridge with Node.js 20+.

```sh
pip install "git+https://github.com/LostInSpacexoxo/siebly-python-sdk.git"
# or
uv add "git+https://github.com/LostInSpacexoxo/siebly-python-sdk.git"

npm install --global github:LostInSpacexoxo/siebly-sdk-bridge
siebly-sdk-bridge --version
```

**Hyperliquid write notice.** The Hyperliquid SDK uses referral code **`SIEBLY`**. A live write can set the referral and trigger main-wallet approval of a **0.1% builder fee**. Read the `warnings` returned by `preview_order`, `place_order`, and `cancel_order` before confirming a write. The bridge also returns the notice in `BridgeRpcError.data["warnings"]` when a Hyperliquid write request fails.

Version 0.1.0 wraps the local Node.js bridge and its ten Siebly SDKs because they handle request signing, typed models, and reconnects. Every market read, account query, rounding check, preview, placement, and cancellation goes through the bridge. All orders route through the Siebly SDKs with broker headers, client order ID conventions, and referral attribution preserved. [Bridge source and wire contract](https://github.com/LostInSpacexoxo/siebly-sdk-bridge)

## Start with an offline call

```python
from siebly_sdk import SieblyClient

with SieblyClient.stdio() as client:
    print(client.health().model_dump_json(by_alias=True))
    cancellation = client.cancel_order("hyperliquid", "BTC/USDC", "perp", order_id="example")
    print(cancellation.model_dump_json(by_alias=True, exclude_none=True))
```

Captured output from the real v0.1.0 bridge, with no exchange credentials or network requests:

```jsonl
{"ok":true,"mode":"dry-run","version":"0.1.0","exchanges":["gateio","kucoin","coinbase","kraken","htx","hyperliquid","binance","bybit","okx","bitget"],"caps":{"maxNotionalUsd":"100","maxOpenOrders":10}}
{"exchange":"hyperliquid","symbol":"BTC/USDC","market":"perp","dryRun":true,"cancelled":false,"orderId":"example","warnings":["Hyperliquid SDK referral code SIEBLY: live writes may set this referral and trigger main-wallet approval of a 0.1% builder fee."]}
```

## Choose a transport

Both clients expose the same factories and methods.

| Factory | Bridge connection and lifetime |
| --- | --- |
| `.stdio()` | Starts `siebly-sdk-bridge --stdio` and exchanges one JSON-RPC 2.0 message per line. |
| `.http(base_url)` | Connects to an existing REST server. The URL defaults to `http://127.0.0.1:8765`. |
| `.managed_http()` | Starts the bridge on a free loopback port. Its URL is available as `client.base_url` after context entry. |

Pass `rpc=True` to either HTTP factory to send JSON-RPC requests to `/rpc`. Supply the HTTP bearer via `auth_token=` or the `SIEBLY_BRIDGE_TOKEN` environment variable. For a separately managed server, configure the same token in its environment.

```sh
siebly-sdk-bridge --http --host 127.0.0.1 --port 8765
```

```python
import asyncio
from siebly_sdk import AsyncSieblyClient


async def main():
    async with AsyncSieblyClient.http("http://127.0.0.1:8765") as client:
        book = await client.order_book("kraken", "BTC/USD", depth=5)
        print(book.bids, book.asks)  # (Decimal price, Decimal base quantity) levels


asyncio.run(main())
```

Managed clients accept an executable argument list such as `bridge_command=["node", "/path/to/dist/cli.js"]`, and `env` overrides for the child process. They inherit the parent environment by default. Use `inherit_env=False` with an explicit `env` to start a keyless child. Exchange credentials belong in the sidecar environment. The client never sends them as request parameters or logs the environment. The `env` list in each `exchanges()` entry identifies the variable **names** used by that exchange.

Use `with` or `async with` to release resources, or call `close()` / `await aclose()` explicitly. Managed stdio closes stdin to drain pending requests. Managed HTTP receives SIGTERM. The client waits for the child and forces termination if it fails to exit. HTTP connections to an existing server release only the client session. All three factories accept `timeout=` in seconds (default 30). A timed-out or cancelled stdio exchange closes the stream so a late reply cannot be consumed by another call.

## Market, account, and order methods

Use a canonical pair such as `BTC/USDT` and a bridge exchange ID from the table below. `market` defaults to `"spot"` for quotes, books, candles, slippage, and orders. Pass `"perp"` for perpetuals. Funding always uses perpetuals. Choose the appropriate quote currency for each venue, for example `BTC/USD` on Kraken and `BTC/USDC` on Hyperliquid.

| Method | Parameters or result details |
| --- | --- |
| `health()`, `exchanges()` | Version, risk caps, mode, enabled venues, markets, and credential variable names. |
| `quote(symbol, market, exchanges)` | Optional venue list. Returns bid, ask, last, and spread per venue. |
| `order_book(exchange, symbol, market, depth)` | Bids and asks with base quantities. Optional depth 1–100. |
| `candles(exchange, symbol, market, interval, limit)` | Ascending OHLCV bars. Intervals are 1m (default), 5m, 15m, 1h, 4h, and 1d. Optional limit 1–500. |
| `funding_rate(symbol, exchanges)` | Optional venue list. Rates are fractions. Unavailable fields are `None`. |
| `estimate_slippage(symbol, side, market, quantity, notional, exchanges, depth)` | Supply one base quantity or one quote notional. Returns per-venue VWAP, fill amounts, and the best venue for a full fill. |
| `round_order(...)` | Returns the bridge's instrument rules, rounded limit order, validity, and cap calculation. |
| `preview_order(...)` | Adds the venue-specific SDK method, payload, and warnings. |
| `place_order(..., confirm_live=False)` | Returns the preview plus submission status and the order ID when available. |
| `cancel_order(exchange, symbol, market, *, order_id=..., confirm_live=False)` | Supply exactly one of `order_id` and `client_order_id`. Returns cancellation status and warnings. |
| `balances(exchange)`, `positions(exchange)` | Private balance and position reads using sidecar credentials. |
| `open_orders(exchange, market=None, symbol=None)` | Private orders with optional instrument filters and explicit quantity units. |

Use `Decimal` for amounts. The client sends fixed-point decimal strings and reads numeric result fields as `Decimal`. The bridge's venue-specific `mapped.payload` preserves SDK argument names and original wire types. Request and response models are available in `siebly_sdk.models`. Multi-venue operations return `results` containing a `VenueValue` or `VenueError` per venue.

```python
from decimal import Decimal
from siebly_sdk import SieblyClient
from siebly_sdk.models import VenueError

with SieblyClient.stdio() as client:
    quotes = client.quote("BTC/USDT", exchanges=["binance", "bybit"])
    for row in quotes.results:
        if isinstance(row, VenueError):
            print(row.exchange, row.error)
        else:
            print(row.exchange, row.value.bid, row.value.ask)

    preview = client.preview_order(
        "binance", "BTC/USDT", "buy", price=Decimal(50000), quantity=Decimal("0.001")
    )
    print(preview.rounded.price, preview.risk.notional_usd, preview.warnings)
```

### Write controls and errors

Rounding, preview, and dry-run placement use current public instrument data. All three take `exchange`, `symbol`, `side`, `price`, and `quantity`, with optional `market`, limit `type`, `time_in_force`, `reduce_only`, and `client_order_id`. Supported time-in-force values are `GTC`, `IOC`, `FOK`, and `POST_ONLY`, subject to venue support.

Managed bridges default to dry-run. Enabling live mode requires **all three** settings, for example `live=True, max_notional_usd=Decimal(50), max_open_orders=2`. Placement and cancellation still default to dry-run on a live bridge. Each live write requires `confirm_live=True` and the sidecar's venue credentials. A dry-run bridge rejects explicit live confirmation.

`BridgeRpcError` exposes the bridge's `code`, `message`, `kind`, and complete `data`. `BridgeConnectionError` covers disconnects and timeouts. `BridgeProtocolError` covers malformed replies and invalid result shapes. All three derive from `SieblyError`. Invalid local request fields raise a Pydantic `ValidationError`. The SDK sends each write once. Reconcile open orders before retrying an unconfirmed submission or cancellation.

## Exchange SDKs

| Bridge ID | npm | GitHub |
| --- | --- | --- |
| `gateio` | [gateio-api](https://www.npmjs.com/package/gateio-api) | [sieblyio/gateio-api](https://github.com/sieblyio/gateio-api) |
| `kucoin` | [kucoin-api](https://www.npmjs.com/package/kucoin-api) | [sieblyio/kucoin-api](https://github.com/sieblyio/kucoin-api) |
| `coinbase` | [coinbase-api](https://www.npmjs.com/package/coinbase-api) | [sieblyio/coinbase-api](https://github.com/sieblyio/coinbase-api) |
| `kraken` | [@siebly/kraken-api](https://www.npmjs.com/package/@siebly/kraken-api) | [sieblyio/kraken-api](https://github.com/sieblyio/kraken-api) |
| `htx` | [@siebly/htx-api](https://www.npmjs.com/package/@siebly/htx-api) | [sieblyio/htx-api](https://github.com/sieblyio/htx-api) |
| `hyperliquid` | [@siebly/hyperliquid-api](https://www.npmjs.com/package/@siebly/hyperliquid-api) | [sieblyio/hyperliquid-api](https://github.com/sieblyio/hyperliquid-api) |
| `binance` | [binance](https://www.npmjs.com/package/binance) | [sieblyio/binance](https://github.com/sieblyio/binance) |
| `bybit` | [bybit-api](https://www.npmjs.com/package/bybit-api) | [sieblyio/bybit-api](https://github.com/sieblyio/bybit-api) |
| `okx` | [okx-api](https://www.npmjs.com/package/okx-api) | [sieblyio/okx-api](https://github.com/sieblyio/okx-api) |
| `bitget` | [bitget-api](https://www.npmjs.com/package/bitget-api) | [sieblyio/bitget-api](https://github.com/sieblyio/bitget-api) |

## Run examples and tests from a clone

```sh
uv sync --locked
uv run python examples/sync_stdio_demo.py
uv run python examples/async_http_demo.py        # uses the running HTTP server
uv run python examples/dry_run_order_preview.py  # reads current public instrument rules
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv build
```

The offline suite always exercises a standalone mock sidecar. It also runs against the real bridge when `siebly-sdk-bridge` is on PATH, a built sibling checkout exists, or `SIEBLY_BRIDGE_CMD` supplies the command. A source build with the bridge's test fixtures enables additional SDK-backed market and order checks with external sockets blocked.

```sh
SIEBLY_BRIDGE_CMD='node ../siebly-sdk-bridge/dist/cli.js' uv run pytest -q
```

Run the opt-in public network probe separately. It starts keyless dry-run children with only PATH, tests all ten exchanges using both clients over stdio and HTTP, and reports failed operations with a nonzero exit status. It accepts the same optional `SIEBLY_BRIDGE_CMD` command.

```sh
uv run python scripts/live_e2e.py
```

[MIT license](LICENSE)
