"""Small standalone bridge peer for exercising the wire protocol in a fresh clone."""

import argparse
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

NOTICE = "Hyperliquid SDK referral code SIEBLY: live writes may set this referral and trigger main-wallet approval of a 0.1% builder fee."
PRICE = "123.000000000000000001"
ROUTES = {
    "/healthz": "bridge.health",
    "/v1/exchanges": "bridge.exchanges",
    "/v1/market/quote": "market.quote",
    "/v1/market/order-book": "market.orderBook",
    "/v1/market/candles": "market.candles",
    "/v1/market/funding-rate": "market.fundingRate",
    "/v1/market/slippage": "market.estimateSlippage",
    "/v1/orders/round": "orders.round",
    "/v1/orders/preview": "orders.preview",
    "/v1/orders/place": "orders.place",
    "/v1/orders/cancel": "orders.cancel",
    "/v1/account/balances": "account.balances",
    "/v1/account/positions": "account.positions",
    "/v1/account/open-orders": "account.openOrders",
}
parser = argparse.ArgumentParser()
for flag in ("stdio", "http", "live"):
    parser.add_argument("--" + flag, action="store_true")
parser.add_argument("--port", type=int)
parser.add_argument("--host")
parser.add_argument("--max-open-orders", type=int, default=10)
parser.add_argument("--max-notional-usd", default="100")
args = parser.parse_args()
caps = {"maxNotionalUsd": args.max_notional_usd, "maxOpenOrders": args.max_open_orders}
mode = "live" if args.live else "dry-run"


def result(method, p):
    exchange = p.get("exchange", "hyperliquid")
    symbol = p.get("symbol", "BTC/USDC")
    market = p.get("market", "spot")
    one = {"exchange": exchange, "symbol": symbol, "market": market}
    warnings = [NOTICE] if exchange == "hyperliquid" else []

    def across(value):
        return {"results": [{"exchange": exchange, "value": value}]}

    if method == "bridge.health":
        return {"ok": True, "version": "0.1.0", "exchanges": [exchange], "mode": mode, "caps": caps}
    if method == "bridge.exchanges":
        return {
            "mode": mode,
            "caps": caps,
            "exchanges": [{"exchange": exchange, "markets": ["spot", "perp"], "env": []}],
        }
    if method == "market.quote":
        return across(
            {
                "symbol": symbol,
                "market": market,
                "instrument": "BTC",
                "last": None,
                "ask": PRICE,
                "bid": "123",
                "spreadBps": "0.0001",
            }
        )
    if method == "market.orderBook":
        return dict(
            **one,
            instrument="BTC",
            bids=[["123", "10"]],
            asks=[[PRICE, "0.1"]],
            midpoint=None,
            spreadBps=None,
        )
    if method == "market.candles":
        return dict(
            **one,
            exchangeSymbol="BTC",
            interval=p["interval"],
            candles=[
                {
                    "openTime": 1,
                    "closeTime": 2,
                    "open": "100",
                    "high": PRICE,
                    "low": "98",
                    "close": "122",
                    "volume": "3",
                    "quoteVolume": None,
                }
            ],
        )
    if method == "market.fundingRate":
        return across(
            {
                "exchange": exchange,
                "symbol": symbol,
                "markPrice": PRICE,
                "indexPrice": None,
                "fundingRate": "-1e-10",
                "predictedFundingRate": None,
                "nextFundingTime": None,
            }
        )
    if method == "market.estimateSlippage":
        return dict(
            **across(
                {
                    "bestBid": "123",
                    "bestAsk": PRICE,
                    "midPrice": None,
                    "spreadBps": None,
                    "vwap": PRICE,
                    "worstPrice": PRICE,
                    "slippageVsBestBps": None,
                    "slippageVsMidBps": None,
                    "filledBase": "1",
                    "filledQuote": PRICE,
                    "unfilledBase": "0",
                    "unfilledQuote": None,
                    "levelsConsumed": 1,
                    "fullyFilled": True,
                }
            ),
            bestVenue=exchange,
        )
    if method == "orders.cancel":
        return dict(**one, orderId=p["orderId"], dryRun=True, cancelled=False, warnings=warnings)
    if method.startswith("orders."):
        order = {k: v for k, v in p.items() if k != "confirmLive"}
        rounded = {
            "rounded": order,
            "valid": True,
            "rules": {
                "exchange": exchange,
                "market": market,
                "symbol": {"base": "BTC", "quote": "USDC", "market": market},
                "exchangeSymbol": "BTC",
                "tickSize": "0.01",
                "stepSize": "0.001",
                "priceDecimals": 2,
                "quantityDecimals": 3,
            },
            "risk": dict(**caps, referencePrice=order["price"], notionalUsd="1", withinCap=True),
        }
        if method == "orders.round":
            return rounded
        preview = dict(
            **rounded,
            mapped={
                "exchange": exchange,
                "market": market,
                "sdkPackage": "@siebly/hyperliquid-api",
                "clientClass": "RestClient",
                "method": "submitLimitOrder",
                "payload": {"clientOrderId": p["clientOrderId"]},
                "warnings": warnings,
            },
            warnings=warnings,
        )
        return (
            preview if method == "orders.preview" else dict(**preview, dryRun=True, submitted=False)
        )
    if method == "account.balances":
        return {
            "balances": [
                {
                    "exchange": exchange,
                    "asset": "BTC",
                    "free": "1",
                    "locked": "0",
                    "total": "1",
                    "usdValue": PRICE,
                }
            ]
        }
    if method == "account.positions":
        return {
            "positions": [
                {
                    "exchange": exchange,
                    "symbol": symbol,
                    "exchangeSymbol": "BTC",
                    "base": "BTC",
                    "side": "long",
                    "contracts": "1",
                    "baseSize": "1",
                    "entryPrice": PRICE,
                    "markPrice": PRICE,
                    "notionalUsd": PRICE,
                    "unrealizedPnlUsd": "0",
                    "leverage": None,
                    "liquidationPrice": None,
                }
            ]
        }
    if method == "account.openOrders":
        return {
            "orders": [
                dict(
                    **one,
                    exchangeSymbol="BTC",
                    orderId="example",
                    clientOrderId=None,
                    side="buy",
                    type="limit",
                    price=PRICE,
                    quantity="1",
                    filled="0",
                    remaining="1",
                    quantityUnit="base",
                    reduceOnly=False,
                    createdAt=None,
                )
            ]
        }
    raise ValueError(method)


