"""Headless tests for the property-cue fixture-selection wizard (WP6).

The entire module is skipped when PySide6 is not importable so the pure
Python helpers can still be exercised in environments that lack Qt.
"""

from __future__ import annotations

import importlib.util
import sys
import unittest
from unittest.mock import MagicMock

_PYSIDE6_AVAILABLE = importlib.util.find_spec("PySide6") is not None


_qapp = None


def _ensure_qapp():
    global _qapp
    if not _PYSIDE6_AVAILABLE:
        return None
    from PySide6.QtWidgets import QApplication

    _qapp = QApplication.instance() or QApplication(sys.argv)
    return _qapp


def setUpModule() -> None:  # noqa: N802 — unittest hook naming
    """Spin up a shared QApplication for every test that imports Qt widgets."""
    _ensure_qapp()


@unittest.skipUnless(_PYSIDE6_AVAILABLE, "PySide6 required")
class CapabilityDiscoveryTests(unittest.TestCase):
    """Pure-Python coverage of ``capability_discovery.discover_capabilities``.

    Fixtures are built as :class:`MagicMock` because a real ``UsedFixture``
    requires a full ``BoardConfiguration``, an ``OflFixture`` and a wired
    broadcaster. The wizard only touches ``fixture_channels``,
    ``channel_template`` and the capability types, which are easy to stub.
    """

    def _make_fixture_with_capabilities(self, pairs):
        """Build a fixture mock from ``[(channel_name, capability_type), ...]`` pairs."""
        channels = []
        for channel_name, cap_type in pairs:
            capability = MagicMock()
            capability.type = cap_type
            template = MagicMock()
            template.get_capabilities.return_value = [capability]
            channel = MagicMock()
            channel.name = channel_name
            channel.channel_template = template
            channels.append(channel)
        fixture = MagicMock()
        fixture.fixture_channels = tuple(channels)
        return fixture

    def test_capability_discovery_pan_tilt_maps_to_position(self) -> None:
        """Verify PAN+TILT capability channels map to the position capability."""
        from model.ofl.ofl_fixture import CapabilityType
        from model.ofl.capability_discovery import discover_capabilities

        fixture = self._make_fixture_with_capabilities(
            [("Pan", CapabilityType.PAN), ("Tilt", CapabilityType.TILT)]
        )
        self.assertEqual(discover_capabilities([fixture]), {"position"})

    def test_capability_discovery_colour_only(self) -> None:
        """Verify RGB color-intensity channels map to the color capability."""
        from model.ofl.ofl_fixture import CapabilityType
        from model.ofl.capability_discovery import discover_capabilities

        fixture = self._make_fixture_with_capabilities(
            [
                ("Red", CapabilityType.COLOR_INTENSITY),
                ("Green", CapabilityType.COLOR_INTENSITY),
                ("Blue", CapabilityType.COLOR_INTENSITY),
            ]
        )
        self.assertEqual(discover_capabilities([fixture]), {"color"})

    def test_capability_discovery_gobo_wheel_from_slot_types(self) -> None:
        """A wheel whose slots are typed GOBO should surface GOBO regardless of name."""
        from model.ofl.ofl_fixture import WheelSlotType
        from model.ofl.capability_discovery import discover_capabilities

        colour_slot = MagicMock(); colour_slot.type = WheelSlotType.COLOR
        gobo_slot = MagicMock(); gobo_slot.type = WheelSlotType.GOBO
        colour_wheel = MagicMock(); colour_wheel.slots = [colour_slot]
        gobo_wheel = MagicMock(); gobo_wheel.slots = [gobo_slot]

        fixture_colour = self._make_fixture_with_capabilities([])
        fixture_colour._fixture = MagicMock(); fixture_colour._fixture.wheels = {"Colour Wheel": colour_wheel}
        fixture_gobo = self._make_fixture_with_capabilities([])
        fixture_gobo._fixture = MagicMock(); fixture_gobo._fixture.wheels = {"Gobo Wheel": gobo_wheel}
        fixture_without_wheel = self._make_fixture_with_capabilities([])
        fixture_without_wheel._fixture = MagicMock(); fixture_without_wheel._fixture.wheels = {}

        self.assertEqual(discover_capabilities([fixture_colour]), {"color"})
        self.assertEqual(discover_capabilities([fixture_gobo]), {"gobo"})
        self.assertEqual(discover_capabilities([fixture_without_wheel]), set())

    def test_gobo_wheels_of_returns_only_gobo_wheels(self) -> None:
        """Verify ``gobo_wheels_of`` filters out non-gobo wheels."""
        from model.ofl.ofl_fixture import WheelSlotType
        from model.ofl.capability_discovery import gobo_wheels_of

        colour_slot = MagicMock(); colour_slot.type = WheelSlotType.COLOR
        gobo_slot = MagicMock(); gobo_slot.type = WheelSlotType.GOBO
        colour_wheel = MagicMock(); colour_wheel.slots = [colour_slot]
        gobo_wheel = MagicMock(); gobo_wheel.slots = [gobo_slot]
        fixture = MagicMock()
        fixture._fixture = MagicMock(); fixture._fixture.wheels = {
            "Colour Wheel": colour_wheel, "Gobo Wheel": gobo_wheel,
        }
        wheels = gobo_wheels_of(fixture)
        self.assertEqual([n for n, _ in wheels], ["Gobo Wheel"])

    def test_capability_discovery_unknown_type_skipped(self) -> None:
        """Verify unknown capability types (e.g. FOG) are skipped in discovery."""
        from model.ofl.ofl_fixture import CapabilityType
        from model.ofl.capability_discovery import discover_capabilities

        fixture = self._make_fixture_with_capabilities(
            [("Fog Out", CapabilityType.FOG)]
        )
        self.assertEqual(discover_capabilities([fixture]), set())


