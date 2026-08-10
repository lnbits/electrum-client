"""
Helpers for driving the regtest bitcoind container (started via
docker/regtest/docker-compose.yml) from the test suite.
"""

import asyncio
import json
from subprocess import PIPE, Popen, TimeoutExpired

import httpx
from loguru import logger

from electrum_client import ElectrumClient

BITCOIND_CONTAINER = "electrum-client-bitcoind"
docker_bitcoin_cli = ["docker", "exec", BITCOIND_CONTAINER, "bitcoin-cli", "-regtest"]

ELECTRS_HTTP = "http://localhost:3002"
FULCRUM_HOST = "localhost"
FULCRUM_PORT = 50001


def run_cmd(cmd: list[str]) -> str:
    timeout = 30
    process = Popen(cmd, stdout=PIPE, stderr=PIPE)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except TimeoutExpired:
        process.kill()
        stdout, stderr = process.communicate()
        logger.error(f"timeout command: {cmd}, output: {stdout}, error: {stderr}")
        raise
    output = stdout.decode("utf-8").strip()
    error = stderr.decode("utf-8").strip()
    if process.returncode != 0:
        raise RuntimeError(f"command failed: {cmd}\nstdout: {output}\nstderr: {error}")
    return output


def run_cmd_json(cmd: list[str]) -> dict:
    output = run_cmd(cmd)
    return json.loads(output) if output else {}


def ensure_wallet() -> None:
    """The `bitcoind-init` compose service already creates+loads the
    `regtest` wallet (to mine the block electrs needs to leave IBD), so
    this only has to handle the wallet not existing yet."""
    try:
        run_cmd([*docker_bitcoin_cli, "createwallet", "regtest"])
    except RuntimeError:
        try:
            run_cmd([*docker_bitcoin_cli, "loadwallet", "regtest"])
        except RuntimeError:
            pass  # already loaded


def bitcoin_height() -> int:
    return run_cmd_json([*docker_bitcoin_cli, "getblockchaininfo"])["blocks"]


def mine_blocks(n: int = 1) -> int:
    """Mine n blocks and return the new chain height."""
    run_cmd([*docker_bitcoin_cli, "-generate", str(n)])
    return bitcoin_height()


def new_address() -> str:
    return run_cmd([*docker_bitcoin_cli, "getnewaddress", "", "bech32"])


def get_scriptpubkey(address: str) -> bytes:
    info = run_cmd_json([*docker_bitcoin_cli, "getaddressinfo", address])
    return bytes.fromhex(info["scriptPubKey"])


def send_to_address(address: str, sats: int) -> str:
    btc = f"{sats * 1e-8:.8f}"
    return run_cmd([*docker_bitcoin_cli, "sendtoaddress", address, btc])


async def wait_for_electrs(height: int, timeout: float = 30.0) -> None:
    """Poll electrs HTTP until it has indexed up to `height`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    async with httpx.AsyncClient() as http:
        while loop.time() < deadline:
            try:
                r = await http.get(f"{ELECTRS_HTTP}/blocks/tip/height", timeout=2)
                if int(r.text) >= height:
                    return
            except Exception:
                logger.debug("electrs not ready yet")
            await asyncio.sleep(0.25)
    raise TimeoutError(f"electrs did not reach height {height} within {timeout}s")


async def wait_for_fulcrum(height: int, timeout: float = 30.0) -> None:
    """Poll fulcrum (over the Electrum protocol itself) until it has indexed
    up to `height`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        try:
            async with ElectrumClient(
                f"tcp://{FULCRUM_HOST}:{FULCRUM_PORT}", ping_interval=0
            ) as client:
                if await client.get_height() >= height:
                    return
        except Exception:
            logger.debug("fulcrum not ready yet")
        await asyncio.sleep(0.25)
    raise TimeoutError(f"fulcrum did not reach height {height} within {timeout}s")
