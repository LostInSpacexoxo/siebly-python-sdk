"""Inspect a running bridge. Set SIEBLY_BRIDGE_TOKEN if it requires a bearer."""

import asyncio

from siebly_sdk import AsyncSieblyClient


async def main() -> None:
    async with AsyncSieblyClient.http() as client:
        for venue in (await client.exchanges()).exchanges:
            print(venue.exchange, ", ".join(venue.markets))


if __name__ == "__main__":
    asyncio.run(main())
