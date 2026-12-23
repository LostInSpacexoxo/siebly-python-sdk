import json
import os
import shlex
import shutil
import socket
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent.resolve()


@pytest.fixture(autouse=True)
def loopback_only(monkeypatch):
    # Prevent DNS as well as outbound connections outside loopback.
    original_resolve = socket.getaddrinfo
    original_connect = socket.socket.connect

    def resolve(host, *args, **kwargs):
        assert host in ("127.0.0.1", "::1", "localhost"), "External DNS disabled"
        return original_resolve(host, *args, **kwargs)

    def connect(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6):
            assert address[0] in ("127.0.0.1", "::1"), "External TCP disabled"
        return original_connect(sock, address)

    monkeypatch.setattr(socket, "getaddrinfo", resolve)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.delenv("SIEBLY_BRIDGE_TOKEN", raising=False)


@pytest.fixture
def mock_command():
    return [sys.executable, str(HERE / "mock_bridge.py")]


@pytest.fixture(scope="session")
def real_command():
    if cmd := os.environ.get("SIEBLY_BRIDGE_CMD"):
        return shlex.split(cmd)
    sibling = HERE.parent.parent / "siebly-sdk-bridge" / "dist" / "cli.js"
    if sibling.is_file():
        return ["node", str(sibling)]
    if cmd := shutil.which("siebly-sdk-bridge"):
        return [cmd]
    pytest.skip("Set SIEBLY_BRIDGE_CMD or install/build the bridge for real sidecar tests")


@pytest.fixture
def offline_env():
    return {
        "PATH": os.environ["PATH"],
        "NODE_OPTIONS": f"--require {json.dumps(str(HERE / 'offline.cjs'))}",
    }
