"""Unit tests for :class:`model.virtual_filters.universe_vfilter.UniverseVFilter`.

Combines two test styles used elsewhere in this suite:

* :mod:`test_fixture_to_filter_regression` — stub-backed fixtures for cheap,
  deterministic coverage of channel-grouping edge cases.
* :mod:`test_fixture_to_filter` — real OFL fixtures to catch integration
  regressions against the actual OFL schema (RGBW, 16-bit pan/tilt, HSI etc.).

Tests exercise the v-filter's ``_rebuild_io`` signature, its
``instantiate_filters`` expansion into real native filters, and the
drop-vs-default-vs-forward decision tree for unconnected inputs.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
from typing import Any

from ._qapp_setup import setup_qapp, teardown_qapp


def setUpModule() -> None:  # noqa: N802 - unittest hook naming
    """Create the shared ``QApplication`` and freeze cyclic GC for this module."""
    setup_qapp()


def tearDownModule() -> None:  # noqa: N802 - unittest hook naming
    """Re-enable cyclic GC once this module's tests have finished."""
    teardown_qapp()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_scene() -> Any:
    """Return a fresh scene wired to a fresh board configuration."""
    from model import BoardConfiguration, Scene

    show = BoardConfiguration()
    scene = Scene(0, "Test scene", show)
    show._add_scene(scene)
    return scene


def _patch_fixture(board: Any, ofl: Any, *, mode_index: int = 0, start_index: int = 0) -> Any:
    """Construct and register a :class:`UsedFixture`.

    ``UsedFixture.__init__`` emits ``board.broadcaster.add_fixture`` which the board
    configuration listens to, so the fixture is registered automatically and
    :meth:`BoardConfiguration.get_fixture` resolves it by UUID without further setup.
    """
    from model.ofl.fixture import UsedFixture

    return UsedFixture(board, ofl, mode_index, parent_universe=1, start_index=start_index)


# ---------------------------------------------------------------------------
# Stub-fixture tests (fast, deterministic)
# ---------------------------------------------------------------------------


class _ChannelStub:
    """Minimal :class:`FixtureChannel`-shaped stub for grouping-edge-case tests.

    Only carries the attributes the grouping heuristics in
    :func:`build_fixture_filter_graph` look at.
    """

    def __init__(self, name: str, ch_type: Any, template: Any = None, is_fine: bool = False) -> None:
        self.name = name
        self.type = ch_type
        self.channel_template = template
        self.is_fine = is_fine

    @property
    def type_as_list(self) -> list:
        return [self.type]


class _FixtureStub:
    """Minimal :class:`UsedFixture`-shaped stub."""

    def __init__(self, uuid: Any, name: str, channels: list[_ChannelStub]) -> None:
        self.uuid = uuid
        self.name = name
        self.short_name = name[:8]
        self.parent_universe = 1
        self.universe_id = 1
        self.start_index = 0
        self._channels = tuple(channels)

    @property
    def channel_length(self) -> int:
        return len(self._channels)

    @property
    def fixture_channels(self):  # noqa: ANN202
        return self._channels

    def get_fixture_channel(self, index: int):  # noqa: ANN202
        return self._channels[index]


def _make_drgbw_stub(uuid: Any) -> _FixtureStub:
    """Dimmer / Red / Green / Blue / White fixture stub (5 channels, all name-typed)."""
    from model.patching.fixture_channel import FixtureChannelType

    return _FixtureStub(
        uuid=uuid,
        name="GenericDRGBW",
        channels=[
            _ChannelStub("Dimmer", FixtureChannelType.INTENSITY),
            _ChannelStub("Red", FixtureChannelType.RED),
            _ChannelStub("Green", FixtureChannelType.GREEN),
            _ChannelStub("Blue", FixtureChannelType.BLUE),
            _ChannelStub("White", FixtureChannelType.WHITE),
        ],
    )


def _register_stub_as_fixture(board: Any, stub: _FixtureStub) -> None:
    """Teach the board configuration to resolve the stub by UUID."""
    board._fixtures[stub.uuid] = stub


