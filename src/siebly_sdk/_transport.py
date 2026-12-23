"""One asyncio implementation of both bridge transports."""

import asyncio
import itertools
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Literal, NoReturn

import httpx
from pydantic import TypeAdapter

from .errors import BridgeConnectionError, BridgeProtocolError, BridgeRpcError
from .models import Amount

ROUTES = {
    "bridge.health": ("GET", "/healthz"),
    "bridge.exchanges": ("GET", "/v1/exchanges"),
    "market.quote": ("POST", "/v1/market/quote"),
    "market.orderBook": ("POST", "/v1/market/order-book"),
    "market.candles": ("POST", "/v1/market/candles"),
    "market.fundingRate": ("POST", "/v1/market/funding-rate"),
    "market.estimateSlippage": ("POST", "/v1/market/slippage"),
    "orders.round": ("POST", "/v1/orders/round"),
    "orders.preview": ("POST", "/v1/orders/preview"),
    "orders.place": ("POST", "/v1/orders/place"),
    "orders.cancel": ("POST", "/v1/orders/cancel"),
    "account.balances": ("POST", "/v1/account/balances"),
    "account.positions": ("POST", "/v1/account/positions"),
    "account.openOrders": ("POST", "/v1/account/open-orders"),
}


def command(
    base: Sequence[str] | None,
    mode: Literal["stdio", "http"],
    live: bool,
    max_notional_usd: Decimal | None,
    max_open_orders: int | None,
) -> list[str]:
    args = ["siebly-sdk-bridge"] if base is None else list(base)
    if isinstance(base, str) or not args or not all(isinstance(s, str) and s for s in args):
        raise ValueError("bridge_command must be a nonempty argument list")
    owned = {
        "--live",
        "--stdio",
        "--http",
        "--host",
        "--port",
        "--auth-token",
        "--max-notional-usd",
        "--max-open-orders",
    }
    if any(s.split("=", 1)[0] in owned for s in args):
        raise ValueError("Configure transport, authentication and live limits through the client")
    if type(live) is not bool or (live and (max_notional_usd is None or max_open_orders is None)):
        raise ValueError("Live mode requires live=True and both explicit caps")
    args.append("--" + mode)
    if mode == "http":
        args.extend(["--host", "127.0.0.1", "--port", "0"])
    if max_notional_usd is not None:
        cap = TypeAdapter(Amount).validate_python(max_notional_usd)
        args.extend(["--max-notional-usd", format(cap, "f")])
    if max_open_orders is not None:
        if type(max_open_orders) is not int or not 1 <= max_open_orders < 2**53:
            raise ValueError("max_open_orders must be a positive safe integer")
        args.extend(["--max-open-orders", str(max_open_orders)])
    if live:
        args.append("--live")
    return args


def _object(raw: bytes) -> dict[str, object]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise BridgeProtocolError("Invalid bridge JSON") from None
    if not isinstance(value, dict):
        raise BridgeProtocolError("Expected a JSON object")
    return value


def _fault(error: object) -> NoReturn:
    if isinstance(error, dict):
        code, message, data = error.get("code"), error.get("message"), error.get("data")
        if type(code) is int and isinstance(message, str) and isinstance(data, dict):
            kind = data.get("kind")
            if isinstance(kind, str):
                raise BridgeRpcError(code, message, kind, data)
    raise BridgeProtocolError("Malformed bridge error")


def _rpc_result(obj: dict[str, object], request_id: int) -> object:
    if (
        obj.get("jsonrpc") != "2.0"
        or type(obj.get("id")) is not int
        or obj["id"] != request_id
        or ("result" in obj) == ("error" in obj)
    ):
        raise BridgeProtocolError("Unexpected JSON-RPC envelope or response ID")
    if "error" in obj:
        _fault(obj["error"])
    return obj["result"]


async def _discard(stream: asyncio.StreamReader) -> None:
    while await stream.read(65536):
        pass


