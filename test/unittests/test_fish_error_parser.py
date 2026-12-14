"""Tests for the fish show-file error log parser."""
from __future__ import annotations

import unittest

from view.dialogs.fish_error_parser import parse_fish_log


class ParseFishLogTests(unittest.TestCase):
    """Behavioural tests for :func:`parse_fish_log`."""

    def test_empty_input_returns_empty_list(self) -> None:
        """An empty log yields no parsed errors."""
        self.assertEqual(parse_fish_log(""), [])

    def test_prose_without_markers_returns_empty_list(self) -> None:
        """Free-form text without ``TYPE:`` markers yields no parsed errors."""
        self.assertEqual(parse_fish_log("nothing useful here"), [])

    def test_single_marker_with_scene_id(self) -> None:
        """A single marker inherits the line's ``SCENE_ID`` and decodes its type name."""
        log = (
            "E003:SCENE_ID:7/Failed to configure filters in scene 'Main'. Reason: "
            "TYPE:39ID:'Raw.Strobe'REASON:The requested column does not exist."
        )
        errors = parse_fish_log(log)
        self.assertEqual(len(errors), 1)
        err = errors[0]
        self.assertEqual(err.scene_id, 7)
        self.assertEqual(err.type_code, 39)
        self.assertEqual(err.type_name, "FILTER_FADER_RAW")
        self.assertEqual(err.filter_id, "Raw.Strobe")
        self.assertEqual(err.reason, "The requested column does not exist.")

    def test_markers_on_separate_scene_lines_attribute_correctly(self) -> None:
        """Each marker is attributed to the ``SCENE_ID`` on its own line."""
        log = (
            "E003:SCENE_ID:1/... Reason: TYPE:39ID:'A'REASON:boom\n"
            "E003:SCENE_ID:2/... Reason: TYPE:11ID:'B'REASON:kaboom"
        )
        errors = parse_fish_log(log)
        self.assertEqual(len(errors), 2)
        self.assertEqual(errors[0].scene_id, 1)
        self.assertEqual(errors[0].filter_id, "A")
        self.assertEqual(errors[0].type_name, "FILTER_FADER_RAW")
        self.assertEqual(errors[1].scene_id, 2)
        self.assertEqual(errors[1].filter_id, "B")
        self.assertEqual(errors[1].type_name, "FILTER_UNIVERSE_OUTPUT")

    def test_multiple_markers_share_the_lines_scene_id(self) -> None:
        """Multiple markers on one line all inherit that line's ``SCENE_ID``."""
        log = (
            "E003:SCENE_ID:5/... Reason: "
            "TYPE:39ID:'A'REASON:firstTYPE:40ID:'B'REASON:second"
        )
        errors = parse_fish_log(log)
        self.assertEqual(len(errors), 2)
        self.assertTrue(all(err.scene_id == 5 for err in errors))
        self.assertEqual(errors[0].filter_id, "A")
        self.assertEqual(errors[0].reason, "first")
        self.assertEqual(errors[1].filter_id, "B")
        self.assertEqual(errors[1].reason, "second")

    def test_unknown_type_code_formats_as_unknown(self) -> None:
        """A type code not in ``FilterTypeEnumeration`` renders as ``Unknown(<code>)``."""
        log = "SCENE_ID:1 TYPE:999ID:'X'REASON:huh"
        errors = parse_fish_log(log)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].type_name, "Unknown(999)")

    def test_negative_type_code_resolves_to_vfilter_name(self) -> None:
        """Negative type codes resolve to their declared vfilter name."""
        log = "SCENE_ID:1 TYPE:-10ID:'V'REASON:vfilter failure"
        errors = parse_fish_log(log)
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0].type_code, -10)
        self.assertEqual(errors[0].type_name, "VFILTER_IMPORT")

    def test_marker_without_scene_id_has_none_scene(self) -> None:
        """A marker on a line without ``SCENE_ID`` yields ``scene_id=None``."""
        log = "TYPE:39ID:'orphan'REASON:no scene context here"
        errors = parse_fish_log(log)
        self.assertEqual(len(errors), 1)
        self.assertIsNone(errors[0].scene_id)
        self.assertEqual(errors[0].filter_id, "orphan")


if __name__ == "__main__":
    unittest.main()
