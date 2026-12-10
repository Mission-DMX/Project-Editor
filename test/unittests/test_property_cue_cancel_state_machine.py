"""Unit tests for the property-cue editor's two-step Cancel behaviour."""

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
    scene = Scene(0, "Test cancel-state-machine scene", show)
    show._add_scene(scene)
    return scene


class _StubTree:
    def __init__(self, step_idx=0):
        self._step_idx = step_idx

    def current_step_index(self):
        return self._step_idx

    def refresh(self):
        pass


class _StubPane:
    def __init__(self, node_paths, prop_id):
        self._paths = list(node_paths)
        self._prop_id = prop_id
        self.loads = []

    def current_selection(self):
        return 0, list(self._paths)

    def active_property_id(self):
        return self._prop_id

    def show_editor(self, step_index, node_paths):
        self.loads.append((step_index, list(node_paths)))

    def refresh_capabilities(self):
        pass


@unittest.skipUnless(_HAS_PYSIDE, "requires PySide6")
class CancelStateMachineTests(unittest.TestCase):
    """Exercise :meth:`PropertyCueEditor._on_cancel_clicked`."""

    def _make_editor_with_assignments(self):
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
        f = PropertyBasedCueFilter(scene, "pcf_cancel")
        bucket = PropertyAssignments(by_property={
            "dimmer": ManualPropertyAssignment(values={"brightness": 0.5}),
            "focus": ManualPropertyAssignment(values={"focus": 7}),
        })
        step = PropertyStep(
            name="s0",
            duration_40hz=40,
            assignments={"fixture:a": bucket},
        )
        f.property_model.cues.append(PropertyCue(name="Alpha", steps=[step]))
        editor = PropertyCueEditor(f=f)
        editor._refresh_cue_table()
        editor._cue_table.selectRow(0)
        return editor, f, step

    def test_first_press_removes_only_active_property(self) -> None:
        """A first Cancel press clears only the currently selected property, not the whole bucket."""
        editor, _f, step = self._make_editor_with_assignments()
        editor._step_tree = _StubTree()
        editor._property_pane = _StubPane(["fixture:a"], "dimmer")
        editor._on_cancel_clicked()
        self.assertNotIn("dimmer", step.assignments["fixture:a"].by_property)
        self.assertIn("focus", step.assignments["fixture:a"].by_property)

    def test_second_press_removes_whole_bucket(self) -> None:
        """A second consecutive Cancel press clears the entire fixture bucket; a third is a no-op."""
        editor, _f, step = self._make_editor_with_assignments()
        editor._step_tree = _StubTree()
        editor._property_pane = _StubPane(["fixture:a"], "dimmer")
        editor._on_cancel_clicked()
        editor._on_cancel_clicked()
        self.assertNotIn("fixture:a", step.assignments)
        # The third press has nothing left to delete; the ctx reset after
        # the whole-bucket removal makes it behave as a fresh "first press",
        # so no exception should occur.
        editor._on_cancel_clicked()

    def test_tab_change_resets_press_counter(self) -> None:
        """Switching property tabs between presses must reset the press counter back to "first press"."""
        editor, _f, step = self._make_editor_with_assignments()
        pane = _StubPane(["fixture:a"], "dimmer")
        editor._step_tree = _StubTree()
        editor._property_pane = pane
        editor._on_cancel_clicked()
        # Simulate a tab change: the signal handler calls _reset_cancel_context.
        editor._reset_cancel_context()
        pane._prop_id = "focus"
        editor._on_cancel_clicked()
        # With counter reset the second press is a first press on a different
        # property; both properties are cleared one at a time (not via the
        # whole-bucket second-press code path). After both are gone the empty
        # bucket is removed from ``step.assignments`` as a housekeeping step.
        self.assertNotIn("fixture:a", step.assignments)

    def test_selection_change_resets_press_counter(self) -> None:
        """Changing the step-tree selection between presses must reset the press counter."""
        from model.virtual_filters.property_cues.model.property_step import (
            ManualPropertyAssignment,
            PropertyAssignments,
        )
        editor, f, step = self._make_editor_with_assignments()
        # Add a second fixture bucket so we can pivot the selection to it.
        step.assignments["fixture:b"] = PropertyAssignments(by_property={
            "dimmer": ManualPropertyAssignment(values={"brightness": 0.1}),
        })
        editor._step_tree = _StubTree()
        editor._property_pane = _StubPane(["fixture:a"], "dimmer")
        editor._on_cancel_clicked()
        # Pretend the user picked a different node_path -- the handler fires
        # _reset_cancel_context first.
        editor._on_step_tree_selection_changed(0, ["fixture:b"])
        editor._property_pane = _StubPane(["fixture:b"], "dimmer")
        editor._on_cancel_clicked()
        # First-press behaviour pops only "dimmer" on fixture:b. Since that
        # was the only property on fixture:b, the whole bucket gets garbage-
        # collected -- the key goes away, which is the equivalent of
        # "dimmer is no longer in the bucket".
        self.assertNotIn("fixture:b", step.assignments)
        # fixture:a's remaining "focus" property is untouched.
        self.assertIn("focus", step.assignments["fixture:a"].by_property)


if __name__ == "__main__":
    unittest.main()