class Transport:
    def __init__(
        self,
        *,
        http: bool,
        rpc: bool = False,
        base_url: str | None = None,
        argv: list[str] | None = None,
        env: Mapping[str, str] | None = None,
        inherit_env: bool = True,
        auth_token: str | None = None,
        timeout: float = 30,
    ) -> None:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self.timeout = timeout
        self.http = http
        self.rpc = rpc
        self.base_url = base_url
        self.argv = argv
        child_env = dict(os.environ) if inherit_env else {}
        child_env.update(env or {})
        self.token = auth_token if auth_token is not None else child_env.get("SIEBLY_BRIDGE_TOKEN")
        if http and self.token:
            child_env["SIEBLY_BRIDGE_TOKEN"] = self.token
        self.env = child_env if argv else None
        self._process: asyncio.subprocess.Process | None = None
        self._stderr: asyncio.Task[None] | None = None
        self._session: httpx.AsyncClient | None = None
        self._lifecycle = asyncio.Lock()
        self._stdio = asyncio.Lock()
        self._ids = itertools.count(1)
        self._closed = False

    async def open(self) -> None:
        async with self._lifecycle:
            if self._closed:
                raise BridgeConnectionError("Client is closed")
            if self._process is not None or self._session is not None:
                return
            try:
                async with asyncio.timeout(self.timeout):
                    if self.argv:
                        pipe = asyncio.subprocess.PIPE
                        discard = asyncio.subprocess.DEVNULL
                        proc = self._process = await asyncio.create_subprocess_exec(
                            *self.argv,
                            env=self.env,
                            stdin=discard if self.http else pipe,
                            stdout=discard if self.http else pipe,
                            stderr=pipe if self.http else discard,
                            limit=8 * 1024 * 1024,
                        )
                        if self.http:
                            assert proc.stderr is not None
                            # Node can emit runtime warnings before its readiness message.
                            while line := await proc.stderr.readline():
                                try:
                                    url = _object(line).get("url")
                                except BridgeProtocolError:
                                    continue
                                if isinstance(url, str) and re.fullmatch(
                                    r"http://127\.0\.0\.1:[0-9]+", url
                                ):
                                    self.base_url = url
                                    break
                            else:
                                raise BridgeConnectionError("Sidecar exited before HTTP startup")
                            self._stderr = asyncio.create_task(_discard(proc.stderr))
                    if self.http:
                        assert self.base_url
                        self._session = httpx.AsyncClient(
                            base_url=self.base_url,
                            timeout=self.timeout,
                            trust_env=False,
                            headers={"Authorization": f"Bearer {self.token}"} if self.token else {},
                        )
            except BaseException as exc:
                await self._shutdown()
                if isinstance(exc, (OSError, TimeoutError)):
                    raise BridgeConnectionError("Unable to start bridge") from None
                raise

    async def _shutdown(self) -> None:
        self._closed = True
        try:
            if self._session:
                await self._session.aclose()
        finally:
            proc = self._process
            if proc is not None:
                # A child which filled a pipe can block even Process.wait() after
                # termination. Keep consuming its output until the pipes close.
                drains = [self._stderr] if self._stderr else []
                if proc.stderr and not self._stderr:
                    drains.append(asyncio.create_task(_discard(proc.stderr)))
                if proc.stdout:
                    drains.append(asyncio.create_task(_discard(proc.stdout)))
                try:
                    await self._stop_process(proc)
                finally:
                    await asyncio.gather(*drains)
                    self._process = None
                    self._stderr = None

    async def _stop_process(self, proc: asyncio.subprocess.Process) -> None:
        if proc.returncode is None:
            if proc.stdin:
                proc.stdin.close()  # EOF lets the bridge drain pending stdio requests.
            else:
                self._signal(proc, kill=False)
            try:
                await asyncio.wait_for(proc.wait(), 2)
            except TimeoutError:
                self._signal(proc, kill=False)
                try:
                    await asyncio.wait_for(proc.wait(), 2)
                except TimeoutError:
                    self._signal(proc, kill=True)
                    await proc.wait()

    @staticmethod
    def _signal(proc: asyncio.subprocess.Process, *, kill: bool) -> None:
        try:
            if kill:
                proc.kill()
            else:
                proc.terminate()
        except ProcessLookupError:
            pass

    async def close(self) -> None:
        async with self._stdio, self._lifecycle:
            await self._shutdown()

    async def call(self, method: str, params: dict[str, object]) -> object:
        await self.open()
        request_id = next(self._ids)
        frame = {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params}
        if self.http:
            assert self._session is not None
            verb, path = ROUTES[method]
            try:
                if self.rpc:
                    response = await self._session.post("/rpc", json=frame)
                elif verb == "GET":
                    response = await self._session.get(path)
                else:
                    response = await self._session.post(path, json=params)
            except httpx.RequestError:
                raise BridgeConnectionError("Bridge HTTP request failed") from None
            obj = _object(response.content)
            if not response.is_success:
                if "error" in obj:
                    _fault(obj["error"])
                raise BridgeProtocolError(f"Unexpected bridge HTTP status {response.status_code}")
            return _rpc_result(obj, request_id) if self.rpc else obj

        async with self._stdio:
            proc = self._process
            if self._closed or proc is None or proc.returncode is not None:
                raise BridgeConnectionError("Stdio bridge disconnected")
            assert proc.stdin is not None and proc.stdout is not None
            try:
                async with asyncio.timeout(self.timeout):
                    proc.stdin.write(json.dumps(frame, separators=(",", ":")).encode() + b"\n")
                    await proc.stdin.drain()
                    line = await proc.stdout.readline()
                    if not line:
                        raise BridgeConnectionError("Unexpected EOF from stdio bridge")
                    return _rpc_result(_object(line), request_id)
            except BridgeRpcError:
                raise
            except BaseException as exc:
                # After cancellation or a framing failure a late reply may still be in the pipe.
                await self._shutdown()
                if isinstance(exc, (OSError, TimeoutError)):
                    raise BridgeConnectionError("Stdio request failed or timed out") from None
                if isinstance(exc, ValueError):
                    raise BridgeProtocolError("Stdio response exceeds frame limit") from None
                raise
