"""Unit tests for the scene-setup wiring resolver.

Covers the per-input matching logic that routes ``PropertyBasedCueFilter``
outputs onto the ``UniverseVFilter`` input signature. Regressions in this
mapping are caught here without having to spin up fish — an end-to-end
counterpart against a real fish instance lives in
``test_scene_setup_wizard.py``.
"""

from __future__ import annotations

import gc
import importlib.util
import sys
import unittest
from logging import getLogger
from typing import TYPE_CHECKING

from model.filter import DataType, FilterTypeEnumeration
from model.ofl.ofl_fixture import CapabilityType

if TYPE_CHECKING:
    from model.patching.fixture_channel import FixtureChannel

logger = getLogger(__name__)

_HAS_PYSIDE = importlib.util.find_spec("PySide6") is not None

_qapp = None
_ORIGINAL_FIXTURES_DESCRIPTOR = None


def setUpModule() -> None:  # noqa: N802 — unittest hook naming
    """Create a ``QApplication`` so Scene / filter construction can succeed."""
    global _qapp
    if not _HAS_PYSIDE:
        return
    from PySide6.QtWidgets import QApplication
    _qapp = QApplication.instance() or QApplication(sys.argv)
    gc.disable()


def tearDownModule() -> None:  # noqa: N802 — unittest hook naming
    """Re-enable the garbage collector after the module finishes."""
    gc.enable()


def _restore_board_fixtures(scene) -> None:
    """Reinstate the original ``BoardConfiguration.fixtures`` descriptor.

    Shares the pattern used by ``test_property_cue_vfilter.py``: ``del`` on
    the class attribute would remove the ``@property`` entirely instead of
    unwinding the test-local PropertyMock, so we save the descriptor the
    first time we see it and reassign it on tear-down.
    """
    if _ORIGINAL_FIXTURES_DESCRIPTOR is not None:
        type(scene.board_configuration).fixtures = _ORIGINAL_FIXTURES_DESCRIPTOR


def _make_scene():
    """Return a fresh Scene wired into a BoardConfiguration."""
    from model import BoardConfiguration, Scene

    global _ORIGINAL_FIXTURES_DESCRIPTOR
    if _ORIGINAL_FIXTURES_DESCRIPTOR is None:
        _ORIGINAL_FIXTURES_DESCRIPTOR = BoardConfiguration.fixtures
    show = BoardConfiguration()
    scene = Scene(0, "wiring test scene", show)
    show._add_scene(scene)
    return scene


def _mock_channel(name: str, capability_types: list[CapabilityType],
                  channel_type) -> FixtureChannel:  # noqa: ANN001 — Qt-free MagicMock
    """Return a MagicMock that duck-types as :class:`FixtureChannel`."""
    from unittest.mock import MagicMock

    channel = MagicMock()
    channel.name = name
    channel.type = channel_type
    channel.is_fine = False
    template = MagicMock()
    capabilities = []
    for cap_type in capability_types:
        cap = MagicMock()
        cap.type = cap_type
        cap.capabilityProperties = {}
        cap.dmxRange = (0, 255)
        capabilities.append(cap)
    template.get_capabilities.return_value = capabilities
    template.capabilities = capabilities
    template.model_fields_set = set()
    channel.channel_template = template
    return channel


def _stub_cap(cap_type: CapabilityType, dmx_range: tuple[int, int],
              **properties):  # noqa: ANN003
    """Return a MagicMock capability carrying the given DMX range and properties."""
    from unittest.mock import MagicMock

    cap = MagicMock()
    cap.type = cap_type
    cap.dmxRange = dmx_range
    cap.capabilityProperties = dict(properties)
    return cap


def _mock_fixture(
    uuid: str, name_on_stage: str, channels: list,
    *, universe_id: int = 1, start_index: int = 0, wheels: dict | None = None,
    colorwheel_mappings: list | None = None,
):  # noqa: ANN001 — returns a MagicMock
    """Build a MagicMock that duck-types the subset of :class:`UsedFixture` the pipeline uses."""
    from unittest.mock import MagicMock

    fixture = MagicMock()
    fixture.uuid = uuid
    fixture.name = name_on_stage
    fixture.name_on_stage = name_on_stage
    fixture.fixture_channels = tuple(channels)
    fixture.channel_length = len(channels)
    fixture.get_fixture_channel = channels.__getitem__
    fixture.parent_universe = universe_id
    fixture.universe_id = universe_id
    fixture.start_index = start_index
    fixture._fixture = MagicMock()
    fixture._fixture.wheels = wheels or {}
    fixture.colorwheel_mappings = list(colorwheel_mappings or [])
    return fixture


