from electrum_client.models import (
    BlockHeaderProof,
    HistoryEntry,
    OnchainAddressEvent,
    ServerFeatures,
)


def test_server_features_allows_extra_fields():
    features = ServerFeatures.parse_obj(
        {
            "genesis_hash": "abc",
            "server_version": "ElectrumX 1.16",
            "some_future_field": "should not raise",
        }
    )
    assert features.genesis_hash == "abc"
    assert features.server_version == "ElectrumX 1.16"


def test_server_features_defaults():
    features = ServerFeatures.parse_obj({})
    assert features.pruning is None
    assert features.hash_function == "sha256d"
    assert features.hosts == {}


def test_block_header_proof_roundtrip():
    proof = BlockHeaderProof.parse_obj(
        {"branch": ["aa", "bb"], "header": "deadbeef", "root": "cafebabe"}
    )
    assert proof.branch == ["aa", "bb"]


def test_onchain_address_event_txids():
    event = OnchainAddressEvent(
        address="bc1q...",
        confirmed=1000,
        unconfirmed=0,
        history=[
            HistoryEntry(tx_hash="a" * 64, height=100),
            HistoryEntry(tx_hash="b" * 64, height=0, fee=500),
        ],
    )
    assert event.txids == ["a" * 64, "b" * 64]


def test_onchain_address_event_defaults():
    event = OnchainAddressEvent(address="bc1q...", confirmed=0, unconfirmed=0)
    assert event.history == []
    assert event.history_error is None
    assert event.txids == []
