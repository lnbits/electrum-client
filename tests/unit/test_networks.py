import pytest
from embit.networks import NETWORKS

from electrum_client.networks import DEFAULT_NETWORK, network_from_name


def test_default_network_is_mainnet():
    assert DEFAULT_NETWORK == NETWORKS["main"]


def test_network_from_name_known():
    assert network_from_name("test") == NETWORKS["test"]


def test_network_from_name_unknown_raises():
    with pytest.raises(ValueError, match="Unknown network"):
        network_from_name("not-a-network")