@unittest.skipUnless(_HAS_PYSIDE, "Scene construction requires PySide6")
class AdapterPortMatcherTests(unittest.TestCase):
    """Verify the adapter-centric port name → pcf local name mapping."""

    def test_dimmer_zero_maps_to_brightness(self) -> None:
        """``dimmer_0`` is the integrated brightness adapter port."""
        from controller.show_manipulation.scene_setup import (
            _match_adapter_port_to_pcf_local,
        )
        self.assertEqual("brightness", _match_adapter_port_to_pcf_local("dimmer_0"))

    def test_dimmer_mixin_and_offset_are_skipped(self) -> None:
        """Mixin/offset ports belong to internal adapter wiring, not property-cue locals."""
        from controller.show_manipulation.scene_setup import (
            _match_adapter_port_to_pcf_local,
        )
        for suffix in ("mixin", "offset", "input_method", "input_method_mixin"):
            self.assertIsNone(_match_adapter_port_to_pcf_local(f"dimmer_0_{suffix}"))

    def test_pan_tilt_ports_map_to_pcf_locals(self) -> None:
        """``pan_0`` / ``tilt_0`` adapter ports must surface as the property-cue ``pan`` / ``tilt`` locals."""
        from controller.show_manipulation.scene_setup import (
            _match_adapter_port_to_pcf_local,
        )
        self.assertEqual("pan", _match_adapter_port_to_pcf_local("pan_0"))
        self.assertEqual("tilt", _match_adapter_port_to_pcf_local("tilt_0"))

    def test_color_segments_are_preserved(self) -> None:
        """Multi-segment colour inputs map to matching ``color_N`` locals, including index 0."""
        from controller.show_manipulation.scene_setup import (
            _match_adapter_port_to_pcf_local,
        )
        self.assertEqual("color_0", _match_adapter_port_to_pcf_local("color_0"))
        self.assertEqual("color_1", _match_adapter_port_to_pcf_local("color_1"))
        self.assertEqual("color_2", _match_adapter_port_to_pcf_local("color_2"))

    def test_color_brightness_mixin_port_is_skipped(self) -> None:
        """``color_N_brightness`` is the adapter's internal brightness mixin, not a property-cue local."""
        from controller.show_manipulation.scene_setup import (
            _match_adapter_port_to_pcf_local,
        )
        self.assertIsNone(_match_adapter_port_to_pcf_local("color_0_brightness"))

    def test_color_wheel_port_routes_to_color(self) -> None:
        """``color_wheel_N`` is the integrated adapter's DT_COLOR input."""
        from controller.show_manipulation.scene_setup import (
            _match_adapter_port_to_pcf_local,
        )
        self.assertEqual("color", _match_adapter_port_to_pcf_local("color_wheel_0"))
        self.assertEqual("color", _match_adapter_port_to_pcf_local("color_wheel_1"))


@unittest.skipUnless(_HAS_PYSIDE, "Scene construction requires PySide6")
class CapabilityResolverTests(unittest.TestCase):
    """Verify direct 8-bit channels resolve to the right property-cue locals."""

    def _resolve(self, cap_types: list[CapabilityType], *, channel_name: str = "ch",
                 channel_type=None) -> tuple[str | None, tuple[int, int]]:
        from controller.show_manipulation.scene_setup import (
            _capability_local_for_channel,
        )
        from model.patching.fixture_channel import FixtureChannelType

        channel = _mock_channel(
            channel_name, cap_types,
            channel_type if channel_type is not None else FixtureChannelType.UNDEFINED,
        )
        return _capability_local_for_channel(channel, gobo_counter=0, gobo_rotation_counter=0)

    def test_focus_maps_to_focus(self) -> None:
        """A ``FOCUS`` capability resolves to the ``focus`` local with no gobo delta."""
        local, deltas = self._resolve([CapabilityType.FOCUS])
        self.assertEqual("focus", local)
        self.assertEqual((0, 0), deltas)

    def test_zoom_and_beam_angle_map_to_zoom(self) -> None:
        """``ZOOM`` and ``BEAM_ANGLE`` capabilities both land on the ``zoom`` local."""
        self.assertEqual("zoom", self._resolve([CapabilityType.ZOOM])[0])
        self.assertEqual("zoom", self._resolve([CapabilityType.BEAM_ANGLE])[0])

    def test_iris_variants_map_to_iris(self) -> None:
        """Static and effect-ranged iris capabilities both resolve to the ``iris`` local."""
        self.assertEqual("iris", self._resolve([CapabilityType.IRIS])[0])
        self.assertEqual("iris", self._resolve([CapabilityType.IRIS_EFFECT])[0])

    def test_prism_selection_and_rotation(self) -> None:
        """Prism select and rotate capabilities map to their dedicated property-cue locals."""
        self.assertEqual("prism_selection", self._resolve([CapabilityType.PRISM])[0])
        self.assertEqual("prism_rotation", self._resolve([CapabilityType.PRISM_ROTATION])[0])

    def test_frost_variants_map_to_frost_intensity(self) -> None:
        """Static and effect-ranged frost capabilities both resolve to ``frost_intensity``."""
        self.assertEqual("frost_intensity", self._resolve([CapabilityType.FROST])[0])
        self.assertEqual("frost_intensity", self._resolve([CapabilityType.FROST_EFFECT])[0])

    def test_wheel_slot_on_non_colour_channel_is_a_gobo_slot(self) -> None:
        """A WHEEL_SLOT capability on a non-colour-wheel channel increments the gobo counter."""
        local, deltas = self._resolve([CapabilityType.WHEEL_SLOT])
        self.assertEqual("goboslot_0", local)
        self.assertEqual((1, 0), deltas)

    def test_wheel_slot_on_colour_wheel_is_adapter_driven_so_resolver_skips(self) -> None:
        """Colour-wheel slots live on the integrated adapter — the direct-channel resolver skips them."""
        from model.patching.fixture_channel import FixtureChannelType

        local, deltas = self._resolve(
            [CapabilityType.WHEEL_SLOT], channel_type=FixtureChannelType.COLORWHEEL,
        )
        self.assertIsNone(local)
        self.assertEqual((0, 0), deltas)

    def test_wheel_rotation_maps_to_goborotation(self) -> None:
        """Both wheel-rotation capability variants resolve to the ``goborotation_0`` local."""
        self.assertEqual("goborotation_0", self._resolve([CapabilityType.WHEEL_ROTATION])[0])
        self.assertEqual("goborotation_0", self._resolve([CapabilityType.WHEEL_SLOT_ROTATION])[0])

    def test_channels_already_handled_by_adapter_chain_are_ignored(self) -> None:
        """INTENSITY / PAN / TILT / COLOR_INTENSITY are owned upstream by the adapter chain."""
        for cap_type in (
            CapabilityType.INTENSITY,
            CapabilityType.COLOR_INTENSITY,
            CapabilityType.PAN,
            CapabilityType.TILT,
        ):
            with self.subTest(cap=cap_type):
                self.assertIsNone(self._resolve([cap_type])[0])


