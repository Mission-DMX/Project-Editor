"""Unit tests for the WP13 PresetEditorDialog."""

from __future__ import annotations

import gc
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

_HAS_PYSIDE = importlib.util.find_spec("PySide6") is not None

_qapp = None


def setUpModule() -> None:  # noqa: N802 - unittest hook naming
    """Spin up a shared QApplication and disable GC for the preset-dialog tests."""
    global _qapp
    if not _HAS_PYSIDE:
        return
    from PySide6.QtWidgets import QApplication
    _qapp = QApplication.instance() or QApplication(sys.argv)
    gc.disable()


def tearDownModule() -> None:  # noqa: N802 - unittest hook naming
    """Re-enable Python's garbage collector after the preset-dialog tests."""
    gc.enable()


@unittest.skipUnless(_HAS_PYSIDE, "PresetEditorDialog requires PySide6")
class PresetEditorDialogTests(unittest.TestCase):
    """Verify PresetEditorDialog save flow, data loss guards and preset listing."""

    def _tmpdir(self) -> Path:
        """Create a scoped temporary directory and schedule its cleanup."""
        tmp = tempfile.mkdtemp(prefix="preset_test_")
        self.addCleanup(lambda: _rmtree(Path(tmp)))
        return Path(tmp)

    def test_round_trip(self) -> None:
        """Verify saving a new preset writes JSON and round-trips through the library loader."""
        from model.virtual_filters.property_cues.presets import PresetHintType, load_preset_library
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("dimmer")
        dialog._name_edit.setText("Test")
        dialog._description_edit.setPlainText("Just a tiny preset.")
        dialog._add_hint_row(hint_id="speed", hint_type="float", default="60")
        dialog._add_kf_row(duration_expr="1.0")

        dialog._save()

        file_path = user_dir / "Test.json"
        self.assertTrue(file_path.is_file(), f"expected preset to be written to {file_path}")

        empty_builtin = self._tmpdir()
        library = load_preset_library(builtin_dir=str(empty_builtin), user_dir=str(user_dir))
        self.assertIn("Test", library)
        preset = library["Test"]
        self.assertEqual("dimmer", preset.applies_for)
        self.assertEqual("Test", preset.name)
        self.assertEqual(1, len(preset.hints))
        self.assertEqual("speed", preset.hints[0].id)
        self.assertEqual(PresetHintType.FLOAT, preset.hints[0].type)

        self.assertIsNotNone(dialog.result_preset())
        self.assertEqual("Test", dialog.result_preset().name)

    def test_builtin_opened_saves_to_user(self) -> None:
        """Verify editing a built-in preset writes a copy to the user dir and leaves the shipped file intact."""
        from model.virtual_filters.property_cues.presets import (
            EffectPreset,
            PresetHintSpec,
            PresetHintType,
            PresetKeyFrameEntry,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        builtin_dir = self._tmpdir()
        builtin_path = builtin_dir / "ShippedPreset.json"
        builtin_path.write_text("{\"original\": true}", encoding="utf-8")
        shipped_bytes = builtin_path.read_bytes()

        shipped = EffectPreset(
            name="Shipped",
            description="Shipped",
            applies_for="position",
            hints=(PresetHintSpec(id="speed", type=PresetHintType.FLOAT, default=60),),
            kf_requests=(PresetKeyFrameEntry(duration_expr="1.0", channel_exprs={"pan_value": "0"}),),
            source_path=str(builtin_path),
            is_builtin=True,
        )

        dialog = PresetEditorDialog(existing=shipped, user_dir=user_dir)
        dialog._name_edit.setText("Test2")

        dialog._save()

        self.assertTrue((user_dir / "Test2.json").is_file())
        self.assertFalse((user_dir / "Shipped.json").is_file())
        self.assertEqual(shipped_bytes, builtin_path.read_bytes(), "built-in preset must not be modified")

    def test_open_folder_creates_and_opens_user_dir(self) -> None:
        """The "Open preset folder" button must create the dir and hand it to the OS."""
        from PySide6.QtCore import QUrl
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor import (
            dialog as dialog_module,
        )

        user_dir = self._tmpdir() / "freshly_created"
        self.assertFalse(user_dir.exists())
        editor = dialog_module.PresetEditorDialog(user_dir=user_dir)

        opened: list[QUrl] = []

        class _StubDesktopServices:
            @staticmethod
            def openUrl(url: QUrl) -> bool:
                opened.append(url)
                return True

        original = dialog_module.QDesktopServices
        dialog_module.QDesktopServices = _StubDesktopServices  # type: ignore[assignment]
        try:
            editor._on_open_folder_clicked()
        finally:
            dialog_module.QDesktopServices = original  # type: ignore[assignment]

        self.assertTrue(user_dir.is_dir(),
                        "Clicking Open preset folder must create the directory if missing")
        self.assertEqual(1, len(opened))
        self.assertEqual(str(user_dir), opened[0].toLocalFile())

    def test_shadow_builtin_name_requires_confirmation(self) -> None:
        """Saving under a built-in's name must prompt and respect No.

        The prompt is non-blocking (:class:`YesNoDialog`), so the test
        intercepts :meth:`_prompt_shadow_builtin` and simulates "No" by
        simply not invoking the ``on_yes`` callback.
        """
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("position")
        dialog._name_edit.setText("Circle")  # matches a shipped built-in
        dialog._add_kf_row(duration_expr="1.0")

        prompted: list[str] = []

        def refuse(name: str, _on_yes: object) -> None:
            prompted.append(name)

        dialog._prompt_shadow_builtin = refuse  # type: ignore[assignment]
        dialog._save()

        self.assertEqual(["Circle"], prompted,
                         "User must be asked before shadowing a built-in preset")
        self.assertEqual([], list(user_dir.glob("*.json")),
                         "Refusing the confirmation must not write a preset file")
        self.assertIsNone(dialog.result_preset())

    def test_shadow_builtin_name_accepting_writes_file(self) -> None:
        """Confirming the shadow prompt must proceed with the save."""
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("position")
        dialog._name_edit.setText("Circle")  # matches a shipped built-in
        dialog._add_kf_row(duration_expr="1.0")

        # Simulate "Yes" by firing the ``on_yes`` callback the prompt would
        # pass to YesNoDialog.
        dialog._prompt_shadow_builtin = lambda _name, on_yes: on_yes()  # type: ignore[assignment]
        dialog._save()

        self.assertTrue((user_dir / "Circle.json").is_file(),
                        "Confirming the prompt must write the preset to the user dir")
        self.assertIsNotNone(dialog.result_preset())

    def test_validation_failure_shows_msgbox(self) -> None:
        """Verify an invalid preset name shows a warning QMessageBox and writes no file."""
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("dimmer")
        dialog._name_edit.setText("")

        self.assertFalse(dialog.isVisible())
        dialog._save()

        self.assertIsNotNone(dialog._msgbox, "a QMessageBox should have been stored on the dialog")
        from PySide6.QtWidgets import QMessageBox
        self.assertIsInstance(dialog._msgbox, QMessageBox)
        self.assertEqual([], list(user_dir.glob("*.json")))
        self.assertIsNone(dialog.result_preset())
        self.assertEqual(QMessageBox.Icon.Warning, dialog._msgbox.icon())

    def test_cancel_returns_none(self) -> None:
        """Verify rejecting the dialog yields a None result preset."""
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog.reject()
        self.assertIsNone(dialog.result_preset())

    def test_dialog_lists_applicable_properties(self) -> None:
        """Verify the applies-to list exposes the expected property targets."""
        from PySide6.QtCore import Qt
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        ids = [
            dialog._applies_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(dialog._applies_list.count())
        ]
        for expected in ("dimmer", "position", "color"):
            self.assertIn(expected, ids)

    def test_keyframe_entry_round_trips(self) -> None:
        """Verify a keyframe entry with channel expressions round-trips through save and load."""
        from model.virtual_filters.property_cues.presets import load_preset_library
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("position")
        dialog._name_edit.setText("Posed")
        dialog._add_kf_row(
            duration_expr="2.5",
            channel_exprs={
                "pan_value": "42",
                "pan_curvesel": "1",
                "tilt_value": "17",
                "tilt_curvesel": "2",
            },
        )

        dialog._save()

        empty_builtin = self._tmpdir()
        library = load_preset_library(builtin_dir=str(empty_builtin), user_dir=str(user_dir))
        preset = library["Posed"]
        self.assertEqual(1, len(preset.kf_requests))
        entry = preset.kf_requests[0]
        self.assertEqual("2.5", entry.duration_expr)
        self.assertEqual("42", entry.channel_exprs["pan_value"])
        self.assertEqual("17", entry.channel_exprs["tilt_value"])


    def test_dimmer_channels_match_compiler(self) -> None:
        """Regression: the dialog's dimmer channel list must match what the compiler emits.

        Before L12 the dialog listed ``brightness`` but the compiler's raw
        name is ``brightness_raw``; the resulting preset compiled to a
        constant brightness of 0 because ``brightness`` never showed up in
        the solver's channel set.
        """
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            _PROPERTY_CHANNELS,
        )
        dimmer_channels = _PROPERTY_CHANNELS["dimmer"]
        self.assertIn("brightness_raw", dimmer_channels)
        self.assertNotIn("brightness", dimmer_channels)

    def test_beam_channels_no_focus_include_prism(self) -> None:
        """Regression: beam channel list reflects BeamProperty (no focus; prism present)."""
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            _PROPERTY_CHANNELS,
        )
        beam = _PROPERTY_CHANNELS["beam"]
        self.assertNotIn("focus", beam)
        self.assertIn("prism_selection", beam)
        self.assertIn("prism_rotation", beam)

    def test_filename_sanitisation_round_trips(self) -> None:
        """Regression: names with spaces or unsafe chars get a safe filename."""
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )
        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("dimmer")
        dialog._name_edit.setText("Hero Spot / foo")
        dialog._save()
        files = sorted(p.name for p in user_dir.glob("*.json"))
        self.assertEqual(1, len(files), f"Expected one preset file, got {files}")
        for ch in (" ", "/", "\\", ":"):
            self.assertNotIn(ch, files[0])

    def test_rename_in_user_dir_deletes_old_file(self) -> None:
        """Regression: renaming a user preset drops the old JSON file."""
        from model.virtual_filters.property_cues.presets import load_preset_library
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )
        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("dimmer")
        dialog._name_edit.setText("OriginalName")
        dialog._save()
        self.assertTrue((user_dir / "OriginalName.json").is_file())

        # Reload the preset and open it for editing.
        empty_builtin = self._tmpdir()
        library = load_preset_library(builtin_dir=str(empty_builtin), user_dir=str(user_dir))
        preset = library["OriginalName"]
        dialog2 = PresetEditorDialog(existing=preset, user_dir=user_dir)
        dialog2._name_edit.setText("Renamed")
        dialog2._save()

        files = sorted(p.name for p in user_dir.glob("*.json"))
        self.assertEqual(["Renamed.json"], files,
                         f"Expected only the renamed file; got {files}")

    def test_applies_for_change_preserves_channel_exprs(self) -> None:
        """Regression: switching applies_for back and forth preserves per-channel values."""
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )
        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("position")
        dialog._add_kf_row(
            duration_expr="1.0",
            channel_exprs={"pan_value": "42", "tilt_value": "17"},
        )
        # Switch to a different applies_for and back.
        dialog._set_only_applies_for("dimmer")
        dialog._set_only_applies_for("position")
        # The pan_value and tilt_value expressions must still be in place
        # because they live in the passthrough map when position's columns
        # are rebuilt.
        self.assertEqual(1, dialog._kf_table.rowCount())
        exprs = dialog._collect_kf_blob()
        self.assertIn("pan_value", exprs[0]["channels"])
        self.assertIn("tilt_value", exprs[0]["channels"])
        self.assertEqual("42", exprs[0]["channels"]["pan_value"])
        self.assertEqual("17", exprs[0]["channels"]["tilt_value"])

    def test_load_builtin_resets_original_source(self) -> None:
        """Importing a built-in via the Load button must not point save at the built-in file."""
        from model.virtual_filters.property_cues.presets import (
            EffectPreset,
            PresetHintSpec,
            PresetHintType,
            PresetKeyFrameEntry,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        builtin_dir = self._tmpdir()
        builtin_path = builtin_dir / "Shipped.json"
        builtin_path.write_text("{}", encoding="utf-8")
        shipped = EffectPreset(
            name="Shipped",
            description="Shipped preset",
            applies_for="dimmer",
            hints=(PresetHintSpec(id="speed", type=PresetHintType.FLOAT, default=60),),
            kf_requests=(PresetKeyFrameEntry(duration_expr="1.0", channel_exprs={"brightness_raw": "0"}),),
            source_path=str(builtin_path),
            is_builtin=True,
        )

        # Seed the dialog with a user preset so _clear_all has something to reset.
        user_existing = EffectPreset(
            name="MyUser",
            description="",
            applies_for="dimmer",
            hints=(PresetHintSpec(id="x", type=PresetHintType.FLOAT, default=0),),
            kf_requests=(PresetKeyFrameEntry(duration_expr="1.0", channel_exprs={}),),
            source_path=str(user_dir / "MyUser.json"),
            is_builtin=False,
        )
        (user_dir / "MyUser.json").write_text("{}", encoding="utf-8")
        dialog = PresetEditorDialog(existing=user_existing, user_dir=user_dir)
        self.assertIsNotNone(dialog._original_source_path)
        self.assertEqual(1, dialog._hints_table.rowCount())

        dialog._clear_all()
        dialog._populate_from(shipped)

        self.assertIsNone(dialog._original_source_path,
                          "Loading a built-in must not wire save to overwrite it")
        self.assertEqual(1, dialog._hints_table.rowCount(),
                         "_clear_all should prevent hints from accumulating")
        self.assertEqual("Shipped", dialog._name_edit.text())

    def test_load_picker_lists_user_and_builtin(self) -> None:
        """The picker groups user and built-in presets and returns the selection."""
        from model.virtual_filters.property_cues.presets import (
            EffectPreset,
            PresetHintSpec,
            PresetHintType,
            PresetKeyFrameEntry,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            _PresetPickerDialog,
        )

        user_preset = EffectPreset(
            name="Alpha",
            description="user one",
            applies_for="dimmer",
            hints=(PresetHintSpec(id="x", type=PresetHintType.FLOAT, default=0),),
            kf_requests=(PresetKeyFrameEntry(duration_expr="1.0", channel_exprs={}),),
            source_path="/tmp/Alpha.json",
            is_builtin=False,
        )
        builtin_preset = EffectPreset(
            name="Beta",
            description="built-in one",
            applies_for="dimmer",
            hints=(PresetHintSpec(id="x", type=PresetHintType.FLOAT, default=0),),
            kf_requests=(PresetKeyFrameEntry(duration_expr="1.0", channel_exprs={}),),
            source_path="/tmp/Beta.json",
            is_builtin=True,
        )

        picker = _PresetPickerDialog([user_preset, builtin_preset])
        labels = [picker._list.item(i).text() for i in range(picker._list.count())]
        self.assertIn("Alpha", labels)
        self.assertIn("Beta", labels)
        self.assertTrue(any("User presets" in label for label in labels))
        self.assertTrue(any("Built-in presets" in label for label in labels))

    def test_multi_property_checks_add_columns(self) -> None:
        """Checking a second property must add that property's channels as kf columns."""
        from PySide6.QtCore import Qt
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )
        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("position")
        single_cols = dialog._kf_table.columnCount()

        # Check dimmer in addition; brightness_raw must become a column.
        for row in range(dialog._applies_list.count()):
            item = dialog._applies_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == "dimmer":
                item.setCheckState(Qt.CheckState.Checked)
                break
        self.assertGreater(dialog._kf_table.columnCount(), single_cols,
                           "Enabling a second property must widen the kf table")
        headers = [
            dialog._kf_table.horizontalHeaderItem(c).text()
            for c in range(dialog._kf_table.columnCount())
            if dialog._kf_table.horizontalHeaderItem(c) is not None
        ]
        self.assertIn("pan_value", headers)
        self.assertIn("brightness_raw", headers)

    def test_at_least_one_property_must_stay_checked(self) -> None:
        """Unchecking the last checked property must snap back to checked."""
        from PySide6.QtCore import Qt
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )
        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("dimmer")
        # Attempt to uncheck the one remaining property.
        for row in range(dialog._applies_list.count()):
            item = dialog._applies_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == "dimmer":
                item.setCheckState(Qt.CheckState.Unchecked)
                break
        self.assertEqual(["dimmer"], dialog._checked_property_ids(),
                         "Dialog must enforce at least one checked property")

    def test_populate_auto_checks_properties_whose_channels_are_authored(self) -> None:
        """Loading pan_sweep must auto-check dimmer so brightness_raw appears as a column."""
        from model.virtual_filters.property_cues.presets import (
            EffectPreset,
            PresetHintSpec,
            PresetHintType,
            PresetKeyFrameEntry,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )
        user_dir = self._tmpdir()
        preset = EffectPreset(
            name="PanSweepish",
            description="",
            applies_for="position",
            hints=(PresetHintSpec(id="x", type=PresetHintType.FLOAT, default=0),),
            kf_requests=(
                PresetKeyFrameEntry(
                    duration_expr="1.0",
                    channel_exprs={"pan_value": "0", "brightness_raw": "0.5"},
                ),
            ),
            source_path=str(user_dir / "PanSweepish.json"),
            is_builtin=False,
        )
        (user_dir / "PanSweepish.json").write_text("{}", encoding="utf-8")

        dialog = PresetEditorDialog(existing=preset, user_dir=user_dir)
        checked = dialog._checked_property_ids()
        self.assertIn("position", checked)
        self.assertIn("dimmer", checked)
        headers = [
            dialog._kf_table.horizontalHeaderItem(c).text()
            for c in range(dialog._kf_table.columnCount())
            if dialog._kf_table.horizontalHeaderItem(c) is not None
        ]
        self.assertIn("brightness_raw", headers)
        self.assertIn("pan_value", headers)

    def test_multi_property_save_round_trips_channels(self) -> None:
        """Saving a multi-property preset must persist channels from every selected property."""
        from PySide6.QtCore import Qt
        from model.virtual_filters.property_cues.presets import load_preset_library
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("position")
        for row in range(dialog._applies_list.count()):
            item = dialog._applies_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == "dimmer":
                item.setCheckState(Qt.CheckState.Checked)
                break
        dialog._name_edit.setText("CrossProp")
        dialog._add_kf_row(
            duration_expr="2.0",
            channel_exprs={"pan_value": "0.5", "brightness_raw": "0.8"},
        )
        dialog._save()

        empty_builtin = self._tmpdir()
        library = load_preset_library(builtin_dir=str(empty_builtin), user_dir=str(user_dir))
        self.assertIn("CrossProp", library)
        preset = library["CrossProp"]
        self.assertEqual("position", preset.applies_for)
        self.assertEqual(1, len(preset.kf_requests))
        channels = preset.kf_requests[0].channel_exprs
        self.assertEqual("0.5", channels.get("pan_value"))
        self.assertEqual("0.8", channels.get("brightness_raw"))

    def test_color_hint_default_preserved_on_round_trip(self) -> None:
        """Regression: colour hint defaults are preserved as the ``"H,S,I"`` string."""
        from model.virtual_filters.property_cues.presets import (
            EffectPreset,
            PresetHintSpec,
            PresetHintType,
            PresetKeyFrameEntry,
            load_preset_library,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )
        user_dir = self._tmpdir()
        existing = EffectPreset(
            name="ColorHintPreset",
            description="Carries a colour hint",
            applies_for="color",
            hints=(PresetHintSpec(id="start_color", type=PresetHintType.COLOR, default="120.0,1.0,1.0"),),
            kf_requests=(PresetKeyFrameEntry(duration_expr="1.0", channel_exprs={"color": "{{start_color}}"}),),
            source_path=str(user_dir / "ColorHintPreset.json"),
            is_builtin=False,
        )
        # Pre-seed the file so the library loader can find it after rewrite.
        (user_dir / "ColorHintPreset.json").write_text("{}", encoding="utf-8")

        dialog = PresetEditorDialog(existing=existing, user_dir=user_dir)
        dialog._save()

        empty_builtin = self._tmpdir()
        library = load_preset_library(builtin_dir=str(empty_builtin), user_dir=str(user_dir))
        reloaded = library["ColorHintPreset"]
        self.assertEqual(1, len(reloaded.hints))
        self.assertEqual(PresetHintType.COLOR, reloaded.hints[0].type)
        self.assertEqual("120.0,1.0,1.0", reloaded.hints[0].default)

    def test_time_hint_default_preserved_on_round_trip(self) -> None:
        """Regression: time hint defaults are preserved as a float seconds value."""
        from model.virtual_filters.property_cues.presets import (
            EffectPreset,
            PresetHintSpec,
            PresetHintType,
            PresetKeyFrameEntry,
            load_preset_library,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )
        user_dir = self._tmpdir()
        existing = EffectPreset(
            name="TimeHintPreset",
            description="Carries a time hint",
            applies_for="dimmer",
            hints=(PresetHintSpec(id="hold_s", type=PresetHintType.TIME, default=2.5, minimum=0.0, maximum=60.0),),
            kf_requests=(PresetKeyFrameEntry(duration_expr="{{hold_s}}", channel_exprs={"brightness_raw": "1.0"}),),
            source_path=str(user_dir / "TimeHintPreset.json"),
            is_builtin=False,
        )
        (user_dir / "TimeHintPreset.json").write_text("{}", encoding="utf-8")

        dialog = PresetEditorDialog(existing=existing, user_dir=user_dir)
        dialog._save()

        empty_builtin = self._tmpdir()
        library = load_preset_library(builtin_dir=str(empty_builtin), user_dir=str(user_dir))
        reloaded = library["TimeHintPreset"]
        self.assertEqual(1, len(reloaded.hints))
        self.assertEqual(PresetHintType.TIME, reloaded.hints[0].type)
        self.assertEqual(2.5, float(reloaded.hints[0].default))


