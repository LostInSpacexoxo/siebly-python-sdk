"""Keyless preview using current public instrument rules."""

from decimal import Decimal

from siebly_sdk import SieblyClient

with SieblyClient.stdio() as client:
    preview = client.preview_order(
        "hyperliquid",
        "BTC/USDC",
        "buy",
        price=Decimal(50000),
        quantity=Decimal("0.001"),
        market="perp",
    )
    print(preview.rounded.model_dump_json(by_alias=True))
    print("Within cap:", preview.risk.within_cap)
    for warning in preview.warnings:
        print(warning)
