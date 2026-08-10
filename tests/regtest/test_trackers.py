"""
Integration tests for AddressTracker, TransactionTracker and BlockTracker
against the regtest electrs container.
"""

import asyncio
import contextlib

import pytest

from electrum_client import (
    AddressTracker,
    BlockInfo,
    BlockTracker,
    OnchainAddressEvent,
    OnchainTxEvent,
    TransactionTracker,
)

from .conftest import ELECTRS_HOST, ELECTRS_PORT
from .helpers import mine_blocks, new_address, send_to_address, wait_for_electrs

ELECTRS_URL = f"tcp://{ELECTRS_HOST}:{ELECTRS_PORT}"


@pytest.mark.anyio
async def test_address_tracker_reports_payment():
    address = new_address()
    tracker = AddressTracker(ELECTRS_URL)
    tracker.add(address)

    events: list[OnchainAddressEvent] = []
    got_payment = asyncio.Event()
    stopped = asyncio.Event()

    async def on_event(event: OnchainAddressEvent) -> None:
        events.append(event)
        if event.confirmed > 0:
            got_payment.set()

    task = asyncio.create_task(
        tracker.run(callback=on_event, is_active=lambda: not stopped.is_set())
    )
    try:
        send_to_address(address, 321_000)
        target = mine_blocks(1)
        await wait_for_electrs(target)

        await asyncio.wait_for(got_payment.wait(), timeout=15)
        confirmed_events = [e for e in events if e.confirmed > 0]
        assert confirmed_events[-1].address == address
        assert confirmed_events[-1].confirmed == 321_000
        assert confirmed_events[-1].txids
    finally:
        stopped.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=10)


@pytest.mark.anyio
async def test_address_tracker_add_remove_ref_counting():
    address = new_address()
    tracker = AddressTracker(ELECTRS_URL)
    tracker.add(address)
    tracker.add(address)  # ref count 2
    assert tracker._ref_counts[address] == 2

    tracker.remove(address)
    assert tracker._ref_counts[address] == 1

    tracker.remove(address)
    assert address not in tracker._ref_counts


@pytest.mark.anyio
async def test_transaction_tracker_confirms():
    address = new_address()
    txid = send_to_address(address, 150_000)

    tracker = TransactionTracker(ELECTRS_URL)
    events: list[OnchainTxEvent] = []
    confirmed = asyncio.Event()

    async def on_event(event: OnchainTxEvent) -> None:
        events.append(event)
        if event.confirmed:
            confirmed.set()

    stopped = asyncio.Event()
    task = asyncio.create_task(
        tracker.track(txid, callback=on_event, is_active=lambda: not stopped.is_set())
    )
    try:
        target = mine_blocks(1)
        await wait_for_electrs(target)
        await asyncio.wait_for(confirmed.wait(), timeout=15)
        assert events[-1].txid == txid
        assert events[-1].confirmed is True
        assert events[-1].height is not None
    finally:
        stopped.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=10)


@pytest.mark.anyio
async def test_block_tracker_reports_new_blocks():
    tracker = BlockTracker(ELECTRS_URL)
    events: list[BlockInfo] = []
    got_block = asyncio.Event()
    stopped = asyncio.Event()

    async def on_event(event: BlockInfo) -> None:
        events.append(event)
        got_block.set()

    task = asyncio.create_task(
        tracker.run(callback=on_event, is_active=lambda: not stopped.is_set())
    )
    try:
        await asyncio.wait_for(got_block.wait(), timeout=10)  # initial tip
        got_block.clear()

        target = mine_blocks(1)
        await wait_for_electrs(target)
        await asyncio.wait_for(got_block.wait(), timeout=15)

        assert events[-1].height == target
        assert len(events[-1].hash) == 64
    finally:
        stopped.set()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, timeout=10)
