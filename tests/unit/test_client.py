"""
Protocol-level unit tests for ElectrumClient's request/response framing and
notification dispatch. These exercise `_call`, `_dispatch`, and `_recv_loop`
directly against fake reader/writer objects, without any real network I/O or
external Electrum server (see tests/regtest for end-to-end coverage).
"""

import asyncio
import json

import pytest

from electrum_client.client import ElectrumClient
from electrum_client.exceptions import ElectrumError


class FakeWriter:
    def __init__(self) -> None:
        self.buffer = bytearray()
        self.closed = False

    def write(self, data: bytes) -> None:
        self.buffer.extend(data)

    async def drain(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True

    async def wait_closed(self) -> None:
        pass

    def written_messages(self) -> list[dict]:
        lines = self.buffer.decode().splitlines()
        return [json.loads(line) for line in lines if line.strip()]


class FakeReader:
    def __init__(self, chunks: list[bytes]) -> None:
        self._chunks = list(chunks)

    async def read(self, _n: int) -> bytes:
        if self._chunks:
            return self._chunks.pop(0)
        await asyncio.sleep(3600)  # simulate a connection that stays open
        return b""


def make_client() -> ElectrumClient:
    return ElectrumClient("tcp://example.invalid:50001", ping_interval=0)


@pytest.mark.anyio
async def test_call_without_connection_raises():
    client = make_client()
    with pytest.raises(ElectrumError, match="Not connected"):
        await client._call("server.ping")


@pytest.mark.anyio
async def test_call_resolves_on_matching_response():
    client = make_client()
    writer = FakeWriter()
    client._writer = writer  # type: ignore[assignment]

    task = asyncio.create_task(client._call("blockchain.headers.subscribe"))
    await asyncio.sleep(0)  # let _call send the request and register the future

    sent = writer.written_messages()
    assert len(sent) == 1
    assert sent[0]["method"] == "blockchain.headers.subscribe"
    req_id = sent[0]["id"]

    client._dispatch({"jsonrpc": "2.0", "id": req_id, "result": {"height": 800000}})
    result = await asyncio.wait_for(task, timeout=1)
    assert result == {"height": 800000}


@pytest.mark.anyio
async def test_call_raises_on_error_response():
    client = make_client()
    writer = FakeWriter()
    client._writer = writer  # type: ignore[assignment]

    task = asyncio.create_task(client._call("server.banner"))
    await asyncio.sleep(0)
    req_id = writer.written_messages()[0]["id"]

    client._dispatch(
        {"jsonrpc": "2.0", "id": req_id, "error": {"code": -1, "message": "boom"}}
    )
    with pytest.raises(ElectrumError):
        await asyncio.wait_for(task, timeout=1)


@pytest.mark.anyio
async def test_call_times_out():
    client = make_client()
    client._writer = FakeWriter()  # type: ignore[assignment]
    with pytest.raises(ElectrumError, match="Timeout"):
        await client._call("server.ping", timeout=0.01)


@pytest.mark.anyio
async def test_dispatch_routes_notification_to_subscribers():
    client = make_client()
    received: list[list] = []

    def on_change(params: list) -> None:
        received.append(params)

    client.on("blockchain.scripthash.subscribe", on_change)
    client._dispatch(
        {
            "jsonrpc": "2.0",
            "method": "blockchain.scripthash.subscribe",
            "params": ["deadbeef", "status-hash"],
        }
    )
    assert received == [["deadbeef", "status-hash"]]


@pytest.mark.anyio
async def test_off_removes_subscription():
    client = make_client()
    received: list[list] = []

    def on_change(params: list) -> None:
        received.append(params)

    client.on("blockchain.scripthash.subscribe", on_change)
    client.off("blockchain.scripthash.subscribe", on_change)
    client._dispatch(
        {
            "jsonrpc": "2.0",
            "method": "blockchain.scripthash.subscribe",
            "params": ["deadbeef", "status-hash"],
        }
    )
    assert received == []


@pytest.mark.anyio
async def test_recv_loop_parses_newline_delimited_json_across_chunks():
    client = make_client()
    req_id = 1
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    client._pending[req_id] = fut

    message = json.dumps({"jsonrpc": "2.0", "id": req_id, "result": "pong"}).encode()
    # split the message across two chunks, mid-line, to exercise buffering
    split = len(message) // 2
    client._reader = FakeReader([message[:split], message[split:] + b"\n"])  # type: ignore[assignment]

    recv_task = asyncio.create_task(client._recv_loop())
    try:
        result = await asyncio.wait_for(fut, timeout=1)
        assert result == "pong"
    finally:
        recv_task.cancel()
        await recv_task  # _recv_loop swallows CancelledError internally


@pytest.mark.anyio
async def test_recv_loop_closed_event_and_pending_futures_on_eof():
    client = make_client()
    fut: asyncio.Future = asyncio.get_running_loop().create_future()
    client._pending[1] = fut
    client._reader = FakeReader([b""])  # immediate EOF

    await asyncio.wait_for(client._recv_loop(), timeout=1)

    assert client.closed.is_set()
    with pytest.raises(ElectrumError, match="Connection closed"):
        await fut
