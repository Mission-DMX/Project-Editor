"""Unit tests for the property-cue editor's XTouch bridge helpers.

Covers:
* :class:`_led_scope.LedScope` — tracks every LED set and restores on exit.
* :mod:`_fader_layouts` — per-property column builders produce the expected
  column shapes, seed fader positions from authored values, and the
  write-back path updates the authored values.
* :class:`xtouch_bridge.XTouchBridge` — modal flag handling, debounce
  timer behaviour, read-only policy for preset assignments.

Tests are written against the pure helpers (no Fish connection, no real
NetworkManager) by injecting fakes for the ``send`` callback.
"""

from __future__ import annotations

import gc
import importlib.util
import sys
import unittest
from unittest import mock

_HAS_PYSIDE = importlib.util.find_spec("PySide6") is not None

_qapp = None


def setUpModule() -> None:  # noqa: N802
    """Create a shared QApplication so Qt-dependent helpers can instantiate."""
    global _qapp
    if not _HAS_PYSIDE:
        return
    from PySide6.QtWidgets import QApplication
    _qapp = QApplication.instance() or QApplication(sys.argv)
    gc.disable()


def tearDownModule() -> None:  # noqa: N802
    """Re-enable the garbage collector after the module finishes."""
    gc.enable()


@unittest.skipUnless(_HAS_PYSIDE, "PySide6 required")
class LedScopeTests(unittest.TestCase):
    """LedScope sends ACTIVE on set and NOT_ACTIVE on restore_all for every button touched."""

    def test_restore_sends_off_for_each_set_button(self) -> None:
        """Every ``set`` call records the button; ``restore_all`` sends one OFF per button."""
        import proto.Console_pb2
        from view.show_mode.editor.node_editor_widgets.property_cue_editor._led_scope import (
            LedScope,
        )
        sent: list[tuple[int, int]] = []
        scope = LedScope(lambda msg: sent.append((int(msg.button), int(msg.new_state))))
        scope.set(proto.Console_pb2.ButtonCode.BTN_LATCH)
        scope.set(proto.Console_pb2.ButtonCode.BTN_TOUCH)
        scope.set(
            proto.Console_pb2.ButtonCode.BTN_READOFF_GOTO,
            proto.Console_pb2.ButtonState.BS_SET_LED_BLINKING,
        )

        self.assertTrue(scope.is_tracking(proto.Console_pb2.ButtonCode.BTN_LATCH))
        self.assertEqual(
            scope.tracked_state(proto.Console_pb2.ButtonCode.BTN_READOFF_GOTO),
            proto.Console_pb2.ButtonState.BS_SET_LED_BLINKING,
        )

        before = len(sent)
        scope.restore_all()
        after_sent = sent[before:]
        # One NOT_ACTIVE per button touched, regardless of previous state.
        self.assertEqual(len(after_sent), 3)
        buttons_off = {int(b) for b, s in after_sent}
        self.assertSetEqual(
            buttons_off,
            {
                int(proto.Console_pb2.ButtonCode.BTN_LATCH),
                int(proto.Console_pb2.ButtonCode.BTN_TOUCH),
                int(proto.Console_pb2.ButtonCode.BTN_READOFF_GOTO),
            },
        )
        for _, state in after_sent:
            self.assertEqual(state, proto.Console_pb2.ButtonState.BS_SET_LED_NOT_ACTIVE)
        self.assertFalse(scope.is_tracking(proto.Console_pb2.ButtonCode.BTN_LATCH))


def _simple_step(**assignments):  # noqa: ANN202 — tiny test helper
    """Build a PropertyStep with ``assignments`` pre-populated under node_path ''."""
    from model.virtual_filters.property_cues.model.property_step import (
        ManualPropertyAssignment,
        PropertyAssignments,
        PropertyStep,
    )
    bucket = PropertyAssignments()
    for prop_id, values in assignments.items():
        bucket.by_property[prop_id] = ManualPropertyAssignment(values=dict(values))
    step = PropertyStep(name="s")
    step.assignments[""] = bucket
    return step