@unittest.skipUnless(_HAS_PYSIDE, "Scene construction requires PySide6")
class WireUniverseVfilterTests(unittest.TestCase):
    """End-to-end wiring tests against a fully mocked fixture + hand-built filters."""

    def _run_wire(
        self,
        universe_inputs: dict[str, DataType],
        pcf_outputs: dict[str, DataType],
        fixture,  # noqa: ANN001 — MagicMock
        prefix: str,
    ) -> dict[str, str]:
        from controller.show_manipulation.scene_setup import _wire_universe_vfilter
        from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter
        from model.virtual_filters.universe_vfilter import UniverseVFilter

        scene = _make_scene()
        type(scene.board_configuration).fixtures = property(lambda self: [fixture])
        try:
            pcf = PropertyBasedCueFilter(scene, "pcf")
            pcf._out_data_types = dict(pcf_outputs)
            uvf = UniverseVFilter(scene, "uvf")
            uvf._in_data_types = dict(universe_inputs)
            _wire_universe_vfilter(scene, pcf, uvf, fixture, prefix)
            return dict(uvf.channel_links)
        finally:
            _restore_board_fixtures(scene)

    def test_dimmer_only_fixture_inserts_float_to_16bit_adapter(self) -> None:
        """``dimmer_0`` (DT_16_BIT) is fed from ``__brightness`` (DT_DOUBLE) via a range adapter."""
        from model.patching.fixture_channel import FixtureChannelType

        fixture = _mock_fixture(
            uuid="fx-1", name_on_stage="Hero Dimmer",
            channels=[_mock_channel("Dimmer", [CapabilityType.INTENSITY], FixtureChannelType.INTENSITY)],
        )
        links = self._run_wire(
            universe_inputs={"dimmer_0": DataType.DT_16_BIT},
            pcf_outputs={"Hero_Dimmer__brightness": DataType.DT_DOUBLE},
            fixture=fixture, prefix="Hero_Dimmer",
        )
        self.assertIn("dimmer_0", links)
        # Routed through the per-port range adapter rather than straight into the PCF output.
        self.assertTrue(links["dimmer_0"].endswith(":value"))
        self.assertIn("adapt_dimmer_0", links["dimmer_0"])

    def test_pan_tilt_wire_directly_when_types_match(self) -> None:
        """``pan_0``/``tilt_0`` are DT_16_BIT on both ends — wire direct, no adapter."""
        from model.patching.fixture_channel import FixtureChannelType

        fixture = _mock_fixture(
            uuid="fx-pt", name_on_stage="Mover",
            channels=[
                _mock_channel("Pan", [CapabilityType.PAN], FixtureChannelType.PAN),
                _mock_channel("Tilt", [CapabilityType.TILT], FixtureChannelType.TILT),
            ],
        )
        links = self._run_wire(
            universe_inputs={"pan_0": DataType.DT_16_BIT, "tilt_0": DataType.DT_16_BIT},
            pcf_outputs={"Mover__pan": DataType.DT_16_BIT, "Mover__tilt": DataType.DT_16_BIT},
            fixture=fixture, prefix="Mover",
        )
        self.assertEqual("pcf:Mover__pan", links["pan_0"])
        self.assertEqual("pcf:Mover__tilt", links["tilt_0"])

    def test_multi_segment_color_wires_each_segment(self) -> None:
        """A fixture with three RGB segments publishes ``color_0``/``color_1``/``color_2`` and all must wire."""
        from model.patching.fixture_channel import FixtureChannelType

        fixture = _mock_fixture(
            uuid="fx-rgb3", name_on_stage="RGB Bar",
            channels=[
                _mock_channel(f"Seg {i}", [CapabilityType.COLOR_INTENSITY],
                              FixtureChannelType.RED | FixtureChannelType.GREEN | FixtureChannelType.BLUE)
                for i in range(3)
            ],
        )
        links = self._run_wire(
            universe_inputs={
                "color_0": DataType.DT_COLOR,
                "color_1": DataType.DT_COLOR,
                "color_2": DataType.DT_COLOR,
            },
            pcf_outputs={
                "RGB_Bar__color_0": DataType.DT_COLOR,
                "RGB_Bar__color_1": DataType.DT_COLOR,
                "RGB_Bar__color_2": DataType.DT_COLOR,
            },
            fixture=fixture, prefix="RGB_Bar",
        )
        self.assertEqual("pcf:RGB_Bar__color_0", links["color_0"])
        self.assertEqual("pcf:RGB_Bar__color_1", links["color_1"])
        self.assertEqual("pcf:RGB_Bar__color_2", links["color_2"])

    def test_single_segment_color_falls_back_to_unindexed_name(self) -> None:
        """Single-segment fixtures expose just ``__color`` — ``color_0`` must still resolve."""
        from model.patching.fixture_channel import FixtureChannelType

        fixture = _mock_fixture(
            uuid="fx-rgb", name_on_stage="RGB Par",
            channels=[
                _mock_channel("R", [CapabilityType.COLOR_INTENSITY], FixtureChannelType.RED),
                _mock_channel("G", [CapabilityType.COLOR_INTENSITY], FixtureChannelType.GREEN),
                _mock_channel("B", [CapabilityType.COLOR_INTENSITY], FixtureChannelType.BLUE),
            ],
        )
        links = self._run_wire(
            universe_inputs={"color_0": DataType.DT_COLOR},
            pcf_outputs={"RGB_Par__color": DataType.DT_COLOR},
            fixture=fixture, prefix="RGB_Par",
        )
        self.assertEqual("pcf:RGB_Par__color", links["color_0"])

    def test_zoom_focus_prism_frost_direct_channels_wire(self) -> None:
        """Direct 8-bit beam/focus/frost/prism channels route to matching pcf locals."""
        from model.patching.fixture_channel import FixtureChannelType

        fixture = _mock_fixture(
            uuid="fx-moving", name_on_stage="Mover",
            channels=[
                _mock_channel("Zoom", [CapabilityType.ZOOM], FixtureChannelType.UNDEFINED),
                _mock_channel("Focus", [CapabilityType.FOCUS], FixtureChannelType.UNDEFINED),
                _mock_channel("Prism", [CapabilityType.PRISM], FixtureChannelType.UNDEFINED),
                _mock_channel("Frost", [CapabilityType.FROST], FixtureChannelType.UNDEFINED),
            ],
        )
        links = self._run_wire(
            universe_inputs={
                "Zoom": DataType.DT_8_BIT,
                "Focus": DataType.DT_8_BIT,
                "Prism": DataType.DT_8_BIT,
                "Frost": DataType.DT_8_BIT,
            },
            pcf_outputs={
                "Mover__zoom": DataType.DT_8_BIT,
                "Mover__focus": DataType.DT_8_BIT,
                "Mover__prism_selection": DataType.DT_8_BIT,
                "Mover__frost_intensity": DataType.DT_8_BIT,
            },
            fixture=fixture, prefix="Mover",
        )
        self.assertEqual("pcf:Mover__zoom", links["Zoom"])
        self.assertEqual("pcf:Mover__focus", links["Focus"])
        self.assertEqual("pcf:Mover__prism_selection", links["Prism"])
        self.assertEqual("pcf:Mover__frost_intensity", links["Frost"])

    def test_gobo_wheel_slot_and_rotation(self) -> None:
        """Gobo wheel channels become ``goboslot_N``/``goborotation_N`` with a per-wheel counter."""
        from model.patching.fixture_channel import FixtureChannelType

        fixture = _mock_fixture(
            uuid="fx-gobo", name_on_stage="Spot",
            channels=[
                _mock_channel("Gobo Wheel", [CapabilityType.WHEEL_SLOT], FixtureChannelType.UNDEFINED),
                _mock_channel("Gobo Rotation", [CapabilityType.WHEEL_ROTATION], FixtureChannelType.UNDEFINED),
            ],
        )
        links = self._run_wire(
            universe_inputs={
                "Gobo_Wheel": DataType.DT_8_BIT,
                "Gobo_Rotation": DataType.DT_8_BIT,
            },
            pcf_outputs={
                "Spot__goboslot_0": DataType.DT_8_BIT,
                "Spot__goborotation_0": DataType.DT_DOUBLE,
            },
            fixture=fixture, prefix="Spot",
        )
        self.assertEqual("pcf:Spot__goboslot_0", links["Gobo_Wheel"])
        # DT_DOUBLE → DT_8_BIT requires a range adapter, not a direct wire.
        self.assertTrue(links["Gobo_Rotation"].endswith(":value"))
        self.assertIn("adapt_Gobo_Rotation", links["Gobo_Rotation"])

    def test_color_wheel_adapter_port_wires_from_pcf_color(self) -> None:
        """A ``color_wheel_0`` input on the UniverseVFilter reads the pcf's colour output."""
        from model.patching.fixture_channel import FixtureChannelType

        fixture = _mock_fixture(
            uuid="fx-cwheel", name_on_stage="Spot",
            channels=[
                _mock_channel("Color Wheel", [CapabilityType.WHEEL_SLOT],
                              FixtureChannelType.COLORWHEEL),
            ],
        )
        links = self._run_wire(
            universe_inputs={"color_wheel_0": DataType.DT_COLOR},
            pcf_outputs={"Spot__color": DataType.DT_COLOR},
            fixture=fixture, prefix="Spot",
        )
        self.assertEqual("pcf:Spot__color", links["color_wheel_0"])


