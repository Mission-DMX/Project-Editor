"""Unit tests for the property-cue editor's "Save as new cue" action."""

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
    scene = Scene(0, "Test save-as-new-cue scene", show)
    show._add_scene(scene)
    return scene


@unittest.skipUnless(_HAS_PYSIDE, "requires PySide6")
class SaveAsNewCueTests(unittest.TestCase):
    """Exercise :meth:`PropertyCueEditor._on_save_as_new_cue_clicked`."""

    def _make_editor(self):
        from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.widget import (
            PropertyCueEditor,
        )
        scene = _make_scene()
        f = PropertyBasedCueFilter(scene, "pcf_save_as_new")
        return PropertyCueEditor(f=f), f

    def _seed_step(self, f, *, step_name="s0", node_assignments=None):
        """Seed the filter with a single cue + step and the given per-node assignments."""
        from model.virtual_filters.property_cues.model import PropertyCue, PropertyStep
        from model.virtual_filters.property_cues.model.property_step import (
            ManualPropertyAssignment,
            PropertyAssignments,
        )
        assignments: dict[str, PropertyAssignments] = {}
        for path, by_prop in (node_assignments or {}).items():
            bucket = PropertyAssignments(by_property={})
            for pid, values in by_prop.items():
                bucket.by_property[pid] = ManualPropertyAssignment(values=dict(values))
            assignments[path] = bucket
        cue = PropertyCue(
            name="Alpha",
            steps=[
                PropertyStep(
                    name=step_name,
                    duration_40hz=120,
                    fade_in_40hz=8,
                    assignments=assignments,
                ),
            ],
        )
        f.property_model.cues.append(cue)
        return cue

    def test_step_level_selection_deep_copies_whole_step(self) -> None:
        """Save-as-new-cue with step-level selection deep-copies the whole step into the new cue."""
        editor, f = self._make_editor()
        self._seed_step(f, node_assignments={
            "": {"dimmer": {"brightness": 0.5}},
            "fixture:a": {"color": {"colors": {0: "180.0,1.0,0.5"}}},
        })
        editor._refresh_cue_table()
        editor._cue_table.selectRow(0)

        class _Tree:
            def current_step_index(self):
                return 0

        class _Pane:
            def current_selection(self):
                return 0, [""]

        editor._step_tree = _Tree()
        editor._property_pane = _Pane()
        editor._on_save_as_new_cue_clicked()

        self.assertEqual(2, len(f.property_model.cues))
        new_cue = f.property_model.cues[1]
        self.assertEqual("Alpha (new)", new_cue.name)
        self.assertEqual(1, len(new_cue.steps))
        new_step = new_cue.steps[0]
        self.assertEqual(120, new_step.duration_40hz)
        self.assertEqual(8, new_step.fade_in_40hz)
        self.assertTrue(new_step.name.endswith("(new)"))
        # deep copy: mutating the source step's assignments must not affect the new one
        src = f.property_model.cues[0].steps[0]
        src.assignments[""].by_property["dimmer"].values["brightness"] = 0.0
        self.assertEqual(
            0.5,
            new_step.assignments[""].by_property["dimmer"].values["brightness"],
        )

    def test_fixture_level_selection_promotes_to_step_level(self) -> None:
        """A fixture-level selection is promoted into the step-level ("") bucket of the new cue."""
        editor, f = self._make_editor()
        self._seed_step(f, node_assignments={
            "fixture:a": {"dimmer": {"brightness": 0.75}},
        })
        editor._refresh_cue_table()
        editor._cue_table.selectRow(0)

        class _Tree:
            def current_step_index(self):
                return 0

        class _Pane:
            def current_selection(self):
                return 0, ["fixture:a"]

        editor._step_tree = _Tree()
        editor._property_pane = _Pane()
        editor._on_save_as_new_cue_clicked()

        new_step = f.property_model.cues[1].steps[0]
        # The new step's assignments only carry the promoted step-level bucket;
        # the original "fixture:a" path is not present.
        self.assertIn("", new_step.assignments)
        self.assertNotIn("fixture:a", new_step.assignments)
        self.assertEqual(
            0.75,
            new_step.assignments[""].by_property["dimmer"].values["brightness"],
        )
        # Timings carry through.
        self.assertEqual(120, new_step.duration_40hz)
        self.assertEqual(8, new_step.fade_in_40hz)

    def test_multi_fixture_selection_later_entry_wins(self) -> None:
        """When multiple fixtures are selected, overlapping properties resolve to the last-selected fixture's values."""
        editor, f = self._make_editor()
        self._seed_step(f, node_assignments={
            "fixture:a": {"dimmer": {"brightness": 0.2}},
            "fixture:b": {"dimmer": {"brightness": 0.9}, "focus": {"focus": 10}},
        })
        editor._refresh_cue_table()
        editor._cue_table.selectRow(0)

        class _Tree:
            def current_step_index(self):
                return 0

        class _Pane:
            def current_selection(self):
                # order matters: later ("fixture:b") wins on the overlapping "dimmer"
                return 0, ["fixture:a", "fixture:b"]

        editor._step_tree = _Tree()
        editor._property_pane = _Pane()
        editor._on_save_as_new_cue_clicked()

        new_step = f.property_model.cues[1].steps[0]
        self.assertEqual(
            0.9,
            new_step.assignments[""].by_property["dimmer"].values["brightness"],
        )
        self.assertEqual(
            10,
            new_step.assignments[""].by_property["focus"].values["focus"],
        )


if __name__ == "__main__":
    unittest.main()
