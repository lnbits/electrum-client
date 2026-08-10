"""
Electrum protocol client (https://github.com/spesmilo/electrum-protocol).

JSON-RPC 2.0 over TCP / SSL (newline-delimited), with request/response
correlation, subscription dispatch, and automatic keepalive pings.
server.version is sent automatically on connect as required by the spec.
"""

from importlib.metadata import PackageNotFoundError, version

from .client import ElectrumClient
from .exceptions import ElectrumError
from .models import (
    UTXO,
    AddressResponse,
    Balance,
    BlockHeader,
    BlockHeaderProof,
    BlockHeaders,
    BlockInfo,
    FeeHistogramEntry,
    FeeResponse,
    HistoryEntry,
    MempoolEntry,
    MerkleProof,
    OnchainAddressEvent,
    OnchainTxEvent,
    ScriptPubKey,
    ScriptSig,
    ServerFeatures,
    Transaction,
    TxIdWithMerkle,
    TxInput,
    TxOutput,
)
from .networks import DEFAULT_NETWORK, network_from_name
from .parsing import (
    address_to_scriptpubkey,
    parse_block_header,
    parse_raw_tx,
    scripthash_from_address,
    scripthash_from_scriptpubkey,
    tx_watch_scripthash,
)
from .trackers import AddressTracker, BlockTracker, TransactionTracker

try:
    __version__ = version("electrum-client")
except PackageNotFoundError:
    __version__ = "0.0.0+unknown"

__all__ = [
    "DEFAULT_NETWORK",
    "UTXO",
    "AddressResponse",
    "AddressTracker",
    "Balance",
    "BlockHeader",
    "BlockHeaderProof",
    "BlockHeaders",
    "BlockInfo",
    "BlockTracker",
    "ElectrumClient",
    "ElectrumError",
    "FeeHistogramEntry",
    "FeeResponse",
    "HistoryEntry",
    "MempoolEntry",
    "MerkleProof",
    "OnchainAddressEvent",
    "OnchainTxEvent",
    "ScriptPubKey",
    "ScriptSig",
    "ServerFeatures",
    "Transaction",
    "TransactionTracker",
    "TxIdWithMerkle",
    "TxInput",
    "TxOutput",
    "address_to_scriptpubkey",
    "network_from_name",
    "parse_block_header",
    "parse_raw_tx",
    "scripthash_from_address",
    "scripthash_from_scriptpubkey",
    "tx_watch_scripthash",
]