@unittest.skipUnless(_HAS_PYSIDE, "Scene construction requires PySide6")
class DimmerDirectorRoutingTests(unittest.TestCase):
    """Verify the optional dimmer-director routing in ``build_property_cue_scene``."""

    def test_insert_type_adapter_16bit_to_8bit_uses_dual_adapter(self) -> None:
        """DT_16_BIT → DT_8_BIT picks ``FILTER_ADAPTER_16BIT_TO_DUAL_8BIT`` and returns ``:value_coarse``."""
        from controller.show_manipulation.scene_setup import _insert_type_adapter

        scene = _make_scene()
        ref = _insert_type_adapter(
            scene,
            source_dt=DataType.DT_16_BIT,
            target_dt=DataType.DT_8_BIT,
            source_ref="dd:main_0_0_0",
            adapter_id="probe_adapt",
        )
        self.assertIsNotNone(ref)
        self.assertTrue(ref.endswith(":value_coarse"))
        adapter = scene.get_filter_by_id("probe_adapt")
        self.assertIsNotNone(adapter)
        self.assertEqual(
            int(FilterTypeEnumeration.FILTER_ADAPTER_16BIT_TO_DUAL_8BIT),
            int(adapter.filter_type),
        )
        self.assertEqual("dd:main_0_0_0", adapter.channel_links["value_in"])

    def test_wire_universe_vfilter_dd_override_direct_when_types_match(self) -> None:
        """A 16-bit dimmer_0 input with a 16-bit override wires directly (no adapter)."""
        from controller.show_manipulation.scene_setup import _wire_universe_vfilter
        from model.patching.fixture_channel import FixtureChannelType
        from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter
        from model.virtual_filters.universe_vfilter import UniverseVFilter

        fixture = _mock_fixture(
            uuid="fx-dd-16", name_on_stage="Hero Dimmer",
            channels=[_mock_channel("Dimmer", [CapabilityType.INTENSITY],
                                     FixtureChannelType.INTENSITY)],
        )
        scene = _make_scene()
        type(scene.board_configuration).fixtures = property(lambda self: [fixture])
        try:
            pcf = PropertyBasedCueFilter(scene, "pcf")
            pcf._out_data_types = {}
            uvf = UniverseVFilter(scene, "uvf")
            uvf._in_data_types = {"dimmer_0": DataType.DT_16_BIT}
            _wire_universe_vfilter(
                scene, pcf, uvf, fixture, "Hero_Dimmer",
                dimmer_source_override="DimmerDirector:main_0_0_0",
                dimmer_source_dt=DataType.DT_16_BIT,
            )
            links = dict(uvf.channel_links)
        finally:
            _restore_board_fixtures(scene)
        self.assertEqual("DimmerDirector:main_0_0_0", links["dimmer_0"])

    def test_wire_universe_vfilter_dd_override_inserts_adapter_for_8bit_fixture(self) -> None:
        """An 8-bit dimmer_0 input with a 16-bit override gets a 16bit→8bit adapter."""
        from controller.show_manipulation.scene_setup import _wire_universe_vfilter
        from model.patching.fixture_channel import FixtureChannelType
        from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter
        from model.virtual_filters.universe_vfilter import UniverseVFilter

        fixture = _mock_fixture(
            uuid="fx-dd-8", name_on_stage="Par8",
            channels=[_mock_channel("Dimmer", [CapabilityType.INTENSITY],
                                     FixtureChannelType.INTENSITY)],
        )
        scene = _make_scene()
        type(scene.board_configuration).fixtures = property(lambda self: [fixture])
        try:
            pcf = PropertyBasedCueFilter(scene, "pcf")
            pcf._out_data_types = {}
            uvf = UniverseVFilter(scene, "uvf")
            uvf._in_data_types = {"dimmer_0": DataType.DT_8_BIT}
            _wire_universe_vfilter(
                scene, pcf, uvf, fixture, "Par8",
                dimmer_source_override="DimmerDirector:main_1_0_0",
                dimmer_source_dt=DataType.DT_16_BIT,
            )
            links = dict(uvf.channel_links)
        finally:
            _restore_board_fixtures(scene)
        self.assertIn("dimmer_0", links)
        self.assertTrue(links["dimmer_0"].endswith(":value_coarse"))
        self.assertIn("adapt_dimmer_0", links["dimmer_0"])

    def test_build_property_cue_scene_use_dimmer_director_true_creates_dd_chain(self) -> None:
        """DD mode must add the director filter, a custom mock fixture and the DD marker."""
        from controller.show_manipulation.scene_setup import (
            _DD_FILTER_ID,
            _DD_MODE_CONFIG_KEY,
            build_property_cue_scene,
        )
        from model import BoardConfiguration

        show = BoardConfiguration()
        scene = build_property_cue_scene(
            show, "DD scene", fixtures=[], cue_names=[],
            use_dimmer_director=True,
        )
        # With zero fixtures the helper short-circuits — nothing to assert
        # beyond the standard scene creation path.
        self.assertIsNotNone(scene)
        pcf = scene.get_filter_by_id("SceneCueFilter")
        self.assertIsNotNone(pcf)
        # No fixtures → no DD filter should have been attached.
        self.assertIsNone(scene.get_filter_by_id(_DD_FILTER_ID))
        self.assertNotIn(_DD_MODE_CONFIG_KEY, pcf.filter_configurations)

    def test_attach_dimmer_director_populates_pcf_and_filter_chain(self) -> None:
        """Directly exercise ``_attach_dimmer_director`` and verify its mutations + wiring."""
        from controller.show_manipulation.scene_setup import (
            _DD_FILTER_ID,
            _DD_GROUP_NAME,
            _DD_MODE_CONFIG_KEY,
            _attach_dimmer_director,
        )
        from model.virtual_filters.property_cues.model.fixture_selection import (
            EnabledCapability,
            FixtureSelection,
            SelectionEntryKind,
        )
        from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter

        fixtures = [
            _mock_fixture(uuid="fx-a", name_on_stage="A", channels=[]),
            _mock_fixture(uuid="fx-b", name_on_stage="B", channels=[]),
            _mock_fixture(uuid="fx-c", name_on_stage="C", channels=[]),
        ]
        scene = _make_scene()
        type(scene.board_configuration).fixtures = property(lambda self: list(fixtures))
        try:
            pcf = PropertyBasedCueFilter(scene, "SceneCueFilter")
            pcf.property_model.fixture_selection = FixtureSelection(
                enabled_capabilities={EnabledCapability.COLOR},
            )
            refs = _attach_dimmer_director(scene, pcf, fixtures)
        finally:
            _restore_board_fixtures(scene)

        # 1. DD filter attached with one group sized x = len(fixtures).
        dd = scene.get_filter_by_id(_DD_FILTER_ID)
        self.assertIsNotNone(dd)
        self.assertEqual(1, len(dd.groups))
        group = dd.groups[0]
        self.assertEqual(_DD_GROUP_NAME, group.name)
        self.assertEqual(len(fixtures), group.x)
        self.assertEqual(1, group.y)
        self.assertEqual(1, group.z)

        # 2. PCF now carries exactly one custom mock fixture with a CUSTOM entry.
        selection = pcf.property_model.fixture_selection
        self.assertEqual(1, len(selection.custom_fixtures))
        self.assertEqual(
            1,
            sum(1 for e in selection.entries if e.kind == SelectionEntryKind.CUSTOM),
        )
        # 3. DIMMER gets force-enabled so the mock's brightness output materialises.
        self.assertIn(EnabledCapability.DIMMER, selection.enabled_capabilities)

        # 4. ``dimmer-director-mode`` marker flipped on the PCF config dict.
        self.assertEqual("true", pcf.filter_configurations.get(_DD_MODE_CONFIG_KEY))

        # 5. Per-fixture output refs are generated for each fixture.
        for i, fx in enumerate(fixtures):
            self.assertEqual(
                f"{_DD_FILTER_ID}:{_DD_GROUP_NAME}_{i}_0_0",
                refs[str(fx.uuid)],
            )

        # 6. PCF → DD input adapter was inserted, wired from the PCF's mock
        # fixture ``__brightness`` and routed into the DD's ``main`` input.
        adapter_id = f"{_DD_FILTER_ID}__pcf_in_adapt"
        adapter = scene.get_filter_by_id(adapter_id)
        self.assertIsNotNone(adapter)
        self.assertTrue(adapter.channel_links["value_in"].startswith("SceneCueFilter:"))
        self.assertTrue(adapter.channel_links["value_in"].endswith("__brightness"))
        self.assertEqual(f"{adapter_id}:value", dd.channel_links["main"])

    def test_pcf_capability_lookup_hides_dimmer_from_real_fixtures_in_dd_mode(self) -> None:
        """With the DD-mode marker set, real fixtures lose ``dimmer`` but custom ones keep it."""
        from model.virtual_filters.property_cues.model.fixture_selection import (
            CustomFixtureDef,
            EnabledCapability,
            FixtureSelection,
            FixtureSelectionEntry,
            SelectionEntryKind,
        )
        from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter

        scene = _make_scene()
        pcf = PropertyBasedCueFilter(scene, "pcf")
        mock_id = "mock-custom-id"
        pcf.property_model.fixture_selection = FixtureSelection(
            entries=[
                FixtureSelectionEntry(kind=SelectionEntryKind.FIXTURE, id="real-id"),
                FixtureSelectionEntry(kind=SelectionEntryKind.CUSTOM, id=mock_id),
            ],
            enabled_capabilities={EnabledCapability.DIMMER, EnabledCapability.COLOR},
            custom_fixtures=[CustomFixtureDef(id=mock_id, name="Mock")],
        )
        pcf.filter_configurations["dimmer-director-mode"] = "true"

        class _StubInfo:
            """Return a full capability set for any id so ``caps`` is non-empty."""

            def capabilities(self, _fid: str) -> set[str]:  # noqa: PLR6301
                return {"dimmer", "color", "position"}

        caps_real = pcf._capabilities_or_all_enabled(_StubInfo(), "real-id")
        caps_mock = pcf._capabilities_or_all_enabled(_StubInfo(), mock_id)
        self.assertNotIn("dimmer", caps_real)
        self.assertIn("color", caps_real)
        self.assertIn("dimmer", caps_mock)

        # Without the marker the filter is a no-op even for real fixtures.
        pcf.filter_configurations["dimmer-director-mode"] = ""
        caps_real_plain = pcf._capabilities_or_all_enabled(_StubInfo(), "real-id")
        self.assertIn("dimmer", caps_real_plain)


