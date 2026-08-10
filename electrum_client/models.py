from typing import Any

from pydantic import BaseModel

# ---------------------------------------------------------------------------
# Response models
# ---------------------------------------------------------------------------


class Balance(BaseModel):
    confirmed: int
    unconfirmed: int


class HistoryEntry(BaseModel):
    tx_hash: str
    height: int
    fee: int | None = None  # present for mempool entries


class MempoolEntry(BaseModel):
    tx_hash: str
    height: int
    fee: int


class UTXO(BaseModel):
    tx_hash: str
    tx_pos: int
    height: int
    value: int  # satoshis


class BlockHeader(BaseModel):
    height: int
    hex: str


class BlockHeaderProof(BaseModel):
    """Returned by get_block_header when cp_height > 0."""

    branch: list[str]
    header: str
    root: str


class BlockHeaders(BaseModel):
    count: int
    hex: str
    max: int


class MerkleProof(BaseModel):
    block_height: int
    merkle: list[str]
    pos: int


class TxIdWithMerkle(BaseModel):
    tx_hash: str
    merkle: list[str]


class FeeHistogramEntry(BaseModel):
    fee_rate: float
    vsize: float


class ServerFeatures(BaseModel):
    class Config:
        extra = "allow"

    genesis_hash: str = ""
    protocol_max: str = ""
    protocol_min: str = ""
    server_version: str = ""
    pruning: int | None = None
    hash_function: str = "sha256d"
    hosts: dict[str, Any] = {}


class ScriptSig(BaseModel):
    hex: str


class ScriptPubKey(BaseModel):
    hex: str
    type: str
    address: str | None = None


class TxInput(BaseModel):
    txid: str | None = None
    vout: int | None = None
    scriptSig: ScriptSig | None = None  # noqa: N815
    sequence: int
    coinbase: str | None = None


class TxOutput(BaseModel):
    value: float
    n: int
    scriptPubKey: ScriptPubKey  # noqa: N815


class Transaction(BaseModel):
    txid: str
    version: int
    locktime: int
    vin: list[TxInput]
    vout: list[TxOutput]
    size: int
    vsize: int
    weight: int
    hex: str


class FeeResponse(BaseModel):
    estimates: dict[str, float]
    histogram: list[FeeHistogramEntry]


class AddressResponse(BaseModel):
    balance: Balance
    history: list[HistoryEntry]
    history_error: str | None = None


class BlockInfo(BaseModel):
    height: int
    hash: str
    timestamp: int
    version: int
    bits: str
    nonce: int
    prev_hash: str
    merkle_root: str


# ---------------------------------------------------------------------------
# Tracker events
# ---------------------------------------------------------------------------


class OnchainAddressEvent(BaseModel):
    address: str
    confirmed: int  # satoshis
    unconfirmed: int  # satoshis
    history: list[HistoryEntry] = []
    history_error: str | None = None

    @property
    def txids(self) -> list[str]:
        return [e.tx_hash for e in self.history]


class OnchainTxEvent(BaseModel):
    txid: str
    confirmed: bool
    height: int | None = None
    fee: int | None = None