@unittest.skipUnless(_HAS_PYSIDE, "PresetEditorDialog requires PySide6")
class PresetEditorDialogTransitionTest(unittest.TestCase):
    """Verify per-channel transitions round-trip through the preset editor dialog."""

    def _tmpdir(self) -> Path:
        tmp = tempfile.mkdtemp(prefix="preset_transition_test_")
        self.addCleanup(lambda: _rmtree(Path(tmp)))
        return Path(tmp)

    def test_round_trip_with_transition(self) -> None:
        """Pick a non-linear transition on one channel, save, reload, assert it stuck."""
        from PySide6.QtWidgets import QComboBox

        from model.virtual_filters.property_cues.presets import load_preset_library
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("dimmer")
        dialog._name_edit.setText("TransTest")
        dialog._add_kf_row(duration_expr="1.0")

        # Flip the "brightness" column's transition combo to Sigmoidal. Column
        # layout per row is: duration, (expr, transition)*, remove_button.
        channels = dialog._channels_for_selected_properties()
        self.assertIn("brightness_raw", channels)
        channel_idx = channels.index("brightness_raw")
        transition_col = 2 * channel_idx + 2
        combo = dialog._kf_table.cellWidget(0, transition_col)
        self.assertIsInstance(combo, QComboBox)
        sig_idx = combo.findData("sig")
        self.assertGreaterEqual(sig_idx, 0, "Sigmoidal must be in the transition combo")
        combo.setCurrentIndex(sig_idx)

        dialog._save()

        empty_builtin = self._tmpdir()
        library = load_preset_library(builtin_dir=str(empty_builtin), user_dir=str(user_dir))
        self.assertIn("TransTest", library)
        reloaded = library["TransTest"]
        self.assertEqual(1, len(reloaded.kf_requests))
        self.assertEqual(
            {"brightness_raw": "sig"},
            dict(reloaded.kf_requests[0].channel_transitions),
        )

    def test_default_save_has_no_channel_transitions_key(self) -> None:
        """A row left on "(inherit)" must not emit a channel_transitions key.

        Keeps the saved JSON identical in shape to pre-feature presets so
        round-tripping a built-in-shaped preset doesn't bloat the file.
        """
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
            PresetEditorDialog,
        )

        user_dir = self._tmpdir()
        dialog = PresetEditorDialog(user_dir=user_dir)
        dialog._set_only_applies_for("dimmer")
        dialog._name_edit.setText("NoOverride")
        dialog._add_kf_row(duration_expr="1.0")

        dialog._save()

        saved_path = user_dir / "NoOverride.json"
        import json
        blob = json.loads(saved_path.read_text(encoding="utf-8"))
        for entry in blob["kf_requests"]:
            self.assertNotIn(
                "channel_transitions", entry,
                "An all-inherit row must not persist an empty channel_transitions map",
            )


def _rmtree(path: Path) -> None:
    import shutil
    try:
        shutil.rmtree(path)
    except OSError:
        pass


if __name__ == "__main__":
    unittest.main()