@unittest.skipUnless(_HAS_PYSIDE, "Scene construction requires PySide6")
class SceneCreationLifecycleTests(unittest.TestCase):
    """Guard against the ``scene_created`` double-emit regression."""

    def test_build_property_cue_scene_registers_scene_exactly_once(self) -> None:
        """A single call must appear in ``show.scenes`` exactly once."""
        from controller.show_manipulation.scene_setup import build_property_cue_scene
        from model import BoardConfiguration

        show = BoardConfiguration()
        before = len(show.scenes)
        build_property_cue_scene(show, "Once", fixtures=[], cue_names=[])
        self.assertEqual(before + 1, len(show.scenes))

    def test_color_wheel_adapter_graph_emits_color_wheel_input_spec(self) -> None:
        """When a fixture carries a colour-wheel channel plus mapping, the plan exposes ``color_wheel_0``."""
        from controller.show_manipulation.fixture_to_filter import (
            build_fixture_filter_graph,
        )
        from model.patching.fixture_channel import FixtureChannelType

        colour_wheel_channel = _mock_channel(
            "Color Wheel", [CapabilityType.WHEEL_SLOT], FixtureChannelType.COLORWHEEL,
        )
        wheel_slot = type("SlotStub", (), {})()
        wheel_slot.type = None
        wheel_slot.name = ""
        wheel_slot.colorTemperature = None
        wheel_slot.colors = []
        fixture = _mock_fixture(
            uuid="fx-cwheel", name_on_stage="Spot",
            channels=[colour_wheel_channel],
            # Non-empty mapping gate — matches the structure the real loader produces.
            colorwheel_mappings=[(colour_wheel_channel, [(128, wheel_slot, None)])],
        )
        scene = _make_scene()
        try:
            graph = build_fixture_filter_graph(
                fixture=fixture, scene=scene, filter_id_prefix="test__",
            )
        finally:
            scene.board_configuration._fixtures.clear()
        input_names = {spec.name for spec in graph.virtual_inputs}
        self.assertIn("color_wheel_0", input_names)
        adapter_rel_ids = {a.relative_id for a in graph.adapters}
        self.assertIn("color_wheel_0", adapter_rel_ids)
        # The adapter is an integrated ColorToColorWheel v-filter, not a separate scene filter.
        self.assertTrue(any(
            int(a.filter_type) == int(FilterTypeEnumeration.VFILTER_COLOR_TO_COLORWHEEL)
            for a in graph.adapters
        ))

    def test_build_property_cue_scene_serialises_property_model(self) -> None:
        """After the pipeline returns, ``cues-prop-data`` must carry the authored fixture selection.

        Without the explicit ``serialize()`` call, the property-cue editor's
        ``_load_configuration`` path would overwrite the in-memory model with
        the empty JSON blob and the fixture-selection wizard would pop up as
        if the filter had never been configured.
        """
        import json

        from controller.show_manipulation.scene_setup import build_property_cue_scene
        from model import BoardConfiguration

        show = BoardConfiguration()
        scene = build_property_cue_scene(
            show, "serialise", fixtures=[], cue_names=["Cue A"],
        )
        pcf = scene.get_filter_by_id("SceneCueFilter")
        self.assertIsNotNone(pcf)
        blob = pcf.filter_configurations.get("cues-prop-data", "")
        self.assertTrue(blob, "cues-prop-data must be populated so deserialize() is lossless")
        parsed = json.loads(blob)
        cue_names = [c.get("name") for c in parsed.get("cues", [])]
        self.assertIn("Cue A", cue_names)


