import asyncio
from collections.abc import Callable, Coroutine
from typing import Any

from loguru import logger

from .client import ElectrumClient
from .exceptions import ElectrumError
from .models import BlockInfo, HistoryEntry, OnchainAddressEvent, OnchainTxEvent
from .parsing import (
    parse_block_header,
    parse_raw_tx,
    scripthash_from_address,
    tx_watch_scripthash,
)

# ---------------------------------------------------------------------------
# Address tracking
# ---------------------------------------------------------------------------


class AddressTracker:
    """
    Subscribes to a set of Bitcoin addresses over a single shared Electrum
    connection and calls a callback on every balance/history change.
    Addresses can be added/removed at runtime via :meth:`add`/:meth:`remove`,
    and per-connection queues can be attached via :meth:`register_queue` for
    consumers (e.g. websockets) that want events for one specific address.
    Reconnects automatically on failure.

    Args:
        url: Electrum server URL (e.g. ``ssl://electrum.blockstream.info:50002``).
    """

    def __init__(self, url: str) -> None:
        self.url = url
        self._ref_counts: dict[str, int] = {}
        self._queues: dict[str, list[asyncio.Queue[OnchainAddressEvent]]] = {}
        self._updated = asyncio.Event()

    def add(self, address: str) -> None:
        """Start tracking an address on the shared connection (ref-counted)."""
        count = self._ref_counts.get(address, 0)
        self._ref_counts[address] = count + 1
        if count == 0:
            self._updated.set()

    def remove(self, address: str) -> None:
        """Decrement ref count; drop the subscription once the last caller leaves."""
        count = self._ref_counts.get(address, 0)
        if count <= 1:
            self._ref_counts.pop(address, None)
            self._updated.set()
        else:
            self._ref_counts[address] = count - 1

    def register_queue(
        self, address: str, queue: "asyncio.Queue[OnchainAddressEvent]"
    ) -> None:
        """Register a per-connection queue to receive events for `address`."""
        self._queues.setdefault(address, []).append(queue)
        self.add(address)

    def unregister_queue(
        self, address: str, queue: "asyncio.Queue[OnchainAddressEvent]"
    ) -> None:
        """Deregister a per-connection queue for `address`."""
        queues = self._queues.get(address, [])
        if queue in queues:
            queues.remove(queue)
        if not queues:
            self._queues.pop(address, None)
        self.remove(address)

    async def run(
        self,
        callback: Callable[[OnchainAddressEvent], Coroutine[Any, Any, None]],
        is_active: Callable[[], bool],
    ) -> None:
        while is_active():
            try:
                await self._run_once(callback, is_active)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not is_active():
                    return
                logger.warning(f"AddressTracker: {exc!s}, retrying in 5s")
                await asyncio.sleep(5)

    async def _run_once(
        self,
        callback: Callable[[OnchainAddressEvent], Coroutine[Any, Any, None]],
        is_active: Callable[[], bool],
    ) -> None:
        async with ElectrumClient(self.url) as client:
            subscribed: dict[str, str] = {}  # scripthash -> address

            async def on_status_change(params: list[Any]) -> None:
                if not params:
                    return
                address = subscribed.get(params[0])
                if address:
                    await self._fetch_and_dispatch(client, address, params[0], callback)

            client.on("blockchain.scripthash.subscribe", on_status_change)

            while is_active():
                self._updated.clear()
                await self._sync_subscriptions(client, subscribed, callback)
                if await self._wait_for_change_or_close(client):
                    break  # connection closed; reconnect

    async def _sync_subscriptions(
        self,
        client: ElectrumClient,
        subscribed: dict[str, str],
        callback: Callable[[OnchainAddressEvent], Coroutine[Any, Any, None]],
    ) -> None:
        wanted = {a: scripthash_from_address(a) for a in self._ref_counts}
        for address, scripthash in wanted.items():
            if scripthash not in subscribed:
                subscribed[scripthash] = address
                await client.subscribe_scripthash(scripthash)
                await self._fetch_and_dispatch(client, address, scripthash, callback)
        still_wanted_scripthashes = set(wanted.values())
        for scripthash, _address in list(subscribed.items()):
            if scripthash not in still_wanted_scripthashes:
                del subscribed[scripthash]
                try:
                    await client.unsubscribe_scripthash(scripthash)
                except ElectrumError:
                    # blockchain.scripthash.unsubscribe is part of the spec but
                    # many ElectrumX deployments don't implement it, returning
                    # "unknown method". This is expected and harmless: we've
                    # already dropped the scripthash from `subscribed` above,
                    # so if the server keeps pushing notifications for it
                    # anyway, on_status_change() looks it up, finds nothing,
                    # and drops them. Not logged since it fires on every
                    # untrack against these servers.
                    pass

    async def _wait_for_change_or_close(self, client: ElectrumClient) -> bool:
        """Waits until addresses change or the connection closes; returns True
        if it was the connection that closed."""
        wait_task = asyncio.create_task(self._updated.wait())
        closed_task = asyncio.create_task(client.closed.wait())
        try:
            done, _ = await asyncio.wait(
                [wait_task, closed_task],
                timeout=30,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for t in (wait_task, closed_task):
                if not t.done():
                    t.cancel()
        return closed_task in done

    async def _fetch_and_dispatch(
        self,
        client: ElectrumClient,
        address: str,
        scripthash: str,
        callback: Callable[[OnchainAddressEvent], Coroutine[Any, Any, None]],
    ) -> None:
        balance_r, history_r, mempool_r = await asyncio.gather(
            client.get_balance(scripthash),
            client.get_history(scripthash),
            client.get_mempool(scripthash),
            return_exceptions=True,
        )
        if isinstance(balance_r, BaseException):
            raise balance_r
        history: list[HistoryEntry] = (
            [] if isinstance(history_r, BaseException) else history_r
        )
        history_error: str | None = (
            str(history_r) if isinstance(history_r, BaseException) else None
        )
        if not isinstance(mempool_r, BaseException):
            seen = {e.tx_hash for e in history}
            for m in mempool_r:
                if m.tx_hash not in seen:
                    history.append(HistoryEntry(tx_hash=m.tx_hash, height=0, fee=m.fee))
        event = OnchainAddressEvent(
            address=address,
            confirmed=balance_r.confirmed,
            unconfirmed=balance_r.unconfirmed,
            history=history,
            history_error=history_error,
        )
        for q in list(self._queues.get(address, [])):
            q.put_nowait(event)
        await callback(event)


# ---------------------------------------------------------------------------
# Transaction tracking
# ---------------------------------------------------------------------------


class TransactionTracker:
    """
    Subscribes to a Bitcoin transaction via Electrum and calls a callback on
    each status change (unconfirmed → confirmed).  Stops automatically once
    the transaction is confirmed or ``is_active()`` returns ``False``.
    Per-connection queues can be attached via :meth:`register_queue` for
    consumers (e.g. websockets) that want events for this transaction.

    Args:
        url: Electrum server URL (e.g. ``ssl://electrum.blockstream.info:50002``).
    """

    def __init__(self, url: str) -> None:
        self.url = url
        self._queues: list[asyncio.Queue[OnchainTxEvent]] = []

    def register_queue(self, queue: asyncio.Queue[OnchainTxEvent]) -> None:
        """Register a per-connection queue to receive events for this tx."""
        self._queues.append(queue)

    def unregister_queue(self, queue: asyncio.Queue[OnchainTxEvent]) -> None:
        """Deregister a per-connection queue."""
        if queue in self._queues:
            self._queues.remove(queue)

    def has_queues(self) -> bool:
        return bool(self._queues)

    async def track(
        self,
        txid: str,
        callback: Callable[[OnchainTxEvent], Coroutine[Any, Any, None]],
        is_active: Callable[[], bool],
    ) -> None:
        while is_active():
            try:
                confirmed = await self._track_once(txid, callback, is_active)
                if confirmed:
                    return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not is_active():
                    return
                logger.warning(
                    f"TransactionTracker {txid[:8]}: {exc!s}, retrying in 5s"
                )
                await asyncio.sleep(5)

    async def _track_once(
        self,
        txid: str,
        callback: Callable[[OnchainTxEvent], Coroutine[Any, Any, None]],
        is_active: Callable[[], bool],
    ) -> bool:
        """One connection attempt; returns True if the tx is confirmed."""
        async with ElectrumClient(self.url) as client:
            try:
                raw = await client.get_transaction(txid)
            except ElectrumError as exc:
                logger.warning(f"TransactionTracker {txid[:8]}: {exc!s}")
                await asyncio.sleep(10)
                return False

            scripthash = tx_watch_scripthash(parse_raw_tx(raw))
            confirmed_event = asyncio.Event()

            async def on_change(
                params: list[Any],
                _sh: str | None = scripthash,
                _done: asyncio.Event = confirmed_event,
            ) -> None:
                if params and params[0] == _sh:
                    ev = await self._fetch_status(client, txid, _sh)
                    await self._dispatch(ev, callback)
                    if ev.confirmed:
                        _done.set()

            if scripthash:
                await client.subscribe_scripthash(scripthash, on_change)

            event = await self._fetch_status(client, txid, scripthash)
            await self._dispatch(event, callback)
            if event.confirmed:
                return True

            while is_active() and not confirmed_event.is_set():
                try:
                    await asyncio.wait_for(client.closed.wait(), timeout=30)
                    break  # connection closed; reconnect
                except asyncio.TimeoutError:
                    pass
            return confirmed_event.is_set()

    async def _dispatch(
        self,
        event: OnchainTxEvent,
        callback: Callable[[OnchainTxEvent], Coroutine[Any, Any, None]],
    ) -> None:
        for q in list(self._queues):
            q.put_nowait(event)
        await callback(event)

    @staticmethod
    async def _fetch_status(
        client: ElectrumClient, txid: str, scripthash: str | None
    ) -> OnchainTxEvent:
        if scripthash:
            try:
                for entry in await client.get_history(scripthash):
                    if entry.tx_hash == txid:
                        return OnchainTxEvent(
                            txid=txid,
                            confirmed=entry.height > 0,
                            height=entry.height if entry.height > 0 else None,
                            fee=entry.fee,
                        )
            except ElectrumError:
                try:
                    for m in await client.get_mempool(scripthash):
                        if m.tx_hash == txid:
                            return OnchainTxEvent(txid=txid, confirmed=False, fee=m.fee)
                    return OnchainTxEvent(txid=txid, confirmed=True)
                except ElectrumError:
                    pass
        return OnchainTxEvent(txid=txid, confirmed=False)


# ---------------------------------------------------------------------------
# Block tracking
# ---------------------------------------------------------------------------


class BlockTracker:
    """
    Subscribes to new block headers via Electrum and dispatches them to
    registered queues.  Per-connection queues can be attached via
    :meth:`register_queue`.  Reconnects automatically on failure.

    Args:
        url: Electrum server URL (e.g. ``ssl://electrum.blockstream.info:50002``).
    """

    def __init__(self, url: str) -> None:
        self.url = url
        self._queues: list[asyncio.Queue[BlockInfo]] = []

    def register_queue(self, queue: "asyncio.Queue[BlockInfo]") -> None:
        """Register a per-connection queue to receive new block events."""
        self._queues.append(queue)

    def unregister_queue(self, queue: "asyncio.Queue[BlockInfo]") -> None:
        """Deregister a per-connection queue."""
        if queue in self._queues:
            self._queues.remove(queue)

    def has_queues(self) -> bool:
        return bool(self._queues)

    async def run(
        self,
        callback: Callable[[BlockInfo], Coroutine[Any, Any, None]],
        is_active: Callable[[], bool],
    ) -> None:
        while is_active():
            try:
                await self._run_once(callback, is_active)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if not is_active():
                    return
                logger.warning(f"BlockTracker: {exc!s}, retrying in 5s")
                await asyncio.sleep(5)

    async def _run_once(
        self,
        callback: Callable[[BlockInfo], Coroutine[Any, Any, None]],
        is_active: Callable[[], bool],
    ) -> None:
        async with ElectrumClient(self.url) as client:

            async def on_header(params: list[Any]) -> None:
                h = params[0]
                event = parse_block_header(h["hex"], h["height"])
                await self._dispatch(event, callback)

            tip = await client.subscribe_headers(on_header)
            await self._dispatch(parse_block_header(tip.hex, tip.height), callback)

            while is_active():
                try:
                    await asyncio.wait_for(client.closed.wait(), timeout=30)
                    break  # connection closed; reconnect
                except asyncio.TimeoutError:
                    pass

    async def _dispatch(
        self,
        event: BlockInfo,
        callback: Callable[[BlockInfo], Coroutine[Any, Any, None]],
    ) -> None:
        for q in list(self._queues):
            q.put_nowait(event)
        await callback(event)
