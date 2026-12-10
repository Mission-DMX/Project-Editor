"""Unit tests for :mod:`controller.file.serializing.fish_optimizer`.

The regression these pin down showed up when a hand-authored universe-output
filter declared a ``filterConfiguration`` for a DMX channel but no matching
``channellink``. The aggregator then stored the source as ``"None"`` and
emitted ``<channellink output_channel_id="None"/>``, which fish rejected as
an unresolved dependency and refused to schedule the whole scene.

The fix wires every unlinked slot to a shared ``const8bitval0`` filter and
coordinates with ``filter_serialization``'s defaults pass so that constant
is materialised exactly once.
"""

from __future__ import annotations

import unittest
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock

from controller.file.serializing.fish_optimizer import SceneOptimizerModule
from model.filter import DataType, FilterTypeEnumeration


def _make_universe_filter(
    filter_id: str,
    universe: str,
    channel_links: dict[str, str | None],
    filter_configurations: dict[str, str],
) -> MagicMock:
    """Build a Filter-like mock accepted by :meth:`_substitute_universe_filter`."""
    f = MagicMock()
    f.filter_id = filter_id
    f.filter_type = FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT
    f.filter_configurations = {"universe": universe, **filter_configurations}
    # Real ``channel_links`` is a dict; ``.get()`` must return None for keys
    # the user left unwired so the aggregator sees the same shape it would in
    # a serialized show file.
    f.channel_links = dict(channel_links)
    return f


class UniverseOutputUnwiredFallbackTest(unittest.TestCase):
    """Verify universe-output fallback wiring for unwired configuration channels."""

    def test_unwired_channel_defaults_to_zero_constant(self) -> None:
        """An unwired config entry must land on ``const8bitval0:value``."""
        om = SceneOptimizerModule(replacing_enabled=True)
        universe_filter = _make_universe_filter(
            filter_id="universe-output_0-1_Stub",
            universe="0",
            channel_links={"Dimmer": "some_source:value"},
            filter_configurations={"Dimmer": "1", "Focus": "12"},  # Focus has no link
        )
        om._substitute_universe_filter(universe_filter)

        scene = ET.Element("scene")
        om.wrap_up(scene)

        emitted = {
            el.get("input_channel_id"): el.get("output_channel_id")
            for el in scene.iter("channellink")
        }
        # ``_substitute_universe_filter`` prefixes the input channel name with
        # the originating filter's id so distinct universe outputs don't collide
        # in the aggregated filter.
        self.assertEqual("some_source:value", emitted["universe-output_0-1_Stub__Dimmer"])
        self.assertEqual("const8bitval0:value", emitted["universe-output_0-1_Stub__Focus"])
        # The optimizer must have asked filter_serialization to materialise the
        # constant via the shared ``extra_default_values`` hand-off.
        self.assertEqual({"0"}, set(om.extra_default_values[DataType.DT_8_BIT]))

    def test_no_default_tracked_when_all_channels_wired(self) -> None:
        """When every config entry has a link, the fallback must stay silent."""
        om = SceneOptimizerModule(replacing_enabled=True)
        universe_filter = _make_universe_filter(
            filter_id="universe-output_wired",
            universe="0",
            channel_links={"Dimmer": "src:value", "Focus": "src:other"},
            filter_configurations={"Dimmer": "1", "Focus": "2"},
        )
        om._substitute_universe_filter(universe_filter)

        scene = ET.Element("scene")
        om.wrap_up(scene)

        self.assertEqual({}, om.extra_default_values)
        emitted = {
            el.get("input_channel_id"): el.get("output_channel_id")
            for el in scene.iter("channellink")
        }
        self.assertEqual(
            {"universe-output_wired__Dimmer": "src:value",
             "universe-output_wired__Focus": "src:other"},
            emitted,
        )

    def test_fallback_survives_aggregation_of_multiple_universe_filters(self) -> None:
        """Both filters' unlinked channels must land on the same constant."""
        om = SceneOptimizerModule(replacing_enabled=True)
        om._substitute_universe_filter(_make_universe_filter(
            filter_id="universe-output_a",
            universe="0",
            channel_links={},
            filter_configurations={"A": "1", "B": "2"},
        ))
        om._substitute_universe_filter(_make_universe_filter(
            filter_id="universe-output_b",
            universe="0",
            channel_links={"C": "live:value"},
            filter_configurations={"C": "3", "D": "4"},
        ))

        scene = ET.Element("scene")
        om.wrap_up(scene)

        emitted = {
            el.get("input_channel_id"): el.get("output_channel_id")
            for el in scene.iter("channellink")
        }
        # A, B and D are unlinked; C is live.
        for k in ("universe-output_a__A", "universe-output_a__B", "universe-output_b__D"):
            self.assertEqual("const8bitval0:value", emitted[k])
        self.assertEqual("live:value", emitted["universe-output_b__C"])
        self.assertEqual({"0"}, set(om.extra_default_values[DataType.DT_8_BIT]))