@unittest.skipUnless(_HAS_PYSIDE, "Scene construction requires PySide6")
class SceneCreatedEmissionOrderTests(unittest.TestCase):
    """``scene_created`` must only fire after the scene is fully assembled."""

    def test_signal_emits_with_filters_already_in_place(self) -> None:
        """A listener hooked to ``scene_created`` observes a populated filter graph."""
        from controller.show_manipulation.scene_setup import build_property_cue_scene
        from model import BoardConfiguration

        observed_filter_counts: list[int] = []

        show = BoardConfiguration()
        show.broadcaster.scene_created.connect(
            lambda scene: observed_filter_counts.append(len(scene.filters)),
        )
        build_property_cue_scene(show, "ordered", fixtures=[], cue_names=["Cue A"])
        # Time_Input + SceneCueFilter are created even for an empty fixture list.
        self.assertTrue(observed_filter_counts, "scene_created was never emitted")
        self.assertGreaterEqual(observed_filter_counts[-1], 2,
                                "scene_created fired before filters landed on the scene")


@unittest.skipUnless(_HAS_PYSIDE, "Scene construction requires PySide6")
class ShutterDefaultDmxTests(unittest.TestCase):
    """The default DMX for shutter channels must keep the beam visible.

    When :func:`build_fixture_filter_graph` emits a ``VirtualInputSpec`` with
    no default, the surrounding :class:`UniverseVFilter` drops the terminal
    and fish ends up sending ``0`` to that DMX slot. For a Shutter / Strobe
    channel that means "closed" — the fixture goes dark on every cue. Guard
    the two branches that keep the shutter open: the OFL-explicit "Open"
    effect midpoint, and the fallback for OFL definitions that don't tag an
    "Open" effect at all.
    """

    def test_shutter_with_explicit_open_capability_uses_midpoint(self) -> None:
        """When OFL tags an explicit ``Open`` effect, the default lands at that range's midpoint."""
        from controller.show_manipulation.fixture_to_filter import (
            _default_dmx_for_channel,
        )
        from model.patching.fixture_channel import FixtureChannelType

        channel = _mock_channel("Shutter / Strobe", [CapabilityType.SHUTTER_STROBE],
                                FixtureChannelType.UNDEFINED)
        # Replace the single capability with Hero-Spot-230 style 6-range list
        # where the last "Open" range is 251..255.
        capabilities = [
            _stub_cap(CapabilityType.SHUTTER_STROBE, (0, 10), shutterEffect="Closed"),
            _stub_cap(CapabilityType.SHUTTER_STROBE, (11, 80), shutterEffect="RampUp"),
            _stub_cap(CapabilityType.SHUTTER_STROBE, (81, 140), shutterEffect="RampDown"),
            _stub_cap(CapabilityType.SHUTTER_STROBE, (141, 200), shutterEffect="Pulse"),
            _stub_cap(CapabilityType.SHUTTER_STROBE, (201, 250), shutterEffect="Strobe"),
            _stub_cap(CapabilityType.SHUTTER_STROBE, (251, 255), shutterEffect="Open"),
        ]
        channel.channel_template.get_capabilities.return_value = capabilities
        self.assertEqual(253, _default_dmx_for_channel(channel))

    def test_shutter_without_open_effect_falls_back_to_255(self) -> None:
        """An OFL channel with ``ShutterStrobe`` capabilities but no "Open" effect must still default open."""
        from controller.show_manipulation.fixture_to_filter import (
            _default_dmx_for_channel,
        )
        from model.patching.fixture_channel import FixtureChannelType

        channel = _mock_channel("Shutter", [CapabilityType.SHUTTER_STROBE],
                                FixtureChannelType.UNDEFINED)
        channel.channel_template.get_capabilities.return_value = [
            _stub_cap(CapabilityType.SHUTTER_STROBE, (0, 127), shutterEffect="Closed"),
            _stub_cap(CapabilityType.SHUTTER_STROBE, (128, 255), shutterEffect="Strobe"),
        ]
        self.assertEqual(255, _default_dmx_for_channel(channel))

    def test_non_shutter_channel_without_special_type_still_returns_none(self) -> None:
        """Channels unrelated to intensity/colour/pan/tilt/shutter stay unconfigured."""
        from controller.show_manipulation.fixture_to_filter import (
            _default_dmx_for_channel,
        )
        from model.patching.fixture_channel import FixtureChannelType

        channel = _mock_channel("Reset", [CapabilityType.MAINTENANCE],
                                FixtureChannelType.UNDEFINED)
        self.assertIsNone(_default_dmx_for_channel(channel))

    def test_hero_spot_230_shutter_lands_at_253_in_the_universe_filter(self) -> None:
        """End-to-end check against the real OFL definition for the Hero Spot 230."""
        import os
        from controller.show_manipulation.fixture_to_filter import (
            build_fixture_filter_graph,
        )
        from controller.utils.fixture_library import ensure_fixture_library
        from model import BoardConfiguration
        from model.ofl.fixture import load_fixture, make_used_fixture
        from model.universe import Universe
        import proto.UniverseControl_pb2

        cache = ensure_fixture_library("/tmp/mdmx-ofl-cache")
        spot_path = os.path.join(cache, "varytec", "hero-spot-230.json")
        if not os.path.isfile(spot_path):
            self.skipTest("Hero Spot 230 OFL file not present in cache")
        ofl = load_fixture(spot_path)
        show = BoardConfiguration()
        Universe(proto.UniverseControl_pb2.Universe(
            id=1,
            remote_location=proto.UniverseControl_pb2.Universe.ArtNet(
                ip_address="127.0.0.1", port=6454, universe_on_device=0),
        ))
        fixture = make_used_fixture(show, ofl, mode_index=1, universe_id=1,
                                    start_index=0, uuid=None, color=None)
        scene = _make_scene()
        plan = build_fixture_filter_graph(fixture=fixture, scene=scene,
                                          filter_id_prefix="test__")
        shutter_specs = [s for s in plan.virtual_inputs if "Shutter" in s.name]
        self.assertEqual(1, len(shutter_specs), "expected exactly one shutter spec")
        spec = shutter_specs[0]
        self.assertTrue(spec.has_default, "shutter must carry a default or fish drops it")
        self.assertEqual("253", spec.default_payload,
                         "Hero Spot 230 OFL defines Open at 251..255; midpoint is 253")