class UniverseVFilterStubbedTests(unittest.TestCase):
    """Stub-backed tests. Fast; do not depend on the OFL fixture library download."""

    def test_factory_returns_concrete_instance(self) -> None:
        """``construct_filter_instance(VFILTER_UNIVERSE)`` must no longer return ``None``."""
        from model.filter import FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance
        from model.virtual_filters.universe_vfilter import UniverseVFilter

        scene = _make_scene()
        f = construct_filter_instance(
            scene=scene, filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE, filter_id="u"
        )
        self.assertIsInstance(f, UniverseVFilter)
        self.assertEqual(f.filter_configurations["fixture-uuid"], "")

    def test_unbound_signature_is_empty(self) -> None:
        """Without a bound fixture the v-filter must expose no terminals."""
        from model.filter import FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance

        scene = _make_scene()
        f = construct_filter_instance(
            scene=scene, filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE, filter_id="u"
        )
        self.assertEqual(f.in_data_types, {})
        self.assertEqual(f.out_data_types, {})
        produced: list = []
        f.instantiate_filters(produced)
        self.assertEqual(produced, [])

    def test_unknown_uuid_does_not_raise_and_stays_inert(self) -> None:
        """A bound but unknown UUID should not raise; the v-filter stays inert."""
        from model.filter import FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance

        scene = _make_scene()
        f = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="u",
            filter_configurations={"fixture-uuid": "00000000-0000-0000-0000-000000000000"},
        )
        self.assertEqual(f.in_data_types, {})
        produced: list = []
        f.instantiate_filters(produced)
        self.assertEqual(produced, [])

    def test_drgbw_input_signature(self) -> None:
        """DRGBW fixture exposes a colour input plus every dimmer-mixin port individually."""
        import uuid as uuid_mod

        from model.filter import DataType, FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance

        scene = _make_scene()
        stub_uuid = uuid_mod.uuid4()
        _register_stub_as_fixture(scene.board_configuration, _make_drgbw_stub(stub_uuid))

        f = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="v",
            filter_configurations={"fixture-uuid": str(stub_uuid)},
        )
        # Dimmer mixin exposes input (16-bit by default), mixin (8-bit), offset (float).
        self.assertEqual(
            set(f.in_data_types.keys()),
            {"color_0", "dimmer_0", "dimmer_0_mixin", "dimmer_0_offset"},
        )
        self.assertEqual(f.in_data_types["color_0"], DataType.DT_COLOR)
        self.assertEqual(f.in_data_types["dimmer_0"], DataType.DT_16_BIT)
        self.assertEqual(f.in_data_types["dimmer_0_mixin"], DataType.DT_8_BIT)
        self.assertEqual(f.in_data_types["dimmer_0_offset"], DataType.DT_DOUBLE)
        # White colour default survives; dimmer ports delegate to adapter, so no defaults.
        self.assertEqual(f.default_values["color_0"], "0.0,0.0,1.0")
        self.assertNotIn("dimmer_0", f.default_values)
        self.assertNotIn("dimmer_0_mixin", f.default_values)

    def test_drgbw_unconnected_inputs_inject_only_colour_default(self) -> None:
        """Only the colour input materialises a default constant; dimmer ports are left unconnected."""
        import uuid as uuid_mod

        from model.filter import FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance

        scene = _make_scene()
        stub_uuid = uuid_mod.uuid4()
        _register_stub_as_fixture(scene.board_configuration, _make_drgbw_stub(stub_uuid))

        f = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="v",
            filter_configurations={"fixture-uuid": str(stub_uuid)},
        )
        produced: list = []
        f.instantiate_filters(produced)
        types = [int(p.filter_type) for p in produced]

        self.assertIn(int(FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT), types)
        self.assertIn(int(FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGBW), types)
        self.assertIn(int(FilterTypeEnumeration.VFILTER_DIMMER_BRIGHTNESS_MIXIN), types)

        # White constant is emitted because colour inputs always default to white.
        constant_color = [p for p in produced if int(p.filter_type) == int(FilterTypeEnumeration.FILTER_CONSTANT_COLOR)]
        self.assertEqual(len(constant_color), 1)
        self.assertEqual(constant_color[0].initial_parameters["value"], "0.0,0.0,1.0")

        # Dimmer mixin's ports are adapter-handled, so no 8/16-bit constant is injected
        # on their behalf by the v-filter (fixing the 16-bit-to-float type mismatch).
        dimmer_mixin = next(
            p for p in produced if int(p.filter_type) == int(FilterTypeEnumeration.VFILTER_DIMMER_BRIGHTNESS_MIXIN)
        )
        self.assertNotIn("input", dimmer_mixin.channel_links)
        self.assertNotIn("mixin", dimmer_mixin.channel_links)
        self.assertNotIn("offset", dimmer_mixin.channel_links)

    def test_adapter_configs_round_trip_and_reset(self) -> None:
        """Setting adapter overrides via the v-filter must reshape the mixin's input types."""
        import uuid as uuid_mod

        from model.filter import DataType, FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance

        scene = _make_scene()
        stub_uuid = uuid_mod.uuid4()
        _register_stub_as_fixture(scene.board_configuration, _make_drgbw_stub(stub_uuid))

        f = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="v",
            filter_configurations={"fixture-uuid": str(stub_uuid)},
        )
        self.assertEqual(f.in_data_types["dimmer_0"], DataType.DT_16_BIT)

        # Override input_method on the dimmer_0 mixin — the dimmer_0 spec's data type
        # must flip to 8-bit, mirroring the mixin's reshaped signature.
        f.set_adapter_configs("dimmer_0", {"input_method": "8bit"})
        self.assertEqual(f.in_data_types["dimmer_0"], DataType.DT_8_BIT)
        stored = f.get_adapter_configs("dimmer_0")
        self.assertEqual(stored, {"input_method": "8bit"})

        # Reset drops the override and the data type reverts to the builder default.
        f.reset_adapter_configs("dimmer_0")
        self.assertEqual(f.in_data_types["dimmer_0"], DataType.DT_16_BIT)
        self.assertEqual(f.get_adapter_configs("dimmer_0"), {})

    def test_drgbw_connected_input_forwards_source(self) -> None:
        """A wired colour input must land as the adapter / mixin's channel_links source."""
        import uuid as uuid_mod

        from model.filter import FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance

        scene = _make_scene()
        stub_uuid = uuid_mod.uuid4()
        _register_stub_as_fixture(scene.board_configuration, _make_drgbw_stub(stub_uuid))

        f = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="v",
            filter_configurations={"fixture-uuid": str(stub_uuid)},
        )
        f.channel_links["color_0"] = "upstream_filter:value"
        produced: list = []
        f.instantiate_filters(produced)

        # DRGBW fixtures have a dimmer channel, which suppresses the colour-brightness
        # mixin insertion — so the colour input lands directly on the RGBW adapter's
        # ``value`` port.
        adapters = [p for p in produced if int(p.filter_type) == int(FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGBW)]
        self.assertEqual(len(adapters), 1)
        self.assertEqual(adapters[0].channel_links.get("value"), "upstream_filter:value")
        # And no default colour constant was emitted on top of the user's source.
        constant_color = [p for p in produced if int(p.filter_type) == int(FilterTypeEnumeration.FILTER_CONSTANT_COLOR)]
        self.assertEqual(constant_color, [])

    def test_rgb_only_fixture_injects_white_and_delegates_brightness(self) -> None:
        """RGB-only fixture: colour brightness mixin inserted; white wins, brightness delegated."""
        import uuid as uuid_mod

        from model.filter import DataType, FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance
        from model.patching.fixture_channel import FixtureChannelType

        scene = _make_scene()
        stub = _FixtureStub(
            uuid=uuid_mod.uuid4(),
            name="GenericRGB",
            channels=[
                _ChannelStub("Red", FixtureChannelType.RED),
                _ChannelStub("Green", FixtureChannelType.GREEN),
                _ChannelStub("Blue", FixtureChannelType.BLUE),
            ],
        )
        _register_stub_as_fixture(scene.board_configuration, stub)

        f = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="v",
            filter_configurations={"fixture-uuid": str(stub.uuid)},
        )
        # Colour brightness mixin exposes two ports: color_in (white default) and
        # brightness (adapter-handled).
        self.assertIn("color_0", f.in_data_types)
        self.assertEqual(f.in_data_types["color_0"], DataType.DT_COLOR)
        self.assertIn("color_0_brightness", f.in_data_types)
        self.assertEqual(f.in_data_types["color_0_brightness"], DataType.DT_8_BIT)
        self.assertEqual(f.default_values.get("color_0"), "0.0,0.0,1.0")
        self.assertNotIn("color_0_brightness", f.default_values)

        produced: list = []
        f.instantiate_filters(produced)
        types = [int(p.filter_type) for p in produced]
        self.assertIn(int(FilterTypeEnumeration.VFILTER_COLOR_GLOBAL_BRIGHTNESS_MIXIN), types)
        # White gets wired into the mixin's color_in via a FILTER_CONSTANT_COLOR;
        # brightness stays unconnected so the mixin's instantiate_filters picks its
        # own global-brightness path.
        mixin = next(
            p for p in produced if int(p.filter_type) == int(FilterTypeEnumeration.VFILTER_COLOR_GLOBAL_BRIGHTNESS_MIXIN)
        )
        self.assertTrue(mixin.channel_links.get("color_in", "").endswith(":value"))
        self.assertNotIn("brightness", mixin.channel_links)

    def test_pan_tilt_fallback_defaults_to_midpoint(self) -> None:
        """Pan / tilt pairs with no explicit OFL default fall back to 50% (32768 for 16-bit).

        Regression guard against two bugs:
          * The Pydantic ``defaultValue = 0`` class default used to shadow every
            semantic fallback with a hardcoded zero. The fix now distinguishes
            "JSON silent" from "JSON explicit 0" via ``model_fields_set``.
          * Pan/tilt channels with no OFL default would otherwise park a moving
            head at its physical limit on show load. 50% keeps the beam centred.
        """
        import uuid as uuid_mod

        from model.filter import DataType, FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance
        from model.patching.fixture_channel import FixtureChannelType

        scene = _make_scene()
        stub = _FixtureStub(
            uuid=uuid_mod.uuid4(),
            name="MovingHead16",
            channels=[
                _ChannelStub("Pan", FixtureChannelType.PAN),
                _ChannelStub("Pan fine", FixtureChannelType.PAN, is_fine=True),
                _ChannelStub("Tilt", FixtureChannelType.TILT),
                _ChannelStub("Tilt fine", FixtureChannelType.TILT, is_fine=True),
            ],
        )
        _register_stub_as_fixture(scene.board_configuration, stub)

        f = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="v",
            filter_configurations={"fixture-uuid": str(stub.uuid)},
        )
        self.assertEqual(f.in_data_types["pan_0"], DataType.DT_16_BIT)
        self.assertEqual(f.in_data_types["tilt_0"], DataType.DT_16_BIT)
        # The stubbed channels have no channel_template (and hence no OFL defaultValue),
        # so both axes should emit the exact 16-bit midpoint.
        self.assertEqual(f.default_values["pan_0"], "32768")
        self.assertEqual(f.default_values["tilt_0"], "32768")

    def test_unconnected_channel_without_default_is_dropped(self) -> None:
        """A direct channel without an OFL default must be stripped from the universe filter."""
        import uuid as uuid_mod

        from model.filter import FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance
        from model.patching.fixture_channel import FixtureChannelType

        scene = _make_scene()
        stub = _FixtureStub(
            uuid=uuid_mod.uuid4(),
            name="GenericWithUndefined",
            channels=[
                _ChannelStub("MysteryEffect", FixtureChannelType.UNDEFINED),
            ],
        )
        _register_stub_as_fixture(scene.board_configuration, stub)

        f = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="v",
            filter_configurations={"fixture-uuid": str(stub.uuid)},
        )
        self.assertEqual(set(f.in_data_types.keys()), {"MysteryEffect"})
        self.assertEqual(f.default_values, {})

        produced: list = []
        f.instantiate_filters(produced)
        universe = next(
            p for p in produced if int(p.filter_type) == int(FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT)
        )
        # The mystery channel was neither connected nor backed by a default — it must
        # not appear as a terminal on the serialised universe filter.
        self.assertNotIn("MysteryEffect", universe.filter_configurations)
        self.assertNotIn("MysteryEffect", universe.in_data_types)