class FilterSerializationIntegrationTest(unittest.TestCase):
    """End-to-end check that the extra_default_values hand-off emits the const once."""

    def test_const8bitval0_filter_emitted_exactly_once(self) -> None:
        """The defaults pass must materialise the constant filter and not duplicate it."""
        from controller.file.serializing.filter_serialization import (
            create_channel_mappings_for_filter_set_for_fish,
        )

        om = SceneOptimizerModule(replacing_enabled=True)
        om._substitute_universe_filter(_make_universe_filter(
            filter_id="universe-output_unwired",
            universe="0",
            channel_links={},
            filter_configurations={"Focus": "1"},
        ))

        scene = ET.Element("scene")
        create_channel_mappings_for_filter_set_for_fish(True, om, scene)

        const_filters = [
            el for el in scene.iter("filter")
            if el.get("id") == "const8bitval0"
        ]
        self.assertEqual(1, len(const_filters), "const8bitval0 must appear once")
        self.assertEqual(
            str(FilterTypeEnumeration.FILTER_CONSTANT_8BIT),
            const_filters[0].get("type"),
        )
        initial = const_filters[0].find("initialParameters")
        self.assertIsNotNone(initial)
        self.assertEqual("value", initial.get("name"))
        self.assertEqual("0", initial.get("value"))


def _make_adapter_filter(
    filter_id: str,
    filter_type: FilterTypeEnumeration,
    channel_links: dict[str, str],
    initial_parameters: dict[str, str] | None = None,
) -> MagicMock:
    """Build a Filter-like mock for the roundtrip-elimination pass.

    The pass only reads ``filter_id``, ``filter_type``, ``channel_links``,
    ``initial_parameters`` and (for logging) ``scene.scene_id``, so keeping
    this mock minimal keeps the tests focused on the optimizer logic rather
    than the Filter constructor.
    """
    f = MagicMock()
    f.filter_id = filter_id
    f.filter_type = int(filter_type)
    f.channel_links = dict(channel_links)
    f.initial_parameters = dict(initial_parameters or {})
    f.scene.scene_id = "test-scene"
    return f


def _build_optimizer_with_filters(
    filters: list[MagicMock],
) -> tuple[SceneOptimizerModule, ET.Element, dict[str, ET.Element]]:
    """Seed ``channel_link_list`` with ``filters`` so ``wrap_up`` can see them.

    Each filter gets a ``<filter>`` child under the returned scene element,
    mirroring what ``_create_filter_element_for_fish`` builds at serialization
    time. Returns the optimizer, the scene element, and an id → element map so
    tests can assert against the surviving XML.
    """
    om = SceneOptimizerModule(replacing_enabled=True)
    scene = ET.Element("scene")
    element_by_id: dict[str, ET.Element] = {}
    for f in filters:
        el = ET.SubElement(
            scene,
            "filter",
            attrib={"id": f.filter_id, "type": str(f.filter_type), "pos": "0,0"},
        )
        om.channel_link_list.append((f, el))
        element_by_id[f.filter_id] = el
    return om, scene, element_by_id


