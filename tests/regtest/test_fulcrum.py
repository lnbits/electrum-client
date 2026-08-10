"""
Integration tests against a Fulcrum regtest server (docker/regtest/docker-compose.yml).

Fulcrum is a fully spec-compliant Electrum server (unlike electrs-esplora,
covered in test_client.py/test_trackers.py), so this file exercises the
protocol paths electrs doesn't implement: server.features and
blockchain.scripthash.get_mempool, plus AddressTracker's steady-state,
notification-driven behaviour (a single dispatch per change, no reconnect
churn) now that get_mempool doesn't kill the connection.
"""

import asyncio
import contextlib

import pytest

from electrum_client import AddressTracker, ElectrumClient, scripthash_from_scriptpubkey

from .conftest import FULCRUM_HOST, FULCRUM_PORT
from .helpers import (
    get_scriptpubkey,
    mine_blocks,
    new_address,
    send_to_address,
    wait_for_fulcrum,
)

FULCRUM_URL = f"tcp://{FULCRUM_HOST}:{FULCRUM_PORT}"


@pytest.mark.anyio
async def test_connect_and_height():
    async with ElectrumClient(FULCRUM_URL) as client:
        assert (await client.get_height()) >= 0


@pytest.mark.anyio
async def test_server_features():
    async with ElectrumClient(FULCRUM_URL) as client:
        features = await client.server_features()
        assert features.genesis_hash
        assert "Fulcrum" in features.server_version


@pytest.mark.anyio
async def test_get_mempool_for_unspent_address():
    address = new_address()
    scripthash = scripthash_from_scriptpubkey(get_scriptpubkey(address))
    async with ElectrumClient(FULCRUM_URL) as client:
        mempool = await client.get_mempool(scripthash)
        assert mempool == []


@pytest.mark.anyio
async def test_get_mempool_sees_unconfirmed_payment():
    address = new_address()
    scripthash = scripthash_from_scriptpubkey(get_scriptpubkey(address))
    txid = send_to_address(address, 111_000)

    async with ElectrumClient(FULCRUM_URL) as client:
        # give fulcrum's mempool poller a moment to pick up the new tx
        for _ in range(40):
            mempool = await client.get_mempool(scripthash)
            if mempool:
                break
            await asyncio.sleep(0.25)
        else:
            pytest.fail("fulcrum never saw the unconfirmed payment in the mempool")

        assert mempool[0].tx_hash == txid


@pytest.mark.anyio
async def test_address_tracker_single_dispatch_per_change():
    """Against a spec-compliant server, AddressTracker should not need to
    reconnect between the initial sync and the notification-driven update:
    exactly one event for the initial (empty) state, and one for the
    payment, with the connection staying open in between."""
    address = new_address()
    tracker = AddressTracker(FULCRUM_URL)
    tracker.add(address)

    events = []
    got_payment = asyncio.Event()
    stopped = asyncio.Event()

    async def on_event(event):
        events.append(event)
        if event.confirmed > 0:
            got_payment.set()

    task = asyncio.create_task(
        tracker.run(callback=on_event, is_active=lambda: not stopped.is_set())
    )
    try:
        await asyncio.sleep(1)  # let the initial sync settle
        initial_count = len(events)
        assert initial_count == 1
        assert events[0].confirmed == 0

        send_to_address(address, 654_000)
        target = mine_blocks(1)
        await wait_for_fulcrum(target)

        await asyncio.wait_for(got_payment.wait(), timeout=15)
        # exactly one more event for the confirmed payment, no reconnect churn
        assert len(events) == initial_count + 1
        assert events[-1].confirmed == 654_000
    finally:
        stopped.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=10)
