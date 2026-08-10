from embit.networks import NETWORKS

DEFAULT_NETWORK = NETWORKS["main"]


def network_from_name(name: str) -> dict:
    """Look up an embit network dict (see embit.networks.NETWORKS) by name."""
    try:
        return NETWORKS[name]
    except KeyError as exc:
        raise ValueError(
            f"Unknown network {name!r}, expected one of {list(NETWORKS)}"
        ) from exc