class FloatRoundtripEliminationTest(unittest.TestCase):
    """Verify the ``FLOAT_TO_NBIT_RANGE`` → ``NBIT_TO_FLOAT`` → ``FLOAT_TO_FLOAT_RANGE`` triplet collapses.

    Non-matching chains must be preserved untouched.
    """

    def _triplet(self, bits: int) -> tuple[MagicMock, MagicMock, MagicMock]:
        """Return (A, B, C) for an 8- or 16-bit roundtrip wired to ``cue:brightness``."""
        if bits == 8:
            a_type = FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_8BIT_RANGE
            b_type = FilterTypeEnumeration.FILTER_TYPE_ADAPTER_8BIT_TO_FLOAT
            max_out = "255"
        else:
            a_type = FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_16BIT_RANGE
            b_type = FilterTypeEnumeration.FILTER_TYPE_ADAPTER_16BIT_TO_FLOAT
            max_out = "65535"
        a = _make_adapter_filter(
            f"a_float_to_{bits}bit",
            a_type,
            {"value_in": "cue:brightness"},
            {"lower_bound_in": "0", "upper_bound_in": "1",
             "lower_bound_out": "0", "upper_bound_out": max_out, "limit_range": "0"},
        )
        b = _make_adapter_filter(
            f"b_{bits}bit_to_float",
            b_type,
            {"value_in": f"{a.filter_id}:value"},
        )
        c = _make_adapter_filter(
            "c_float_range",
            FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_FLOAT_RANGE,
            {"value_in": f"{b.filter_id}:value"},
            {"lower_bound_in": "0", "upper_bound_in": max_out,
             "lower_bound_out": "0.0", "upper_bound_out": "1.0", "limit_range": "0"},
        )
        return a, b, c

    def test_triplet_8bit_collapses_and_c_output_bypasses_to_source(self) -> None:
        """Every intermediate filter is removed and C's output alias points at ``cue:brightness``."""
        a, b, c = self._triplet(bits=8)
        om, scene, els = _build_optimizer_with_filters([a, b, c])

        om.wrap_up(scene)

        surviving_ids = {el.get("id") for el in scene.iter("filter")}
        self.assertEqual(set(), surviving_ids)
        # Downstream consumers reading C's output must transitively see the float source.
        self.assertEqual("cue:brightness", om.channel_override_dict[f"{c.filter_id}:value"])
        # ``channel_link_list`` is what later channellink emission walks; the removed
        # filters must not appear there anymore so their links are skipped.
        self.assertEqual([], [f.filter_id for f, _ in om.channel_link_list])

    def test_triplet_16bit_collapses_with_matching_inverse_bounds(self) -> None:
        """Same shape as 8-bit, but through the 16-bit adapter family."""
        a, b, c = self._triplet(bits=16)
        om, scene, _ = _build_optimizer_with_filters([a, b, c])

        om.wrap_up(scene)

        self.assertEqual(set(), {el.get("id") for el in scene.iter("filter")})
        self.assertEqual("cue:brightness", om.channel_override_dict[f"{c.filter_id}:value"])

    def test_non_default_input_bounds_on_a_disable_elimination(self) -> None:
        """Rewriting is only safe when A's input bounds are the ``[0, 1]`` default.

        Non-default input bounds mean A is scaling or clipping the float source,
        so the triplet is not an identity and all three filters must survive.
        """
        a, b, c = self._triplet(bits=8)
        a.initial_parameters["upper_bound_in"] = "0.5"  # non-default: clips above 0.5
        om, scene, _ = _build_optimizer_with_filters([a, b, c])

        om.wrap_up(scene)

        surviving_ids = {el.get("id") for el in scene.iter("filter")}
        self.assertEqual({a.filter_id, b.filter_id, c.filter_id}, surviving_ids)
        self.assertNotIn(f"{c.filter_id}:value", om.channel_override_dict)

    def test_mismatched_c_bounds_disable_elimination(self) -> None:
        """When C does not invert A's mapping, the triplet is not an identity."""
        a, b, c = self._triplet(bits=8)
        c.initial_parameters["upper_bound_out"] = "0.5"  # breaks the inverse
        om, scene, _ = _build_optimizer_with_filters([a, b, c])

        om.wrap_up(scene)

        surviving_ids = {el.get("id") for el in scene.iter("filter")}
        self.assertEqual({a.filter_id, b.filter_id, c.filter_id}, surviving_ids)

    def test_a_shared_by_matching_triplets_is_dropped(self) -> None:
        """When every consumer of A is eliminated by a matching triplet, A goes too."""
        # Two independent brightness mixins fed from the same float source would
        # share a FLOAT_TO_8BIT_RANGE adapter in the hypothetical case where
        # the pipeline builder deduplicates it. Verify A still vanishes.
        a = _make_adapter_filter(
            "a_shared",
            FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_8BIT_RANGE,
            {"value_in": "cue:brightness"},
            {"lower_bound_in": "0", "upper_bound_in": "1",
             "lower_bound_out": "0", "upper_bound_out": "255", "limit_range": "0"},
        )
        b1 = _make_adapter_filter(
            "b1", FilterTypeEnumeration.FILTER_TYPE_ADAPTER_8BIT_TO_FLOAT,
            {"value_in": f"{a.filter_id}:value"},
        )
        c1 = _make_adapter_filter(
            "c1", FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_FLOAT_RANGE,
            {"value_in": f"{b1.filter_id}:value"},
            {"lower_bound_in": "0", "upper_bound_in": "255",
             "lower_bound_out": "0.0", "upper_bound_out": "1.0", "limit_range": "0"},
        )
        b2 = _make_adapter_filter(
            "b2", FilterTypeEnumeration.FILTER_TYPE_ADAPTER_8BIT_TO_FLOAT,
            {"value_in": f"{a.filter_id}:value"},
        )
        c2 = _make_adapter_filter(
            "c2", FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_FLOAT_RANGE,
            {"value_in": f"{b2.filter_id}:value"},
            {"lower_bound_in": "0", "upper_bound_in": "255",
             "lower_bound_out": "0.0", "upper_bound_out": "1.0", "limit_range": "0"},
        )
        om, scene, _ = _build_optimizer_with_filters([a, b1, c1, b2, c2])

        om.wrap_up(scene)

        self.assertEqual(set(), {el.get("id") for el in scene.iter("filter")})
        self.assertEqual("cue:brightness", om.channel_override_dict["c1:value"])
        self.assertEqual("cue:brightness", om.channel_override_dict["c2:value"])

    def test_a_shared_with_unrelated_8bit_consumer_is_preserved(self) -> None:
        """A must stay alive when a non-triplet consumer still needs its 8-bit output."""
        a = _make_adapter_filter(
            "a_shared2",
            FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_8BIT_RANGE,
            {"value_in": "cue:brightness"},
            {"lower_bound_in": "0", "upper_bound_in": "1",
             "lower_bound_out": "0", "upper_bound_out": "255", "limit_range": "0"},
        )
        b = _make_adapter_filter(
            "b_matched", FilterTypeEnumeration.FILTER_TYPE_ADAPTER_8BIT_TO_FLOAT,
            {"value_in": f"{a.filter_id}:value"},
        )
        c = _make_adapter_filter(
            "c_matched", FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_FLOAT_RANGE,
            {"value_in": f"{b.filter_id}:value"},
            {"lower_bound_in": "0", "upper_bound_in": "255",
             "lower_bound_out": "0.0", "upper_bound_out": "1.0", "limit_range": "0"},
        )
        # Universe filter reads A's 8-bit output directly; A must survive.
        sink = _make_adapter_filter(
            "universe_sink", FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT,
            {"Dimmer": f"{a.filter_id}:value"},
        )
        om, scene, _ = _build_optimizer_with_filters([a, b, c, sink])

        om.wrap_up(scene)

        surviving_ids = {el.get("id") for el in scene.iter("filter")}
        self.assertIn(a.filter_id, surviving_ids)
        self.assertIn(sink.filter_id, surviving_ids)
        self.assertNotIn(b.filter_id, surviving_ids)
        self.assertNotIn(c.filter_id, surviving_ids)
        self.assertEqual("cue:brightness", om.channel_override_dict[f"{c.filter_id}:value"])

    def test_disabled_when_replacing_disabled(self) -> None:
        """Non-fish exports keep the graph verbatim so user save files round-trip."""
        a, b, c = self._triplet(bits=8)
        om = SceneOptimizerModule(replacing_enabled=False)
        scene = ET.Element("scene")
        for f in (a, b, c):
            el = ET.SubElement(scene, "filter", attrib={"id": f.filter_id, "type": str(f.filter_type)})
            om.channel_link_list.append((f, el))

        om.wrap_up(scene)

        self.assertEqual({a.filter_id, b.filter_id, c.filter_id},
                         {el.get("id") for el in scene.iter("filter")})
        self.assertEqual({}, om.channel_override_dict)


