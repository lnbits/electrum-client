import hashlib
import struct

import pytest
from embit.networks import NETWORKS
from embit.script import Script

from electrum_client.models import Transaction, TxOutput
from electrum_client.parsing import (
    address_to_scriptpubkey,
    parse_block_header,
    parse_raw_tx,
    scripthash_from_address,
    scripthash_from_scriptpubkey,
    tx_watch_scripthash,
)

# A deterministic mainnet P2WPKH scriptPubKey/address pair, derived directly
# from embit (the ground-truth script/address codec this package wraps)
# rather than a hand-copied vector.
_P2WPKH_WITNESS_PROGRAM = bytes(range(20))
P2WPKH_SCRIPTPUBKEY = b"\x00\x14" + _P2WPKH_WITNESS_PROGRAM
P2WPKH_ADDRESS = Script(P2WPKH_SCRIPTPUBKEY).address(NETWORKS["main"])


def varint(n: int) -> bytes:
    assert n < 0xFD
    return bytes([n])


def build_coinbase_tx(pubkey_hash: bytes, value_sats: int) -> bytes:
    """Assemble a minimal non-segwit coinbase transaction from scratch."""
    coinbase_script = bytes.fromhex("04ffff001d0104")
    p2pkh_script = b"\x76\xa9\x14" + pubkey_hash + b"\x88\xac"

    tx = struct.pack("<I", 1)  # version
    tx += varint(1)  # 1 input
    tx += b"\x00" * 32  # prevout txid
    tx += struct.pack("<I", 0xFFFFFFFF)  # prevout index
    tx += varint(len(coinbase_script)) + coinbase_script
    tx += struct.pack("<I", 0xFFFFFFFF)  # sequence
    tx += varint(1)  # 1 output
    tx += struct.pack("<Q", value_sats)
    tx += varint(len(p2pkh_script)) + p2pkh_script
    tx += struct.pack("<I", 0)  # locktime
    return tx


def build_block_header(
    version: int,
    prev_hash: bytes,
    merkle_root: bytes,
    timestamp: int,
    bits: int,
    nonce: int,
) -> bytes:
    return (
        struct.pack("<I", version)
        + prev_hash[::-1]
        + merkle_root[::-1]
        + struct.pack("<I", timestamp)
        + struct.pack("<I", bits)
        + struct.pack("<I", nonce)
    )


def test_scripthash_from_scriptpubkey():
    spk = P2WPKH_SCRIPTPUBKEY
    expected = hashlib.sha256(spk).digest()[::-1].hex()
    assert scripthash_from_scriptpubkey(spk) == expected


def test_address_to_scriptpubkey_p2wpkh():
    assert address_to_scriptpubkey(P2WPKH_ADDRESS) == P2WPKH_SCRIPTPUBKEY


def test_address_to_scriptpubkey_p2pkh_genesis_address():
    # Well-known genesis-block coinbase payout address.
    address = "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
    pubkey_hash = bytes.fromhex("62e907b15cbf27d5425399ebf6f0fb50ebb88f18")
    expected = b"\x76\xa9\x14" + pubkey_hash + b"\x88\xac"
    assert address_to_scriptpubkey(address) == expected


def test_address_to_scriptpubkey_invalid_raises():
    with pytest.raises(ValueError, match="Invalid address"):
        address_to_scriptpubkey("not-a-bitcoin-address")


def test_scripthash_from_address_matches_scriptpubkey_hash():
    spk = address_to_scriptpubkey(P2WPKH_ADDRESS)
    assert scripthash_from_address(P2WPKH_ADDRESS) == scripthash_from_scriptpubkey(spk)


def test_parse_raw_tx_coinbase():
    pubkey_hash = bytes(range(20))
    raw = build_coinbase_tx(pubkey_hash, 5_000_000_000)
    raw_hex = raw.hex()

    tx = parse_raw_tx(raw_hex)

    assert tx.hex == raw_hex
    assert tx.version == 1
    assert tx.locktime == 0
    assert tx.size == len(raw)
    assert tx.vsize == len(raw)  # not segwit
    assert tx.weight == len(raw) * 4  # not segwit
    assert tx.txid == hashlib.sha256(hashlib.sha256(raw).digest()).digest()[::-1].hex()

    assert len(tx.vin) == 1
    assert tx.vin[0].coinbase == "04ffff001d0104"
    assert tx.vin[0].txid is None
    assert tx.vin[0].sequence == 0xFFFFFFFF

    assert len(tx.vout) == 1
    out = tx.vout[0]
    assert out.n == 0
    assert out.value == 50.0
    assert out.scriptPubKey.type == "pubkeyhash"
    expected_address = Script(b"\x76\xa9\x14" + pubkey_hash + b"\x88\xac").address(
        NETWORKS["main"]
    )
    assert out.scriptPubKey.address == expected_address


def test_parse_block_header():
    prev_hash = hashlib.sha256(b"prev").digest()
    merkle_root = hashlib.sha256(b"merkle").digest()
    header = build_block_header(
        version=536870912,
        prev_hash=prev_hash,
        merkle_root=merkle_root,
        timestamp=1700000000,
        bits=0x1D00FFFF,
        nonce=42,
    )
    header_hex = header.hex()

    info = parse_block_header(header_hex, height=123)

    assert info.height == 123
    assert info.version == 536870912
    assert info.prev_hash == prev_hash.hex()
    assert info.merkle_root == merkle_root.hex()
    assert info.timestamp == 1700000000
    assert info.bits == "1d00ffff"
    assert info.nonce == 42
    expected_hash = hashlib.sha256(hashlib.sha256(header).digest()).digest()[::-1].hex()
    assert info.hash == expected_hash


def test_tx_watch_scripthash_skips_nulldata_outputs():
    spendable_spk = P2WPKH_SCRIPTPUBKEY.hex()
    tx = Transaction(
        txid="00" * 32,
        version=1,
        locktime=0,
        vin=[],
        vout=[
            TxOutput(
                value=0,
                n=0,
                scriptPubKey={"hex": "6a026869", "type": "nulldata", "address": None},
            ),
            TxOutput(
                value=1.0,
                n=1,
                scriptPubKey={
                    "hex": spendable_spk,
                    "type": "witness_v0_keyhash",
                    "address": P2WPKH_ADDRESS,
                },
            ),
        ],
        size=100,
        vsize=100,
        weight=400,
        hex="00",
    )
    assert tx_watch_scripthash(tx) == scripthash_from_scriptpubkey(P2WPKH_SCRIPTPUBKEY)


def test_tx_watch_scripthash_no_spendable_outputs():
    tx = Transaction(
        txid="00" * 32,
        version=1,
        locktime=0,
        vin=[],
        vout=[
            TxOutput(
                value=0,
                n=0,
                scriptPubKey={"hex": "6a026869", "type": "nulldata", "address": None},
            )
        ],
        size=100,
        vsize=100,
        weight=400,
        hex="00",
    )
    assert tx_watch_scripthash(tx) is None
