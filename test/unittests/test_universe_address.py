"""Unit tests for :mod:`model.universe_address`.

Pins down the key equality rules the duplicate-address checker relies on:

* ArtNet / FTDI / physical addresses live in disjoint namespaces — an ArtNet
  ``universe_on_device=0`` must not collide with a physical port ``0``.
* Unconfigured protos never conflict with anything (loading a half-initialised
  universe should not block the rest of the show file).
* ``ignore_universe_id`` lets a rename exclude the universe under edit so a
  non-address change does not flag itself as a duplicate.
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace

import proto.UniverseControl_pb2
from model.universe_address import address_key, describe_address, find_conflicting_universe


def _artnet_proto(
    universe_id: int = 0,
    ip: str = "10.0.15.1",
    port: int = 6454,
    universe_on_device: int = 0,
) -> proto.UniverseControl_pb2.Universe:
    return proto.UniverseControl_pb2.Universe(
        id=universe_id,
        remote_location=proto.UniverseControl_pb2.Universe.ArtNet(
            ip_address=ip, port=port, universe_on_device=universe_on_device,
        ),
    )


def _ftdi_proto(
    universe_id: int = 0,
    vendor: int = 0x0403,
    product: int = 0x6001,
    serial: str = "SN-A",
) -> proto.UniverseControl_pb2.Universe:
    return proto.UniverseControl_pb2.Universe(
        id=universe_id,
        ftdi_dongle=proto.UniverseControl_pb2.Universe.USBConfig(
            vendor_id=vendor, product_id=product, serial=serial, device_name="dongle",
        ),
    )


def _physical_proto(universe_id: int = 0, port: int = 0) -> proto.UniverseControl_pb2.Universe:
    return proto.UniverseControl_pb2.Universe(id=universe_id, physical_location=port)


def _fake_universe(uid: int, universe_proto: proto.UniverseControl_pb2.Universe, name: str = "") -> SimpleNamespace:
    """Build the minimum object needed by ``find_conflicting_universe``.

    The real ``Universe`` class emits a broadcaster signal in its constructor,
    which needs a running Qt loop. ``find_conflicting_universe`` only reads
    ``.id`` and ``.universe_proto`` from entries in ``board_configuration.universes``,
    and the warning text in ``describe_address`` reads ``.name`` from the match —
    so a SimpleNamespace is sufficient.
    """
    return SimpleNamespace(id=uid, universe_proto=universe_proto, name=name or f"Universe {uid}")


def _fake_board(*universes: SimpleNamespace) -> SimpleNamespace:
    return SimpleNamespace(universes=list(universes))


class TestAddressKey(unittest.TestCase):
    """Validate the per-kind hash keys produced by :func:`address_key`."""

    def test_artnet_shape_and_equality(self) -> None:
        """Identical ArtNet protos produce equal keys tagged ``artnet``."""
        key_a = address_key(_artnet_proto(ip="10.0.15.1", port=6454, universe_on_device=3))
        key_b = address_key(_artnet_proto(ip="10.0.15.1", port=6454, universe_on_device=3))
        self.assertEqual(key_a, key_b)
        self.assertEqual(key_a[0], "artnet")

    def test_artnet_differs_on_device_universe(self) -> None:
        """Different ``universe_on_device`` values yield different keys."""
        key_a = address_key(_artnet_proto(universe_on_device=0))
        key_b = address_key(_artnet_proto(universe_on_device=1))
        self.assertNotEqual(key_a, key_b)

    def test_ftdi_shape_and_equality(self) -> None:
        """FTDI keys compare on serial number and carry the ``ftdi`` tag."""
        key_a = address_key(_ftdi_proto(serial="SN-A"))
        key_b = address_key(_ftdi_proto(serial="SN-A"))
        key_c = address_key(_ftdi_proto(serial="SN-B"))
        self.assertEqual(key_a, key_b)
        self.assertNotEqual(key_a, key_c)
        self.assertEqual(key_a[0], "ftdi")

    def test_physical_disjoint_from_other_kinds(self) -> None:
        """A physical key never collides with an ArtNet key for the same index."""
        phys = address_key(_physical_proto(port=0))
        art = address_key(_artnet_proto(universe_on_device=0))
        self.assertNotEqual(phys, art)
        self.assertEqual(phys[0], "physical")

    def test_unset_proto_returns_none(self) -> None:
        """A proto with no ``remote_location`` oneof resolves to ``None``."""
        empty = proto.UniverseControl_pb2.Universe(id=5)
        self.assertIsNone(address_key(empty))


class TestFindConflictingUniverse(unittest.TestCase):
    """Exercise :func:`find_conflicting_universe` against representative boards."""

    def test_empty_board_no_conflict(self) -> None:
        """An empty universe list never produces a conflict."""
        board = _fake_board()
        self.assertIsNone(find_conflicting_universe(board, _artnet_proto()))

    def test_artnet_duplicate_detected(self) -> None:
        """A second ArtNet universe using the same address returns the original."""
        existing = _fake_universe(0, _artnet_proto(universe_on_device=0), name="floor")
        board = _fake_board(existing)
        hit = find_conflicting_universe(board, _artnet_proto(universe_id=1, universe_on_device=0))
        self.assertIs(hit, existing)

    def test_ignore_universe_id_excludes_self(self) -> None:
        """Renaming without changing the address must not flag the universe against itself."""
        universe = _fake_universe(7, _artnet_proto(universe_on_device=2))
        board = _fake_board(universe)
        self.assertIsNone(
            find_conflicting_universe(
                board,
                _artnet_proto(universe_id=7, universe_on_device=2),
                ignore_universe_id=7,
            ),
        )

    def test_ignore_universe_id_still_flags_others(self) -> None:
        """``ignore_universe_id`` excludes only self — other duplicates still surface."""
        a = _fake_universe(0, _artnet_proto(universe_on_device=5), name="first")
        b = _fake_universe(1, _artnet_proto(universe_on_device=9), name="second")
        board = _fake_board(a, b)
        hit = find_conflicting_universe(
            board,
            _artnet_proto(universe_id=1, universe_on_device=5),
            ignore_universe_id=1,
        )
        self.assertIs(hit, a)

    def test_cross_kind_does_not_conflict(self) -> None:
        """ArtNet ``universe_on_device=0`` must not collide with physical port 0."""
        existing = _fake_universe(0, _physical_proto(port=0))
        board = _fake_board(existing)
        self.assertIsNone(
            find_conflicting_universe(board, _artnet_proto(universe_on_device=0)),
        )

    def test_ftdi_duplicate_on_serial(self) -> None:
        """FTDI duplicates match on serial number and distinct serials do not collide."""
        existing = _fake_universe(0, _ftdi_proto(serial="DONGLE-1"), name="dongle-a")
        board = _fake_board(existing)
        hit = find_conflicting_universe(
            board, _ftdi_proto(universe_id=1, serial="DONGLE-1"),
        )
        self.assertIs(hit, existing)
        other = find_conflicting_universe(
            board, _ftdi_proto(universe_id=1, serial="DONGLE-2"),
        )
        self.assertIsNone(other)

    def test_unset_candidate_never_conflicts(self) -> None:
        """A half-initialised candidate proto cannot collide with anything."""
        existing = _fake_universe(0, _artnet_proto())
        board = _fake_board(existing)
        empty = proto.UniverseControl_pb2.Universe(id=1)
        self.assertIsNone(find_conflicting_universe(board, empty))


class TestDescribeAddress(unittest.TestCase):
    """Validate the human-readable summaries produced by :func:`describe_address`."""

    def test_artnet_mentions_ip_and_port(self) -> None:
        """ArtNet summaries include the IP, port, and device universe index."""
        text = describe_address(_artnet_proto(ip="192.168.1.5", port=6454, universe_on_device=2))
        self.assertIn("192.168.1.5", text)
        self.assertIn("6454", text)
        self.assertIn("2", text)

    def test_ftdi_mentions_serial(self) -> None:
        """FTDI summaries include the dongle serial number."""
        text = describe_address(_ftdi_proto(serial="SN-XYZ"))
        self.assertIn("SN-XYZ", text)

    def test_physical_mentions_port(self) -> None:
        """Physical summaries include the port number."""
        text = describe_address(_physical_proto(port=3))
        self.assertIn("3", text)

    def test_empty_proto(self) -> None:
        """An unset proto still returns a string, not ``None`` or an exception."""
        self.assertIsInstance(
            describe_address(proto.UniverseControl_pb2.Universe(id=0)),
            str,
        )


if __name__ == "__main__":
    unittest.main()
