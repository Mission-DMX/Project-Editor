"""Unit tests for the cue-table context menu and its actions."""

from __future__ import annotations

import gc
import importlib.util
import sys
import unittest
from logging import getLogger

_HAS_PYSIDE = importlib.util.find_spec("PySide6") is not None

logger = getLogger(__name__)

_qapp = None


def setUpModule() -> None:  # noqa: N802 - unittest hook naming
    """Create a shared QApplication so widgets can be instantiated in tests."""
    global _qapp
    if not _HAS_PYSIDE:
        return
    from PySide6.QtWidgets import QApplication
    _qapp = QApplication.instance() or QApplication(sys.argv)
    gc.disable()


def tearDownModule() -> None:  # noqa: N802 - unittest hook naming
    """Re-enable garbage collection after the module-level tests have finished."""
    gc.enable()


def _make_scene():
    from model import BoardConfiguration, Scene
    show = BoardConfiguration()
    scene = Scene(0, "Test context-menu scene", show)
    show._add_scene(scene)
    return scene


@unittest.skipUnless(_HAS_PYSIDE, "requires PySide6")
class CueContextMenuTests(unittest.TestCase):
    """Verify the cue-table context menu and duplicate/rename helpers."""

    def _make_editor_with_cues(self, names):
        from model.virtual_filters.property_cues.model import PropertyCue, PropertyStep
        from model.virtual_filters.property_cues.model.property_step import (
            ManualPropertyAssignment,
            PropertyAssignments,
        )
        from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.widget import (
            PropertyCueEditor,
        )
        scene = _make_scene()
        f = PropertyBasedCueFilter(scene, "pcf_ctx")
        for name in names:
            bucket = PropertyAssignments(by_property={
                "dimmer": ManualPropertyAssignment(values={"brightness": 0.33}),
            })
            step = PropertyStep(
                name=f"{name}_s0",
                duration_40hz=40,
                assignments={"": bucket},
            )
            f.property_model.cues.append(PropertyCue(name=name, steps=[step]))
        editor = PropertyCueEditor(f=f)
        editor._refresh_cue_table()
        return editor, f

    def test_context_menu_enable_state_for_middle_row(self) -> None:
        """All five cue-context-menu actions are enabled when a middle row is selected."""
        from PySide6.QtCore import QPoint
        editor, f = self._make_editor_with_cues(["A", "B", "C"])
        editor._cue_table.selectRow(1)
        editor._on_cue_context_menu(QPoint(0, 0))
        actions = editor._cue_menu.actions()
        # Expected order: Rename, Duplicate, Move Up, Move Down, Delete
        self.assertEqual(5, len(actions))
        labels = [a.text() for a in actions]
        self.assertEqual(
            ["Rename Cue", "Duplicate", "Move Up", "Move Down", "Delete"],
            labels,
        )
        for a in actions:
            self.assertTrue(a.isEnabled(), f"{a.text()} should be enabled on middle row")
        editor._cue_menu.close()

    def test_move_up_disabled_at_first_row(self) -> None:
        """``Move Up`` is disabled on the first cue row; ``Move Down`` remains enabled."""
        from PySide6.QtCore import QPoint
        editor, f = self._make_editor_with_cues(["A", "B"])
        editor._cue_table.selectRow(0)
        editor._on_cue_context_menu(QPoint(0, 0))
        up = next(a for a in editor._cue_menu.actions() if a.text() == "Move Up")
        down = next(a for a in editor._cue_menu.actions() if a.text() == "Move Down")
        self.assertFalse(up.isEnabled())
        self.assertTrue(down.isEnabled())
        editor._cue_menu.close()

    def test_move_down_disabled_at_last_row(self) -> None:
        """``Move Down`` is disabled on the last cue row; ``Move Up`` remains enabled."""
        from PySide6.QtCore import QPoint
        editor, f = self._make_editor_with_cues(["A", "B"])
        editor._cue_table.selectRow(1)
        editor._on_cue_context_menu(QPoint(0, 0))
        up = next(a for a in editor._cue_menu.actions() if a.text() == "Move Up")
        down = next(a for a in editor._cue_menu.actions() if a.text() == "Move Down")
        self.assertTrue(up.isEnabled())
        self.assertFalse(down.isEnabled())
        editor._cue_menu.close()

    def test_all_actions_disabled_when_no_selection(self) -> None:
        """Every cue-context-menu action is disabled when the cue table has no selection."""
        from PySide6.QtCore import QPoint
        from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.widget import (
            PropertyCueEditor,
        )
        scene = _make_scene()
        f = PropertyBasedCueFilter(scene, "pcf_ctx_empty")
        editor = PropertyCueEditor(f=f)
        editor._on_cue_context_menu(QPoint(0, 0))
        for a in editor._cue_menu.actions():
            self.assertFalse(a.isEnabled(), f"{a.text()} should be disabled on empty list")
        editor._cue_menu.close()

    def test_duplicate_cue_deep_copies(self) -> None:
        """``Duplicate`` creates an independent copy so mutations to the original don't bleed into the clone."""
        editor, f = self._make_editor_with_cues(["Alpha"])
        editor._cue_table.selectRow(0)
        editor._duplicate_cue()
        self.assertEqual(2, len(f.property_model.cues))
        orig = f.property_model.cues[0]
        clone = f.property_model.cues[1]
        self.assertEqual("Alpha (copy)", clone.name)
        # Mutating the source must not propagate into the clone.
        orig.steps[0].assignments[""].by_property["dimmer"].values["brightness"] = 0.0
        self.assertEqual(
            0.33,
            clone.steps[0].assignments[""].by_property["dimmer"].values["brightness"],
        )


if __name__ == "__main__":
    unittest.main()
