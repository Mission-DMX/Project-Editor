"""Helpers for comparing and describing universe output addresses.

Two universes conflict when they target the same downstream output. The identity
of an output is kind-dependent (ArtNet triple, FTDI dongle serial, or physical
mainboard port). The universe's internal ``id`` is not part of the output
address — it is a show-file-local handle.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import proto.UniverseControl_pb2
    from model import BoardConfiguration, Universe


AddressKey = tuple | None


def address_key(universe_proto: proto.UniverseControl_pb2.Universe) -> AddressKey:
    """Return a hashable identity for the proto's active output location.

    Uses the same ArtNet → FTDI → physical precedence as ``Universe.location``
    so the key reflects what will actually be transmitted. Returns ``None``
    when no location is configured; callers must treat ``None`` as "no
    conflict" rather than matching another ``None``.
    """
    remote = universe_proto.remote_location
    if remote.ip_address != "":
        return ("artnet", remote.ip_address, remote.port, remote.universe_on_device)
    ftdi = universe_proto.ftdi_dongle
    if ftdi.vendor_id != 0 or ftdi.product_id != 0 or ftdi.serial != "":
        return ("ftdi", ftdi.vendor_id, ftdi.product_id, ftdi.serial)
    if universe_proto.HasField("physical_location"):
        return ("physical", universe_proto.physical_location)
    return None


def find_conflicting_universe(
    board_configuration: BoardConfiguration,
    candidate_proto: proto.UniverseControl_pb2.Universe,
    *,
    ignore_universe_id: int | None = None,
) -> Universe | None:
    """Return a universe already claiming ``candidate_proto``'s output address.

    ``ignore_universe_id`` lets rename callers exclude the universe being
    edited so changing unrelated fields does not flag it against itself.
    """
    key = address_key(candidate_proto)
    if key is None:
        return None
    for universe in board_configuration.universes:
        if ignore_universe_id is not None and universe.id == ignore_universe_id:
            continue
        if address_key(universe.universe_proto) == key:
            return universe
    return None


def describe_address(universe_proto: proto.UniverseControl_pb2.Universe) -> str:
    """Short human-readable description of the proto's output address."""
    key = address_key(universe_proto)
    if key is None:
        return "no address"
    kind = key[0]
    if kind == "artnet":
        _, ip, port, dev_univ = key
        return f"ArtNet {ip}:{port} / device universe {dev_univ}"
    if kind == "ftdi":
        _, vendor, product, serial = key
        return f"FTDI {vendor:#06x}:{product:#06x} serial {serial!r}"
    if kind == "physical":
        return f"physical port {key[1]}"
    return str(key)