@unittest.skipUnless(_PYSIDE6_AVAILABLE, "PySide6 required")
class WizardHeadlessTests(unittest.TestCase):
    """Round-trip and data-loss checks that drive the wizard without exec()."""

    def setUp(self) -> None:
        """Ensure a QApplication exists before each wizard test."""
        _ensure_qapp()

    def _make_board(self, fixtures):
        board = MagicMock()
        board.fixtures = list(fixtures)
        board.stage_config = None
        return board

    def _make_fixture_stub(self, uuid: str, name: str = "F"):
        from model.ofl.ofl_fixture import CapabilityType

        fixture = MagicMock()
        fixture.uuid = uuid
        fixture.name = name
        fixture.name_on_stage = name
        fixture.short_name = name
        fixture.universe_id = 1
        fixture.start_index = 0
        capability = MagicMock()
        capability.type = CapabilityType.COLOR_INTENSITY
        template = MagicMock()
        template.get_capabilities.return_value = [capability]
        channel = MagicMock()
        channel.name = "Red"
        channel.channel_template = template
        fixture.fixture_channels = (channel,)
        return fixture

    def test_wizard_round_trips_selection(self) -> None:
        """Verify the wizard preserves the initial fixture selection when accepted unchanged."""
        from model.virtual_filters.property_cues.model.fixture_selection import (
            EnabledCapability,
            FixtureSelection,
            FixtureSelectionEntry,
            SelectionEntryKind,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.wizard import (
            FixtureSelectionWizard,
        )

        fixture_a = self._make_fixture_stub("fixture-a", "A")
        fixture_b = self._make_fixture_stub("fixture-b", "B")
        board = self._make_board([fixture_a, fixture_b])

        initial = FixtureSelection(
            entries=[
                FixtureSelectionEntry(kind=SelectionEntryKind.FIXTURE, id="fixture-a"),
                FixtureSelectionEntry(kind=SelectionEntryKind.FIXTURE, id="fixture-b"),
            ],
            enabled_capabilities={EnabledCapability.COLOR},
        )

        wizard = FixtureSelectionWizard(board, initial=initial)
        # Advance to the capability page so initializePage runs.
        wizard.restart()
        wizard.next()
        self.assertIs(wizard.currentPage(), wizard._capability_page)  # type: ignore[attr-defined]
        # Accept without changing anything.
        wizard.accept()

        result = wizard.result_selection()
        self.assertIsNotNone(result)
        self.assertEqual(
            {(e.kind, e.id) for e in result.entries},
            {(e.kind, e.id) for e in initial.entries},
        )
        self.assertEqual(result.enabled_capabilities, initial.enabled_capabilities)

    def test_wizard_warns_on_data_loss(self) -> None:
        """Verify the wizard shows a non-blocking QMessageBox when a selection change loses data."""
        from PySide6.QtWidgets import QMessageBox

        from model.virtual_filters.property_cues.model.fixture_selection import (
            EnabledCapability,
            FixtureSelection,
            FixtureSelectionEntry,
            SelectionEntryKind,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.wizard import (
            FixtureSelectionWizard,
        )

        fixture_a = self._make_fixture_stub("fixture-a", "A")
        fixture_b = self._make_fixture_stub("fixture-b", "B")
        board = self._make_board([fixture_a, fixture_b])

        initial = FixtureSelection(
            entries=[
                FixtureSelectionEntry(kind=SelectionEntryKind.FIXTURE, id="fixture-a"),
                FixtureSelectionEntry(kind=SelectionEntryKind.FIXTURE, id="fixture-b"),
            ],
            enabled_capabilities={EnabledCapability.COLOR},
        )

        wizard = FixtureSelectionWizard(board, initial=initial)
        # Uncheck fixture-b on the picker page.
        picker = wizard._picker_page  # type: ignore[attr-defined]
        from PySide6.QtCore import Qt

        for i in range(picker._fixture_root.childCount()):  # type: ignore[attr-defined]
            child = picker._fixture_root.child(i)  # type: ignore[attr-defined]
            entry = child.data(0, Qt.ItemDataRole.UserRole + 1)
            if entry is not None and entry.id == "fixture-b":
                child.setCheckState(0, Qt.CheckState.Unchecked)

        # Intercept the QMessageBox by patching .show() to capture self.
        captured: dict[str, QMessageBox] = {}
        original_show = QMessageBox.show

        def spy_show(self: QMessageBox) -> None:  # noqa: ANN001
            captured["box"] = self
            original_show(self)

        QMessageBox.show = spy_show  # type: ignore[method-assign]
        try:
            wizard.accept()
        finally:
            QMessageBox.show = original_show  # type: ignore[method-assign]

        self.assertIn("box", captured, "Expected a QMessageBox to be shown on data loss.")
        text = captured["box"].text()
        self.assertIn("lost", text.lower())
        # Verify we captured a reference on self so Qt couldn't GC it; must be checked
        # before dismissing the dialog because the ``finished`` handler nulls it.
        self.assertIsNotNone(wizard._msgbox)  # type: ignore[attr-defined]
        self.assertIs(wizard._msgbox, captured["box"])  # type: ignore[attr-defined]
        # Reject the dialog so the test leaves no leaks.
        captured["box"].reject()


@unittest.skipUnless(_PYSIDE6_AVAILABLE, "PySide6 required")
class WizardCustomFixtureTests(unittest.TestCase):
    """Verify custom-fixture additions flow through the wizard output."""

    def setUp(self) -> None:
        """Ensure a QApplication exists before each wizard test."""
        _ensure_qapp()

    def _make_board(self):
        board = MagicMock()
        board.fixtures = []
        board.stage_config = None
        return board

    def test_initial_customs_round_trip(self) -> None:
        """Verify a pre-existing checked custom survives an accept-unchanged cycle."""
        from model.virtual_filters.property_cues.model.fixture_selection import (
            CustomFixtureDef,
            EnabledCapability,
            FixtureSelection,
            FixtureSelectionEntry,
            SelectionEntryKind,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.wizard import (
            FixtureSelectionWizard,
        )

        board = self._make_board()
        initial = FixtureSelection(
            entries=[
                FixtureSelectionEntry(kind=SelectionEntryKind.CUSTOM, id="c-1"),
            ],
            enabled_capabilities={
                EnabledCapability.DIMMER, EnabledCapability.COLOR,
            },
            custom_fixtures=[CustomFixtureDef(id="c-1", name="Hero LED")],
        )
        wizard = FixtureSelectionWizard(board, initial=initial)
        wizard.restart()
        wizard.next()
        wizard.accept()

        result = wizard.result_selection()
        self.assertIsNotNone(result)
        self.assertEqual(result.custom_fixtures, initial.custom_fixtures)
        self.assertIn(
            FixtureSelectionEntry(kind=SelectionEntryKind.CUSTOM, id="c-1"),
            result.entries,
        )

    def test_rename_button_tracks_current_item(self) -> None:
        """Rename is disabled unless the currently-selected tree row is a custom."""
        from model.virtual_filters.property_cues.model.fixture_selection import (
            CustomFixtureDef,
            FixtureSelection,
            FixtureSelectionEntry,
            SelectionEntryKind,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.wizard import (
            FixtureSelectionWizard,
        )

        fixture_a = self._make_fixture_stub = MagicMock()  # noqa: SLF001
        board = MagicMock()
        board.fixtures = []
        board.stage_config = None
        initial = FixtureSelection(
            entries=[
                FixtureSelectionEntry(kind=SelectionEntryKind.CUSTOM, id="c-1"),
            ],
            custom_fixtures=[CustomFixtureDef(id="c-1", name="Hero LED")],
        )
        wizard = FixtureSelectionWizard(board, initial=initial)
        picker = wizard._picker_page  # type: ignore[attr-defined]
        self.assertFalse(picker._rename_custom_button.isEnabled())  # type: ignore[attr-defined]
        # Select the single custom row.
        custom_item = picker._custom_root.child(0)  # type: ignore[attr-defined]
        picker._tree.setCurrentItem(custom_item)  # type: ignore[attr-defined]
        self.assertTrue(picker._rename_custom_button.isEnabled())  # type: ignore[attr-defined]
        # Clearing selection disables again.
        picker._tree.setCurrentItem(None)  # type: ignore[attr-defined]
        self.assertFalse(picker._rename_custom_button.isEnabled())  # type: ignore[attr-defined]

    def test_checked_customs_returns_added_definitions(self) -> None:
        """Verify the picker page tracks newly-added customs for the accept path."""
        from model.virtual_filters.property_cues.model.fixture_selection import (
            FixtureSelection,
        )
        from view.show_mode.editor.node_editor_widgets.property_cue_editor.wizard import (
            FixtureSelectionWizard,
        )

        board = self._make_board()
        wizard = FixtureSelectionWizard(board, initial=FixtureSelection())
        picker = wizard._picker_page  # type: ignore[attr-defined]
        # Simulate the Add-custom-fixture handler without exercising the dialog
        # so the test stays headless.
        import uuid

        from PySide6.QtCore import Qt
        cid = uuid.uuid4().hex
        picker._customs[cid] = "Flame"  # type: ignore[attr-defined]
        item = picker._append_custom_item(cid, "Flame", checked=True)  # type: ignore[attr-defined]

        defs = picker.checked_customs()
        self.assertTrue(picker.any_custom_checked())
        self.assertEqual(len(defs), 1)
        self.assertEqual(defs[0].id, cid)
        self.assertEqual(defs[0].name, "Flame")

        # Unchecking the row should remove it from checked_customs().
        item.setCheckState(0, Qt.CheckState.Unchecked)
        self.assertFalse(picker.any_custom_checked())
        self.assertEqual(picker.checked_customs(), [])


if __name__ == "__main__":
    unittest.main()
