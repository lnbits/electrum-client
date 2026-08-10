import asyncio

import pytest

from .helpers import (
    FULCRUM_HOST,
    FULCRUM_PORT,
    ensure_wallet,
    mine_blocks,
    wait_for_electrs,
    wait_for_fulcrum,
)

ELECTRS_HOST = "localhost"
ELECTRS_PORT = 19001

__all__ = ["ELECTRS_HOST", "ELECTRS_PORT", "FULCRUM_HOST", "FULCRUM_PORT"]


@pytest.fixture(scope="session", autouse=True)
async def regtest_setup():
    """Create the bitcoind wallet and mine coinbase maturity blocks once per
    session, then wait for both electrs and fulcrum to catch up."""
    ensure_wallet()
    height = mine_blocks(150)
    await asyncio.gather(wait_for_electrs(height), wait_for_fulcrum(height))
    yield


@pytest.fixture(scope="module", autouse=True)
async def wait_after_electrum_tests():
    yield
    await asyncio.sleep(1)
