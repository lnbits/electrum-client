"""
Electrum client integration tests against the regtest electrs container.
Requires the regtest docker compose stack (docker/regtest/docker-compose.yml).
electrs is exposed on localhost:19001 (Electrum TCP) and localhost:3002 (HTTP).
"""

import asyncio

import pytest

from electrum_client import ElectrumClient, scripthash_from_scriptpubkey

from .conftest import ELECTRS_HOST, ELECTRS_PORT
from .helpers import (
    get_scriptpubkey,
    mine_blocks,
    new_address,
    send_to_address,
    wait_for_electrs,
)


@pytest.mark.anyio
async def test_connect_and_height():
    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        before = await client.get_height()

    target = mine_blocks(3)
    await wait_for_electrs(target)

    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        after = await client.get_height()

    assert isinstance(before, int) and before >= 0
    assert after == before + 3


@pytest.mark.anyio
async def test_get_tip():
    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        tip = await client.get_tip()
        assert isinstance(tip.height, int)
        assert isinstance(tip.hex, str)
        assert len(tip.hex) == 160  # 80-byte serialised header


@pytest.mark.anyio
async def test_server_banner():
    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        banner = await client.server_banner()
        assert isinstance(banner, str)


# NOTE: server.features and blockchain.scripthash.get_mempool are part of
# the Electrum protocol spec and implemented by ElectrumX-based servers, but
# electrs-esplora (used here for regtest) doesn't implement either -- it
# drops the connection outright instead of returning a JSON-RPC error. Both
# methods are still exercised at the protocol-framing level in
# tests/unit/test_client.py; they're intentionally not covered here.


@pytest.mark.anyio
async def test_balance_after_payment():
    address = new_address()
    scripthash = scripthash_from_scriptpubkey(get_scriptpubkey(address))

    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        empty = await client.get_balance(scripthash)
        assert empty.confirmed == 0
        assert empty.unconfirmed == 0

    send_to_address(address, 500_000)
    target = mine_blocks(1)
    await wait_for_electrs(target)

    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        confirmed = await client.get_balance(scripthash)
        assert confirmed.confirmed == 500_000
        assert confirmed.unconfirmed == 0


@pytest.mark.anyio
async def test_history_and_utxos():
    address = new_address()
    scripthash = scripthash_from_scriptpubkey(get_scriptpubkey(address))

    send_to_address(address, 250_000)
    target = mine_blocks(1)
    await wait_for_electrs(target)

    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        history = await client.get_history(scripthash)
        assert len(history) >= 1
        assert history[0].tx_hash
        assert history[0].height > 0

        utxos = await client.listunspent(scripthash)
        assert len(utxos) == 1
        assert utxos[0].value == 250_000

        raw_tx = await client.get_transaction(utxos[0].tx_hash)
        assert isinstance(raw_tx, str) and len(raw_tx) > 0


@pytest.mark.anyio
async def test_subscribe_scripthash_payment():
    address = new_address()
    scripthash = scripthash_from_scriptpubkey(get_scriptpubkey(address))

    received: list = []
    event = asyncio.Event()

    def on_change(params: list) -> None:
        received.append(params)
        event.set()

    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        initial_status = await client.subscribe_scripthash(
            scripthash, callback=on_change
        )
        assert initial_status is None  # fresh address has no history

        send_to_address(address, 777_000)
        target = mine_blocks(1)
        await wait_for_electrs(target)

        await asyncio.wait_for(event.wait(), timeout=10)

        assert len(received) == 1
        assert received[0][0] == scripthash  # first param is the scripthash
        assert received[0][1] is not None  # second param is the new status hash

        balance = await client.get_balance(scripthash)
        assert balance.confirmed == 777_000


@pytest.mark.anyio
async def test_subscribe_headers():
    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        notifications: list = []
        tip = await client.subscribe_headers(callback=lambda p: notifications.append(p))
        height_before = tip.height

        target = mine_blocks(1)
        await wait_for_electrs(target)

        assert await client.get_height() == height_before + 1


@pytest.mark.anyio
async def test_broadcast_and_get_transaction():
    address = new_address()
    send_to_address(address, 100_000)
    target = mine_blocks(1)
    await wait_for_electrs(target)

    scripthash = scripthash_from_scriptpubkey(get_scriptpubkey(address))
    async with ElectrumClient(f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}") as client:
        utxos = await client.listunspent(scripthash)
        raw_tx = await client.get_transaction(utxos[0].tx_hash)
        assert isinstance(raw_tx, str)

        merkle = await client.get_merkle(utxos[0].tx_hash, utxos[0].height)
        assert isinstance(merkle.merkle, list)
        assert merkle.block_height == utxos[0].height
