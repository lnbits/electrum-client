import hashlib
import struct

from embit.script import Script
from embit.transaction import Transaction as EmbitTransaction

from .models import BlockInfo, ScriptPubKey, ScriptSig, Transaction, TxInput, TxOutput
from .networks import DEFAULT_NETWORK


def scripthash_from_scriptpubkey(scriptpubkey: bytes) -> str:
    """Electrum script hash: SHA-256 of scriptPubKey, byte-reversed to hex."""
    return hashlib.sha256(scriptpubkey).digest()[::-1].hex()


def address_to_scriptpubkey(address: str) -> bytes:
    """Convert a Bitcoin address (P2PKH/P2SH/P2WPKH/P2WSH/P2TR) to scriptPubKey."""
    try:
        script = Script.from_address(address)
    except Exception as exc:
        raise ValueError(f"Invalid address: {address!r}") from exc
    if script is None:
        raise ValueError(f"Invalid address: {address!r}")
    return script.data


def scripthash_from_address(address: str) -> str:
    return scripthash_from_scriptpubkey(address_to_scriptpubkey(address))


_SCRIPT_TYPE_NAMES = {
    "p2pkh": "pubkeyhash",
    "p2sh": "scripthash",
    "p2wpkh": "witness_v0_keyhash",
    "p2wsh": "witness_v0_scripthash",
    "p2tr": "witness_v1_taproot",
}


def _scriptpubkey_info(spk: bytes, network: dict) -> tuple[str, str | None]:
    """Return (type, address_or_None) for a scriptPubKey."""
    n = len(spk)
    # P2PK (not classified by embit)
    if n in (35, 67) and spk[-1] == 0xAC:
        return "pubkey", None
    # OP_RETURN (not classified by embit)
    if n >= 1 and spk[0] == 0x6A:
        return "nulldata", None

    script = Script(spk)
    script_type = script.script_type()
    if script_type is None:
        return "nonstandard", None
    return _SCRIPT_TYPE_NAMES[script_type], script.address(network)


def parse_block_header(header_hex: str, height: int) -> BlockInfo:
    """Parse an 80-byte block header hex string into a BlockInfo model."""
    data = bytes.fromhex(header_hex)
    version = struct.unpack_from("<I", data, 0)[0]
    prev_hash = data[4:36][::-1].hex()
    merkle_root = data[36:68][::-1].hex()
    timestamp = struct.unpack_from("<I", data, 68)[0]
    bits = format(struct.unpack_from("<I", data, 72)[0], "08x")
    nonce = struct.unpack_from("<I", data, 76)[0]
    block_hash = hashlib.sha256(hashlib.sha256(data).digest()).digest()[::-1].hex()
    return BlockInfo(
        height=height,
        hash=block_hash,
        timestamp=timestamp,
        version=version,
        bits=bits,
        nonce=nonce,
        prev_hash=prev_hash,
        merkle_root=merkle_root,
    )


def parse_raw_tx(hex_str: str, network: dict | None = None) -> Transaction:
    """Parse a raw transaction hex string into a Transaction model."""
    network = network or DEFAULT_NETWORK
    data = bytes.fromhex(hex_str)
    tx = EmbitTransaction.parse(data)

    vin: list[TxInput] = []
    for inp in tx.vin:
        if inp.txid == b"\x00" * 32 and inp.vout == 0xFFFFFFFF:
            vin.append(
                TxInput(sequence=inp.sequence, coinbase=inp.script_sig.data.hex())
            )
        else:
            vin.append(
                TxInput(
                    txid=inp.txid.hex(),
                    vout=inp.vout,
                    scriptSig=ScriptSig(hex=inp.script_sig.data.hex()),
                    sequence=inp.sequence,
                )
            )

    vout: list[TxOutput] = []
    for n_out, out in enumerate(tx.vout):
        spk_type, address = _scriptpubkey_info(out.script_pubkey.data, network)
        vout.append(
            TxOutput(
                value=round(out.value / 1e8, 8),
                n=n_out,
                scriptPubKey=ScriptPubKey(
                    hex=out.script_pubkey.data.hex(), type=spk_type, address=address
                ),
            )
        )

    if tx.is_segwit:
        # base (non-witness) size = full size minus the segwit marker/flag
        # (2 bytes) and each input's witness stack
        witness_bytes = sum(len(inp.witness.serialize()) for inp in tx.vin)
        base_size = len(data) - 2 - witness_bytes
        weight = base_size * 3 + len(data)
        vsize = (weight + 3) // 4
    else:
        weight = len(data) * 4
        vsize = len(data)

    return Transaction(
        txid=tx.txid().hex(),
        version=tx.version,
        locktime=tx.locktime,
        vin=vin,
        vout=vout,
        size=len(data),
        vsize=vsize,
        weight=weight,
        hex=hex_str,
    )


def tx_watch_scripthash(tx: Transaction) -> str | None:
    """Return the scripthash of the first spendable output, used to subscribe
    for confirmation notifications."""
    for out in tx.vout:
        if out.scriptPubKey.type != "nulldata":
            return scripthash_from_scriptpubkey(bytes.fromhex(out.scriptPubKey.hex))
    return None