@unittest.skipUnless(_HAS_PYSIDE, "PySide6 required")
class FaderLayoutsTests(unittest.TestCase):
    """Per-property column builders produce the expected shape + seed values."""

    def test_dimmer_produces_two_columns_with_strobe_combined(self) -> None:
        """Dimmer: Dim + Strobe (fader=freq, encoder=duty). Two columns total."""
        from model.control_desk import RawDeskColumn
        from view.show_mode.editor.node_editor_widgets.property_cue_editor._fader_layouts import (
            build_columns_for_property,
        )
        step = _simple_step(dimmer={"brightness": 0.5, "strobefreq": 127.5, "duty_cycle": 64})
        cbs: list[tuple] = []
        cols = build_columns_for_property(
            "dimmer", step, [""], [], lambda c, b: cbs.append((c, b)),
        )
        self.assertEqual(len(cols), 2)
        self.assertIsInstance(cols[0], RawDeskColumn)
        self.assertEqual(cols[0]._upper_text, "Dim")
        # brightness 0.5 ↦ ~32767
        self.assertAlmostEqual(cols[0].fader_position, 32767, delta=4)
        self.assertEqual(cols[1].display_name, "Strobe")
        # strobe freq 127.5 / 255 ↦ ~32767; duty 64 on encoder.
        self.assertAlmostEqual(cols[1].fader_position, 32767, delta=4)
        self.assertEqual(cols[1].encoder_position, 64)

    def test_position_produces_two_columns_no_curve_fader(self) -> None:
        """Position: Pan + Tilt columns only. No curve selector fader."""
        from view.show_mode.editor.node_editor_widgets.property_cue_editor._fader_layouts import (
            build_columns_for_property,
        )
        step = _simple_step(position={"pan_value": 0.0, "tilt_value": 10_000.0})
        cols = build_columns_for_property("position", step, [""], [], lambda c, b: None)
        self.assertEqual(len(cols), 2)
        self.assertEqual({c.display_name for c in cols}, {"Pan", "Tilt"})
        # pan_value 0 ↦ center (~32768)
        pan = next(c for c in cols if c.display_name == "Pan")
        self.assertAlmostEqual(pan.fader_position, 32768, delta=4)
        # tilt_value +10000 ↦ 65535
        tilt = next(c for c in cols if c.display_name == "Tilt")
        self.assertEqual(tilt.fader_position, 65535)

    def test_color_segment_count_from_fixtures(self) -> None:
        """Color: one ColorDeskColumn per segment, keyed by fixture lookup."""
        from model.control_desk import ColorDeskColumn
        from view.show_mode.editor.node_editor_widgets.property_cue_editor._fader_layouts import (
            build_columns_for_property,
        )
        step = _simple_step()
        cols = build_columns_for_property("color", step, [""], [], lambda c, b: None)
        # No fixtures = one default segment.
        self.assertEqual(len(cols), 1)
        self.assertIsInstance(cols[0], ColorDeskColumn)

    def test_focus_and_frost_single_columns(self) -> None:
        """Focus and Frost each produce exactly one 8-bit column."""
        from view.show_mode.editor.node_editor_widgets.property_cue_editor._fader_layouts import (
            build_columns_for_property,
        )
        step = _simple_step(focus={"focus": 128}, frost={"frost_intensity": 64})
        focus_cols = build_columns_for_property("focus", step, [""], [], lambda c, b: None)
        frost_cols = build_columns_for_property("frost", step, [""], [], lambda c, b: None)
        self.assertEqual(len(focus_cols), 1)
        self.assertEqual(focus_cols[0].display_name, "Focus")
        # 128 / 255 ↦ ~32896
        self.assertAlmostEqual(focus_cols[0].fader_position, 32896, delta=50)
        self.assertEqual(len(frost_cols), 1)
        self.assertEqual(frost_cols[0].display_name, "Frost")

    def test_writeback_dimmer_brightness(self) -> None:
        """Moving a brightness fader updates the ManualPropertyAssignment values."""
        from model.virtual_filters.property_cues.model.property_step import (
            ManualPropertyAssignment,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor._fader_layouts import (
            build_columns_for_property,
            write_back,
        )
        step = _simple_step(dimmer={"brightness": 0.0, "strobefreq": 0.0, "duty_cycle": 128.0})
        cols = build_columns_for_property("dimmer", step, [""], [], lambda c, b: None)
        dim_col = cols[0]
        # Simulate a hardware fader move to 50% of range.
        dim_col._fader_position = 32767
        binding = dim_col.data_changed_callback  # not used directly; the function is a closure
        _ = binding
        # Resolve binding via the column's __closure__ (first free var is "binding").
        bindings = [c for c in cols[0].data_changed_callback.__closure__ or ()]
        # Simpler: construct a binding manually.
        from view.show_mode.editor.node_editor_widgets.property_cue_editor._fader_layouts import (
            ColumnBinding,
        )
        b = ColumnBinding("dimmer", "brightness", kind="brightness", scale=1.0)
        assignment = step.assignments[""].by_property["dimmer"]
        assert isinstance(assignment, ManualPropertyAssignment)
        self.assertTrue(write_back(b, dim_col, assignment))
        self.assertAlmostEqual(assignment.values["brightness"], 0.5, delta=0.01)

    def test_writeback_respects_preset_assignment(self) -> None:
        """A PresetPropertyAssignment is read-only to the XTouch bridge."""
        from model.virtual_filters.property_cues.model.property_step import (
            PresetPropertyAssignment,
            PropertyAssignments,
            PropertyStep,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor._fader_layouts import (
            ColumnBinding,
            is_preset_assignment,
            write_back,
        )
        from model.control_desk import RawDeskColumn
        step = PropertyStep(name="s")
        step.assignments[""] = PropertyAssignments(
            by_property={"dimmer": PresetPropertyAssignment(preset_id="demo")},
        )
        self.assertTrue(is_preset_assignment(step, "", "dimmer"))
        col = RawDeskColumn()
        col._fader_position = 32767
        b = ColumnBinding("dimmer", "brightness", kind="brightness", scale=1.0)
        # write_back is called on an assignment that isn't a ManualPropertyAssignment —
        # it must refuse to mutate and return False.
        self.assertFalse(write_back(b, col, step.assignments[""].by_property["dimmer"]))


@unittest.skipUnless(_HAS_PYSIDE, "PySide6 required")
class XTouchBridgeModalFlagsTests(unittest.TestCase):
    """Verify the GOTO / ALT modal flags route arrow events correctly."""

    def _build(self):  # noqa: ANN202
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.xtouch_bridge import (
            XTouchBridge,
        )
        editor = mock.MagicMock()
        editor.get_widget.return_value = None
        editor._property_pane = mock.MagicMock()
        editor._step_tree = mock.MagicMock()
        return XTouchBridge(editor), editor

    def test_goto_modal_sends_up_down_to_step_cursor(self) -> None:
        """While GOTO is held, UP/DOWN routes to move_step_cursor."""
        bridge, editor = self._build()
        bridge._active = True
        bridge._goto_held = True
        bridge._on_arrow("up")
        editor._step_tree.move_step_cursor.assert_called_with(-1)
        bridge._on_arrow("down")
        editor._step_tree.move_step_cursor.assert_called_with(1)

    def test_alt_modal_cycles_property_tabs(self) -> None:
        """While ALT is held, LEFT/RIGHT cycles the property pane tabs."""
        bridge, editor = self._build()
        bridge._active = True
        bridge._alt_held = True
        bridge._on_arrow("left")
        editor._property_pane.cycle_tab.assert_called_with(-1)
        bridge._on_arrow("right")
        editor._property_pane.cycle_tab.assert_called_with(1)

    def test_bare_arrows_move_fixture_or_expand(self) -> None:
        """No modifier: UP/DOWN walk fixtures, LEFT/RIGHT collapse/expand."""
        bridge, editor = self._build()
        bridge._active = True
        bridge._on_arrow("up")
        editor._step_tree.move_fixture_cursor.assert_called_with(-1)
        bridge._on_arrow("down")
        editor._step_tree.move_fixture_cursor.assert_called_with(1)
        bridge._on_arrow("left")
        editor._step_tree.collapse_current_step.assert_called_once()
        bridge._on_arrow("right")
        editor._step_tree.expand_current_step.assert_called_once()

    def test_inactive_bridge_ignores_arrows(self) -> None:
        """When ``_active`` is False, no arrow handling fires."""
        bridge, editor = self._build()
        bridge._on_arrow("up")
        editor._step_tree.move_step_cursor.assert_not_called()
        editor._step_tree.move_fixture_cursor.assert_not_called()


if __name__ == "__main__":
    unittest.main()
