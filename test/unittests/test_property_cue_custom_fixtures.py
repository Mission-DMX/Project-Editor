"""Unit tests for user-authored custom "fake" fixtures on the property-cue vfilter."""

from __future__ import annotations

import unittest

from model.virtual_filters.property_cues.fixture_info import BoardFixtureInfo
from model.virtual_filters.property_cues.model import (
    CURRENT_SCHEMA_VERSION,
    CustomFixtureDef,
    EnabledCapability,
    FixtureSelection,
    FixtureSelectionEntry,
    PropertyCueFilterModel,
    SelectionEntryKind,
)


class CustomFixtureSelectionRoundTripTests(unittest.TestCase):
    """Verify the FixtureSelection JSON round-trip preserves custom fixtures."""

    def test_custom_fixtures_round_trip(self) -> None:
        """Custom fixtures survive FixtureSelection JSON round-trips."""
        selection = FixtureSelection(
            entries=[
                FixtureSelectionEntry(kind=SelectionEntryKind.CUSTOM, id="c-1"),
            ],
            enabled_capabilities={EnabledCapability.DIMMER, EnabledCapability.COLOR},
            custom_fixtures=[
                CustomFixtureDef(id="c-1", name="Hero LED"),
                CustomFixtureDef(id="c-2", name="Back Strip"),
            ],
        )
        blob = selection.to_json()
        restored = FixtureSelection.from_json(blob)
        self.assertEqual(restored.entries, selection.entries)
        self.assertEqual(restored.enabled_capabilities, selection.enabled_capabilities)
        self.assertEqual(restored.custom_fixtures, selection.custom_fixtures)

    def test_model_v1_blob_loads_with_empty_customs(self) -> None:
        """A v1 model blob (no custom_fixtures key) loads cleanly as an empty list."""
        import json
        v1_blob = json.dumps({
            "version": 1,
            "fixture_selection": {"entries": [], "enabled_capabilities": []},
            "general": {"persistence": False, "default_cue_index": -1},
            "cues": [],
        })
        model = PropertyCueFilterModel.from_json_str(v1_blob)
        self.assertEqual(model.fixture_selection.custom_fixtures, [])

    def test_schema_bump(self) -> None:
        """Verify the schema version bump actually landed at v2."""
        self.assertEqual(CURRENT_SCHEMA_VERSION, 2)


class BoardFixtureInfoCustomOverrideTests(unittest.TestCase):
    """Verify BoardFixtureInfo short-circuits for registered custom ids."""

    def test_capabilities_returns_dimmer_color(self) -> None:
        """Verify a custom id yields exactly dimmer+color from capabilities()."""
        info = BoardFixtureInfo(None, custom_fixture_names={"c-1": "Hero"})
        self.assertEqual(info.capabilities("c-1"), {"dimmer", "color"})

    def test_resolve_name_returns_custom_name(self) -> None:
        """Verify resolve_name uses the registered custom name."""
        info = BoardFixtureInfo(None, custom_fixture_names={"c-1": "Hero LED"})
        self.assertEqual(info.resolve_name("c-1"), "Hero LED")

    def test_shape_lookups_match_single_pixel_rig(self) -> None:
        """Verify gobo/beam/color-segment lookups reflect dimmer+color-only output."""
        info = BoardFixtureInfo(None, custom_fixture_names={"c-1": "Hero"})
        self.assertEqual(info.gobo_wheels("c-1"), 0)
        self.assertEqual(info.beam_parts("c-1"), set())
        self.assertEqual(info.color_segments("c-1"), 1)

    def test_unknown_id_falls_back_to_board_defaults(self) -> None:
        """Verify ids that aren't registered customs still hit the board fallbacks."""
        info = BoardFixtureInfo(None, custom_fixture_names={"c-1": "Hero"})
        # For an unknown id with no board, capabilities should be empty and
        # the shape lookups keep their existing "unknown fixture" defaults.
        self.assertEqual(info.capabilities("unknown"), set())
        self.assertEqual(info.gobo_wheels("unknown"), 1)
        self.assertEqual(
            info.beam_parts("unknown"), {"zoom", "iris", "prism"},
        )
        self.assertEqual(info.color_segments("unknown"), 1)


class CustomFixtureCompileTests(unittest.TestCase):
    """End-to-end check that compiling a custom-only selection emits dimmer + color channels."""

    def test_custom_only_selection_produces_expected_channels(self) -> None:
        """A model with only a custom fixture produces dimmer + color channel specs."""
        from model.virtual_filters.property_cues.compiler import compile_property_model
        from model.virtual_filters.property_cues.model.property_cue import PropertyCue
        from model.virtual_filters.property_cues.model.property_step import PropertyStep

        custom_id = "c-1"
        model = PropertyCueFilterModel(
            fixture_selection=FixtureSelection(
                entries=[
                    FixtureSelectionEntry(kind=SelectionEntryKind.CUSTOM, id=custom_id),
                ],
                enabled_capabilities={
                    EnabledCapability.DIMMER, EnabledCapability.COLOR,
                },
                custom_fixtures=[CustomFixtureDef(id=custom_id, name="Hero")],
            ),
            cues=[PropertyCue(name="C1", steps=[PropertyStep(name="S1")])],
        )
        info = BoardFixtureInfo(None, custom_fixture_names={custom_id: "Hero"})
        result = compile_property_model(
            model,
            cue_filter_id="cf0",
            scene=None,
            name_resolver=info.resolve_name,
            capability_lookup=info.capabilities,
            gobo_wheel_count_lookup=info.gobo_wheels,
            beam_sub_capabilities_lookup=info.beam_parts,
            color_segment_count_lookup=info.color_segments,
        )
        channel_names = set(result.channel_specs.keys())
        # Both the dimmer raw outputs and the single color output must exist
        # under the sanitised custom-fixture prefix "Hero".
        for expected in (
            "Hero__brightness_raw",
            "Hero__strobefreq",
            "Hero__duty_cycle",
            "Hero__color",
        ):
            self.assertIn(expected, channel_names)
        # Capabilities beyond dimmer+color must NOT appear.
        self.assertFalse(
            any("pan" in n or "gobo" in n or "zoom" in n for n in channel_names),
            msg=f"unexpected non-dimmer/color channel: {channel_names}",
        )


if __name__ == "__main__":
    unittest.main()