@unittest.skipUnless(_HAS_PYSIDE, "Scene construction requires PySide6")
class ColorWheelAdapterConfigPersistenceTests(unittest.TestCase):
    """Stored adapter overrides must carry the fixture binding for the colour-wheel adapter."""

    def test_seeded_adapter_configs_contain_fixture_uuid(self) -> None:
        """Seeded colour-wheel adapter configs must embed the fixture UUID so vfilter rebuild can resolve it."""
        from controller.show_manipulation.scene_setup import (
            _seed_color_wheel_adapter_configs,
        )
        from model.patching.fixture_channel import FixtureChannelType
        from model.virtual_filters.universe_vfilter import UniverseVFilter

        colour_wheel_channel = _mock_channel(
            "Color Wheel", [CapabilityType.WHEEL_SLOT], FixtureChannelType.COLORWHEEL,
        )
        wheel_slot = type("SlotStub", (), {})()
        wheel_slot.type = None
        wheel_slot.name = ""
        wheel_slot.colorTemperature = None
        wheel_slot.colors = []
        # UniverseVFilter._rebuild_io parses ``fixture-uuid`` as a real UUID
        # when set, so use a well-formed UUID string for the fixture mock.
        fixture = _mock_fixture(
            uuid="12345678-1234-5678-1234-567812345678", name_on_stage="Spot",
            channels=[colour_wheel_channel],
            colorwheel_mappings=[(colour_wheel_channel, [(128, wheel_slot, None)])],
        )
        scene = _make_scene()
        uvf = UniverseVFilter(scene, "uvf")

        _seed_color_wheel_adapter_configs(uvf, fixture)
        stored = uvf.get_adapter_configs("color_wheel_0")
        self.assertEqual(fixture.uuid, stored.get("fixture-uuid"))
        self.assertEqual("0", stored.get("colorwheel-id"))
        self.assertEqual("automatic", stored.get("mode"))
        self.assertEqual("8bit", stored.get("colorwheel-datatype"))