def reply(method, params):
    if path := os.environ.get("RECORD_REQUESTS"):
        with open(path, "a") as out:
            print(json.dumps([method, params]), file=out)
    if params.get("confirmLive"):
        return {
            "error": {
                "code": -32002,
                "message": "Live confirmation requires --live",
                "data": {"kind": "dry_run", "warnings": [NOTICE]},
            }
        }
    return {"result": result(method, params)}


def rpc(frame):
    assert frame["jsonrpc"] == "2.0"
    return dict(jsonrpc="2.0", id=frame["id"], **reply(frame["method"], frame["params"]))


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, status, value):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def serve(self):
        token = os.environ.get("SIEBLY_BRIDGE_TOKEN")
        if (
            token
            and self.path != "/healthz"
            and self.headers.get("Authorization") != "Bearer " + token
        ):
            self.send(
                401,
                {
                    "error": {
                        "code": -32001,
                        "message": "Bearer authentication required",
                        "data": {"kind": "unauthorized"},
                    }
                },
            )
            return
        assert (self.command == "GET") == (self.path in ("/healthz", "/v1/exchanges"))
        n = int(self.headers.get("Content-Length", "0"))
        data = json.loads(self.rfile.read(n)) if n else {}
        if self.path == "/rpc":
            self.send(200, rpc(data))
        else:
            body = reply(ROUTES[self.path], data)
            self.send(409 if "error" in body else 200, body.get("result", body))

    do_GET = do_POST = serve


if pid_file := os.environ.get("PID_FILE"):
    Path(pid_file).write_text(str(os.getpid()))
if args.http:
    with HTTPServer((args.host, args.port), Handler) as server:
        print(
            json.dumps({"url": f"http://127.0.0.1:{server.server_port}"}),
            file=sys.stderr,
            flush=True,
        )
        server.serve_forever()
else:
    for line in sys.stdin:
        response = rpc(json.loads(line))
        match os.environ.get("SIMULATE"):
            case "wrong-id":
                response["id"] = None
            case "bad-result":
                response["result"] = {"ok": "yes"}
            case "stall":
                time.sleep(20)
            case "eof":
                break
        print(json.dumps(response), flush=True)