class FloatRoundtripSerializationIntegrationTest(unittest.TestCase):
    """End-to-end check for ``create_channel_mappings_for_filter_set_for_fish``.

    The downstream filter must be emitted with a channellink that already
    bypasses the collapsed triplet.
    """

    def test_downstream_channellink_points_directly_at_float_source(self) -> None:
        """After serialization, the consumer's ``<channellink>`` reads from the cue, not C."""
        from controller.file.serializing.filter_serialization import (
            create_channel_mappings_for_filter_set_for_fish,
        )

        a = _make_adapter_filter(
            "a", FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_8BIT_RANGE,
            {"value_in": "cue:brightness"},
            {"lower_bound_in": "0", "upper_bound_in": "1",
             "lower_bound_out": "0", "upper_bound_out": "255", "limit_range": "0"},
        )
        b = _make_adapter_filter(
            "b", FilterTypeEnumeration.FILTER_TYPE_ADAPTER_8BIT_TO_FLOAT,
            {"value_in": "a:value"},
        )
        c = _make_adapter_filter(
            "c", FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_FLOAT_RANGE,
            {"value_in": "b:value"},
            {"lower_bound_in": "0", "upper_bound_in": "255",
             "lower_bound_out": "0.0", "upper_bound_out": "1.0", "limit_range": "0"},
        )
        downstream = _make_adapter_filter(
            "downstream_mixin_math",
            # Any native filter type that consumes a float -- the type only
            # matters because the emitter writes it into the XML.
            FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_FLOAT_RANGE,
            {"value_in": "c:value"},
        )
        # Downstream must declare no default-value gaps so we don't need to seed
        # ``in_data_types`` for the fallback pass.
        downstream.in_data_types = {}

        om = SceneOptimizerModule(replacing_enabled=True)
        scene = ET.Element("scene")
        for f in (a, b, c, downstream):
            el = ET.SubElement(scene, "filter", attrib={"id": f.filter_id, "type": str(f.filter_type)})
            om.channel_link_list.append((f, el))

        create_channel_mappings_for_filter_set_for_fish(True, om, scene)

        # a, b, c must be gone; the downstream filter must remain with a channel
        # link that bypasses the triplet straight to ``cue:brightness``.
        surviving_ids = {el.get("id") for el in scene.iter("filter")}
        self.assertNotIn("a", surviving_ids)
        self.assertNotIn("b", surviving_ids)
        self.assertNotIn("c", surviving_ids)
        self.assertIn("downstream_mixin_math", surviving_ids)
        downstream_el = next(el for el in scene.iter("filter") if el.get("id") == "downstream_mixin_math")
        channellink = downstream_el.find("channellink")
        self.assertIsNotNone(channellink)
        self.assertEqual("value_in", channellink.get("input_channel_id"))
        self.assertEqual("cue:brightness", channellink.get("output_channel_id"))


