"""Offline inspection with a managed stdio bridge."""

from siebly_sdk import SieblyClient

with SieblyClient.stdio() as client:
    print(client.health().model_dump_json(by_alias=True))
    cancellation = client.cancel_order("hyperliquid", "BTC/USDC", "perp", order_id="example")
    print(cancellation.model_dump_json(by_alias=True, exclude_none=True))
