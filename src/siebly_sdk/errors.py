"""Errors reported by the sidecar or its transport."""


class SieblyError(Exception):
    """Base class for bridge failures."""


class BridgeConnectionError(SieblyError):
    """The bridge was unavailable, timed out or disconnected."""


class BridgeProtocolError(SieblyError):
    """The peer returned an invalid envelope or method result."""


class BridgeRpcError(SieblyError):
    """Structured bridge fault, including any venue-specific warnings in data."""

    def __init__(self, code: int, message: str, kind: str, data: dict[str, object]) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.kind = kind
        self.data = data