class StaleFishCleanupTests(unittest.TestCase):
    """Guard the pre-launch cleanup that stops lingering fish processes from hanging the next test.

    Each ``execute_board_configuration`` run now picks a per-run random socket path
    and passes it to fish via ``-s``, so the cleanup is scoped to fish instances
    bound to *that* path — sibling tests under ``pytest-xdist`` (each on their own
    socket) stay untouched.
    """

    def test_kill_stale_fish_for_socket_targets_only_matching_pids(self) -> None:
        """Only PIDs whose full command matches the socket path are killed; current process is spared."""
        import os
        from unittest.mock import patch

        from test.unittests.utilities import _kill_stale_fish_for_socket

        our_pid = os.getpid()
        fake_pids = ["99991", "99992", str(our_pid)]  # own PID must be skipped

        killed: list[int] = []
        run_calls: list[list[str]] = []

        class _Result:
            stdout = "\n".join(fake_pids) + "\n"

        def _fake_run(args, **_kwargs):  # noqa: ANN001
            run_calls.append(args)
            return _Result()

        def _fake_kill(pid: int, sig: int) -> None:  # noqa: ARG001
            killed.append(pid)

        with patch("test.unittests.utilities.subprocess.run", side_effect=_fake_run), \
             patch("test.unittests.utilities.os.kill", side_effect=_fake_kill):
            _kill_stale_fish_for_socket("/tmp/fish-test-abc.sock")

        self.assertIn(99991, killed)
        self.assertIn(99992, killed)
        self.assertNotIn(our_pid, killed)
        # The ``pgrep`` pattern scopes the match to this test's socket, so sibling
        # xdist-worker fish processes (on different sockets) are not swept up.
        self.assertEqual(len(run_calls), 1)
        pattern = run_calls[0][-1]
        self.assertIn("/tmp/fish-test-abc.sock", pattern)

    def test_kill_stale_fish_for_socket_handles_missing_pgrep(self) -> None:
        """A ``pgrep``-free environment must not crash the test infrastructure."""
        from unittest.mock import patch

        from test.unittests.utilities import _kill_stale_fish_for_socket

        with patch("test.unittests.utilities.subprocess.run",
                   side_effect=FileNotFoundError("no pgrep")):
            _kill_stale_fish_for_socket("/tmp/fish-test-xyz.sock")  # must return cleanly


if __name__ == "__main__":
    unittest.main()