class FloatRoundtripVirtualFilterExpansionTest(unittest.TestCase):
    """Exercise the pass against the *real* virtual-filter expansion.

    A regression in ``EightBitToFloatRange.instantiate_filters`` or in the
    inverse-type map would surface here, not only in synthetic mocks.
    """

    def test_collapses_real_8bit_to_float_range_expansion(self) -> None:
        """Collapse the ``FLOAT_TO_8BIT_RANGE`` → ``EightBitToFloatRange`` chain.

        This is the exact shape the dimmer brightness mixin emits around a
        float input; it must reduce to a single channellink pointing at the
        float source.
        """
        from controller.file.serializing.filter_serialization import (
            _create_filter_element_for_fish,
            create_channel_mappings_for_filter_set_for_fish,
        )
        from model import BoardConfiguration, Filter, Scene
        from model.filters.factory import construct_filter_instance
        from model.virtual_filters.range_adapters import EightBitToFloatRange

        show = BoardConfiguration(show_name="roundtrip collapse")
        scene = Scene(0, "Roundtrip Scene", show)
        show._add_scene(scene)

        # Float source: a constant-float filter standing in for whatever
        # upstream vfilter output triggers the type-adapter insertion.
        source = construct_filter_instance(
            scene=scene,
            filter_id="float_source",
            filter_type=FilterTypeEnumeration.FILTER_CONSTANT_FLOAT,
            initial_parameters={"value": "0.5"},
        )
        scene.append_filter(source)

        # A: the adapter ``_insert_type_adapter`` auto-inserts to bridge the
        # float output to an 8-bit input. Default parameters, which is what the
        # pipeline builder leaves on the newly-constructed instance.
        a = construct_filter_instance(
            scene=scene,
            filter_id="a_float_to_8bit",
            filter_type=FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_8BIT_RANGE,
        )
        a._channel_links = {"value_in": f"{source.filter_id}:value"}
        scene.append_filter(a)

        # B + C: the virtual-filter expansion of ``EightBitToFloatRange`` is
        # what the brightness mixin internally emits. Instantiating it directly
        # proves the pass sees the same filter ids / parameters the real mixin
        # would produce.
        wrapper = EightBitToFloatRange(scene, "roundtrip_wrapper")
        wrapper.channel_links["value_in"] = f"{a.filter_id}:value"
        scene.append_filter(wrapper)

        # Downstream consumer that reads from the end of the triplet (what the
        # mixin's own math filters would do). Any native filter will do; the
        # emitter only cares that it has a channel link.
        downstream = construct_filter_instance(
            scene=scene,
            filter_id="downstream_math",
            filter_type=FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_FLOAT_RANGE,
        )
        downstream._channel_links = {"value_in": wrapper.resolve_output_port_id("value")}
        scene.append_filter(downstream)

        om = SceneOptimizerModule(replacing_enabled=True)
        scene_element = ET.Element("scene")
        for f in (source, a, wrapper, downstream):
            _create_filter_element_for_fish(f, scene_element, True, om)
        create_channel_mappings_for_filter_set_for_fish(True, om, scene_element)

        surviving_ids = {el.get("id") for el in scene_element.iter("filter")}
        # Source and downstream survive; all three roundtrip filters vanish.
        self.assertIn("float_source", surviving_ids)
        self.assertIn("downstream_math", surviving_ids)
        self.assertNotIn("a_float_to_8bit", surviving_ids)
        self.assertNotIn("roundtrip_wrapper_8bit_to_float", surviving_ids)
        self.assertNotIn("roundtrip_wrapper_float_range", surviving_ids)

        # The downstream consumer's channellink must bypass the triplet.
        downstream_el = next(el for el in scene_element.iter("filter")
                             if el.get("id") == "downstream_math")
        links = {cl.get("input_channel_id"): cl.get("output_channel_id")
                 for cl in downstream_el.iter("channellink")}
        self.assertEqual("float_source:value", links.get("value_in"))


if __name__ == "__main__":
    unittest.main()