# ---------------------------------------------------------------------------
# Real-OFL integration tests (optional, skipped without network)
# ---------------------------------------------------------------------------


_ORIGINAL_CWD = os.getcwd()
_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "src"))
if os.path.isdir(_SRC_DIR):
    # The OFL loader reads bundled resources via ``utility.resource_path`` which resolves
    # from ``cwd``. Match the convention used by ``test_fixture_to_filter``.
    os.chdir(_SRC_DIR)


class UniverseVFilterRealOflTests(unittest.TestCase):
    """Integration tests over a pinned slice of the OFL fixture library."""

    _fixture_dir: str = ""
    _tmp_cache_dir: str = ""

    @classmethod
    def setUpClass(cls) -> None:
        """Download the OFL fixture library into a per-run temp dir."""
        from controller.utils.fixture_library import ensure_fixture_library

        cls._tmp_cache_dir = tempfile.mkdtemp(prefix="mdmx_vfilter_fixtures_")
        cls._fixture_dir = ensure_fixture_library(cls._tmp_cache_dir)
        if not os.path.isdir(cls._fixture_dir):
            raise unittest.SkipTest(
                f"Failed to download OFL fixture library into {cls._tmp_cache_dir!r}. "
                "Check network connectivity to open-fixture-library.org."
            )

    @classmethod
    def tearDownClass(cls) -> None:
        """Remove the downloaded OFL cache and restore the original working directory."""
        if cls._tmp_cache_dir and os.path.isdir(cls._tmp_cache_dir):
            shutil.rmtree(cls._tmp_cache_dir, ignore_errors=True)
        if _ORIGINAL_CWD and os.getcwd() != _ORIGINAL_CWD:
            os.chdir(_ORIGINAL_CWD)

    def _load_ofl(self, relative_path: str) -> Any:
        from model.ofl.ofl_fixture import OflFixture

        full_path = os.path.join(self._fixture_dir, relative_path)
        with open(full_path, "r", encoding="UTF-8") as f:
            data = json.load(f)
        data["fileName"] = relative_path
        return OflFixture.model_validate(data)

    def _mode_index(self, ofl: Any, mode_name: str) -> int:
        for i, mode in enumerate(ofl.modes):
            if mode.name == mode_name:
                return i
        raise AssertionError(
            f"Mode {mode_name!r} not found; available: {[m.name for m in ofl.modes]}"
        )

    def _make_v_filter(self, fixture_path: str, mode_name: str) -> tuple[Any, Any]:
        """Patch an OFL fixture and return ``(v_filter, fixture)``."""
        from model.filter import FilterTypeEnumeration
        from model.filters.factory import construct_filter_instance

        scene = _make_scene()
        ofl = self._load_ofl(fixture_path)
        mode_idx = self._mode_index(ofl, mode_name)
        fixture = _patch_fixture(scene.board_configuration, ofl, mode_index=mode_idx)
        v_filter = construct_filter_instance(
            scene=scene,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            filter_id="v",
            filter_configurations={"fixture-uuid": str(fixture.uuid)},
        )
        return v_filter, fixture

    def test_rgbw_fixture_has_color_and_dimmer_inputs(self) -> None:
        """A simple RGBWD fixture exposes one colour input + dimmer-mixin ports."""
        from model.filter import DataType

        v_filter, _ = self._make_v_filter(
            "american-dj/saber-spot-rgbw.json", "RGBWD"
        )
        self.assertIn("color_0", v_filter.in_data_types)
        self.assertEqual(v_filter.in_data_types["color_0"], DataType.DT_COLOR)
        # Dimmer mixin's input defaults to 16-bit; mixin port is 8-bit; offset is float.
        self.assertIn("dimmer_0", v_filter.in_data_types)
        self.assertEqual(v_filter.in_data_types["dimmer_0"], DataType.DT_16_BIT)
        self.assertIn("dimmer_0_mixin", v_filter.in_data_types)
        self.assertEqual(v_filter.in_data_types["dimmer_0_mixin"], DataType.DT_8_BIT)
        self.assertIn("dimmer_0_offset", v_filter.in_data_types)
        self.assertEqual(v_filter.in_data_types["dimmer_0_offset"], DataType.DT_DOUBLE)

    def test_rgbw_fixture_instantiates_adapter_dimmer_and_universe(self) -> None:
        """The RGBW + dimmer chain must expand into an RGBW adapter, dimmer mixin, and universe."""
        from model.filter import FilterTypeEnumeration

        v_filter, _ = self._make_v_filter(
            "american-dj/saber-spot-rgbw.json", "RGBWD"
        )
        produced: list = []
        v_filter.instantiate_filters(produced)
        types = [int(p.filter_type) for p in produced]

        self.assertEqual(types.count(int(FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGBW)), 1)
        self.assertEqual(types.count(int(FilterTypeEnumeration.VFILTER_DIMMER_BRIGHTNESS_MIXIN)), 1)
        self.assertEqual(types.count(int(FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT)), 1)

    def test_pan_tilt_16bit_fixture_exposes_axis_inputs(self) -> None:
        """A 16-bit pan/tilt moving head exposes pan_0 / tilt_0 DT_16_BIT inputs."""
        from model.filter import DataType, FilterTypeEnumeration

        v_filter, _ = self._make_v_filter(
            "varytec/hero-wash-340fx-rgbw-zoom.json", "16-channel"
        )
        self.assertIn("pan_0", v_filter.in_data_types)
        self.assertIn("tilt_0", v_filter.in_data_types)
        self.assertEqual(v_filter.in_data_types["pan_0"], DataType.DT_16_BIT)
        self.assertEqual(v_filter.in_data_types["tilt_0"], DataType.DT_16_BIT)

        produced: list = []
        v_filter.instantiate_filters(produced)
        split_types = [p for p in produced if int(p.filter_type) == int(FilterTypeEnumeration.FILTER_ADAPTER_16BIT_TO_DUAL_8BIT)]
        # Two 16-to-8-bit splits: one for pan+pan-fine, one for tilt+tilt-fine.
        self.assertEqual(len(split_types), 2)


if __name__ == "__main__":
    unittest.main()
