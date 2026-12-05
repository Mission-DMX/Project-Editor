"""QWizard for selecting fixtures/groups and the capabilities they contribute.

The wizard has two pages:
    1. ``_FixturePickerPage`` presents a check-tree of all fixtures and
       fixture groups available on the board/stage.
    2. ``_CapabilityPickerPage`` lists every ``EnabledCapability`` whose
       underlying ``CapabilityType`` is present in at least one selected
       fixture, each with a checkbox.

The result is retrievable via :meth:`FixtureSelectionWizard.result_selection`
and is ``None`` when the user cancels.
"""

from __future__ import annotations

import uuid
from logging import getLogger
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
    QWizard,
    QWizardPage,
)

from model.filters._channel_names import sanitize_channel_name
from model.ofl.capability_discovery import discover_capabilities
from model.virtual_filters.property_cues.model.fixture_selection import (
    CustomFixtureDef,
    EnabledCapability,
    FixtureSelection,
    FixtureSelectionEntry,
    SelectionEntryKind,
)
from view.show_mode.editor.node_editor_widgets.property_cue_editor._board_lookups import (
    iter_fixtures,
    iter_groups,
    resolve_fixtures_from_entries,
)

if TYPE_CHECKING:
    from model.board_configuration import BoardConfiguration
    from model.ofl.fixture import UsedFixture

logger = getLogger(__name__)

_ROLE_ENTRY = Qt.ItemDataRole.UserRole + 1
_ROLE_CAPABILITY = Qt.ItemDataRole.UserRole + 2
_ROLE_CUSTOM_ID = Qt.ItemDataRole.UserRole + 3


def _sanitize_prefix(name: str) -> str:
    """Return the sanitised channel-prefix form of ``name`` (empty for empties)."""
    return sanitize_channel_name(name).rstrip("_") if name else ""


def _fixture_label(fixture: UsedFixture) -> str:
    """Return a human-readable label for a fixture (uses stage name if set)."""
    name = (
        getattr(fixture, "name_on_stage", None)
        or getattr(fixture, "name", None)
        or getattr(fixture, "short_name", None)
        or "?"
    )
    universe = getattr(fixture, "universe_id", "?")
    start = getattr(fixture, "start_index", "?")
    return f"{name} (U{universe}/CH{start})"


def _fixture_id(fixture: UsedFixture) -> str:
    """Stable string id for a UsedFixture (its UUID)."""
    return str(getattr(fixture, "uuid", ""))


class _FixturePickerPage(QWizardPage):
    """Page 1: pick fixtures, fixture groups, or custom fake fixtures via a check-tree."""

    def __init__(self, board: BoardConfiguration, initial: FixtureSelection | None) -> None:
        super().__init__()
        self.setTitle("Select Fixtures")
        self.setSubTitle(
            "Choose the fixtures, fixture groups and custom fake fixtures that "
            "should contribute properties to this cue filter."
        )
        self._board = board
        self._rename_msgbox: QMessageBox | None = None

        layout = QVBoxLayout(self)
        self._tree = QTreeWidget(self)
        self._tree.setColumnCount(1)
        self._tree.setHeaderLabels(["Fixtures, Groups and Custom Fixtures"])
        self._tree.itemDoubleClicked.connect(self._on_item_double_clicked)
        self._tree.currentItemChanged.connect(self._on_current_item_changed)
        layout.addWidget(self._tree)

        button_row = QHBoxLayout()
        self._add_custom_button = QPushButton("Add custom fixture…", self)
        self._add_custom_button.clicked.connect(self._on_add_custom_clicked)
        self._rename_custom_button = QPushButton("Rename custom fixture…", self)
        self._rename_custom_button.clicked.connect(self._on_rename_custom_clicked)
        # Rename is only meaningful for a selected custom row -- enabled below
        # by _on_current_item_changed whenever the current item is a custom.
        self._rename_custom_button.setEnabled(False)
        button_row.addWidget(self._add_custom_button)
        button_row.addWidget(self._rename_custom_button)
        button_row.addStretch(1)
        layout.addLayout(button_row)

        initial_ids = (
            {entry.id for entry in initial.entries} if initial is not None else set()
        )
        initial_customs = (
            list(initial.custom_fixtures) if initial is not None else []
        )

        self._fixture_root = QTreeWidgetItem(self._tree, ["Fixtures"])
        self._fixture_root.setFlags(self._fixture_root.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self._fixture_root.setExpanded(True)
        for fixture in iter_fixtures(board):
            fid = _fixture_id(fixture)
            item = QTreeWidgetItem(self._fixture_root, [_fixture_label(fixture)])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                0,
                Qt.CheckState.Checked if fid in initial_ids else Qt.CheckState.Unchecked,
            )
            item.setData(
                0,
                _ROLE_ENTRY,
                FixtureSelectionEntry(kind=SelectionEntryKind.FIXTURE, id=fid),
            )

        self._group_root = QTreeWidgetItem(self._tree, ["Groups"])
        self._group_root.setFlags(self._group_root.flags() & ~Qt.ItemFlag.ItemIsSelectable)
        self._group_root.setExpanded(True)
        for group in iter_groups(board):
            gid = getattr(group, "id", None)
            if gid is None:
                continue
            label = getattr(group, "name", "") or gid
            item = QTreeWidgetItem(self._group_root, [label])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                0,
                Qt.CheckState.Checked if gid in initial_ids else Qt.CheckState.Unchecked,
            )
            item.setData(
                0,
                _ROLE_ENTRY,
                FixtureSelectionEntry(kind=SelectionEntryKind.GROUP, id=gid),
            )

        # Custom fake fixtures: user-authored, dimmer+color only. Unchecking
        # is treated as deletion (handled in the wizard's accept diff), so
        # pre-existing customs are shown checked by default.
        self._custom_root = QTreeWidgetItem(
            self._tree, ["Custom Fixtures (dimmer + color)"],
        )
        self._custom_root.setFlags(
            self._custom_root.flags() & ~Qt.ItemFlag.ItemIsSelectable,
        )
        self._custom_root.setExpanded(True)
        # id → current authored name; the tree item carries the id via _ROLE_CUSTOM_ID.
        self._customs: dict[str, str] = {c.id: c.name for c in initial_customs}
        for custom in initial_customs:
            self._append_custom_item(
                custom.id, custom.name, checked=custom.id in initial_ids,
            )

    # ------------------------------------------------------------------
    # Custom-fixture mutation handlers
    # ------------------------------------------------------------------

    def _append_custom_item(self, cid: str, name: str, *, checked: bool) -> QTreeWidgetItem:
        item = QTreeWidgetItem(self._custom_root, [name or cid])
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        item.setData(
            0,
            _ROLE_ENTRY,
            FixtureSelectionEntry(kind=SelectionEntryKind.CUSTOM, id=cid),
        )
        item.setData(0, _ROLE_CUSTOM_ID, cid)
        return item

    def _on_add_custom_clicked(self) -> None:
        name, ok = QInputDialog.getText(
            self, "Add custom fixture", "Name:",
        )
        if not ok:
            return
        name = name.strip()
        if not name:
            return
        cid = uuid.uuid4().hex
        self._customs[cid] = name
        item = self._append_custom_item(cid, name, checked=True)
        self._tree.setCurrentItem(item)

    def _find_custom_item(self, cid: str) -> QTreeWidgetItem | None:
        for i in range(self._custom_root.childCount()):
            child = self._custom_root.child(i)
            if child.data(0, _ROLE_CUSTOM_ID) == cid:
                return child
        return None

    def _on_rename_custom_clicked(self) -> None:
        item = self._tree.currentItem()
        if item is None or item.parent() is not self._custom_root:
            return
        self._prompt_rename(item)

    def _on_item_double_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        if item.parent() is self._custom_root:
            self._prompt_rename(item)

    def _on_current_item_changed(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        self._rename_custom_button.setEnabled(
            current is not None and current.parent() is self._custom_root,
        )

    def _prompt_rename(self, item: QTreeWidgetItem) -> None:
        cid = item.data(0, _ROLE_CUSTOM_ID)
        if not isinstance(cid, str):
            return
        current = self._customs.get(cid, "")
        new_name, ok = QInputDialog.getText(
            self, "Rename custom fixture", "Name:", text=current,
        )
        if not ok:
            return
        new_name = new_name.strip()
        if not new_name or new_name == current:
            return
        old_prefix = _sanitize_prefix(current)
        new_prefix = _sanitize_prefix(new_name)
        if old_prefix and new_prefix != old_prefix:
            # Warn about dangling downstream wires. Non-blocking QMessageBox
            # per the project's documented pattern — keep a reference so the
            # dialog isn't GC'd before the user responds.
            msg = QMessageBox(self)
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setWindowTitle("Confirm rename")
            msg.setText(
                f'Renaming "{current}" to "{new_name}" will change its output '
                f'port name from "{old_prefix}" to "{new_prefix}".\n\n'
                "Any downstream filter wires bound to the old name will have to "
                "be reconnected.\n\n"
                "Do you want to continue?"
            )
            msg.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            )
            msg.setDefaultButton(QMessageBox.StandardButton.Cancel)
            self._rename_msgbox = msg

            def _on_finished(_code: int) -> None:
                clicked = msg.standardButton(msg.clickedButton())
                self._rename_msgbox = None
                if clicked == QMessageBox.StandardButton.Yes:
                    self._apply_rename(cid, item, new_name)

            msg.finished.connect(_on_finished)
            msg.show()
            return
        self._apply_rename(cid, item, new_name)

    def _apply_rename(self, cid: str, item: QTreeWidgetItem, new_name: str) -> None:
        self._customs[cid] = new_name
        item.setText(0, new_name)

    # ------------------------------------------------------------------
    # Selection accessors
    # ------------------------------------------------------------------

    def selected_entries(self) -> list[FixtureSelectionEntry]:
        """Return the currently-checked fixture/group/custom entries, in display order."""
        entries: list[FixtureSelectionEntry] = []
        for root in (self._fixture_root, self._group_root, self._custom_root):
            for i in range(root.childCount()):
                child = root.child(i)
                if child.checkState(0) != Qt.CheckState.Checked:
                    continue
                entry = child.data(0, _ROLE_ENTRY)
                if isinstance(entry, FixtureSelectionEntry):
                    entries.append(entry)
        return entries

    def selected_fixtures(self) -> list[UsedFixture]:
        """Return the UsedFixture objects for the current fixture selection.

        Includes fixtures reached transitively through selected groups.
        Custom fake fixtures are excluded -- they are not real UsedFixture
        objects and their capabilities are injected separately on page 2.
        """
        entries = [
            e for e in self.selected_entries()
            if e.kind is not SelectionEntryKind.CUSTOM
        ]
        return resolve_fixtures_from_entries(self._board, entries)

    def any_custom_checked(self) -> bool:
        """Return True if at least one custom fake fixture is currently checked."""
        for i in range(self._custom_root.childCount()):
            if self._custom_root.child(i).checkState(0) == Qt.CheckState.Checked:
                return True
        return False

    def checked_customs(self) -> list[CustomFixtureDef]:
        """Return CustomFixtureDef entries for every currently-checked custom row.

        Unchecked rows are treated as deletions (see wizard ``accept`` diff
        path) so the registry committed back to the model is exactly the
        checked set.
        """
        out: list[CustomFixtureDef] = []
        for i in range(self._custom_root.childCount()):
            child = self._custom_root.child(i)
            if child.checkState(0) != Qt.CheckState.Checked:
                continue
            cid = child.data(0, _ROLE_CUSTOM_ID)
            if isinstance(cid, str):
                out.append(CustomFixtureDef(id=cid, name=self._customs.get(cid, cid)))
        return out


class _CapabilityPickerPage(QWizardPage):
    """Page 2: tick which EnabledCapabilities contribute to this cue filter."""

    def __init__(self, picker_page: _FixturePickerPage, initial: FixtureSelection | None) -> None:
        super().__init__()
        self.setTitle("Enable Capabilities")
        self.setSubTitle(
            "Pick the properties you want to control. Only capabilities present "
            "in at least one selected fixture are shown."
        )
        self._picker_page = picker_page
        self._initial = initial.enabled_capabilities if initial is not None else set()

        layout = QVBoxLayout(self)
        self._hint = QLabel("Select at least one capability.")
        self._hint.setWordWrap(True)
        layout.addWidget(self._hint)
        self._list = QListWidget(self)
        layout.addWidget(self._list)

    def initializePage(self) -> None:  # noqa: N802 — Qt override
        """Rebuild the capability list from the fixture selection on first show."""
        self._list.clear()
        fixtures = self._picker_page.selected_fixtures()
        available = discover_capabilities(fixtures)
        # Custom fake fixtures have no OFL definition so they aren't visible
        # to ``discover_capabilities``. Inject dimmer+color when any custom
        # is checked so the author can enable those on page 2.
        if self._picker_page.any_custom_checked():
            available = set(available) | {"dimmer", "color"}
        if not available:
            self._hint.setText(
                "No capabilities could be derived from the selected fixtures. "
                "Pick a different set of fixtures or add capabilities manually later."
            )
            return
        self._hint.setText("Tick the capabilities you want to control.")
        # Preserve EnabledCapability declaration order for stable UI.
        # ``discover_capabilities`` returns capability tags (strings); match by value.
        for cap in EnabledCapability:
            if cap.value not in available:
                continue
            item = QListWidgetItem(cap.value.capitalize(), self._list)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if cap in self._initial else Qt.CheckState.Unchecked,
            )
            item.setData(_ROLE_CAPABILITY, cap)

    def enabled_capabilities(self) -> set[EnabledCapability]:
        """Return the currently-checked capabilities."""
        result: set[EnabledCapability] = set()
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item.checkState() != Qt.CheckState.Checked:
                continue
            cap = item.data(_ROLE_CAPABILITY)
            if isinstance(cap, EnabledCapability):
                result.add(cap)
        return result


class FixtureSelectionWizard(QWizard):
    """Two-page wizard to compose a :class:`FixtureSelection`."""

    def __init__(
        self,
        board: BoardConfiguration,
        initial: FixtureSelection | None = None,
        parent: QWidget | None = None,
    ) -> None:
        """Initialize the wizard against the given board and optional initial selection."""
        super().__init__(parent)
        self.setWindowTitle("Configure Fixtures")
        self.setMinimumSize(520, 420)
        self._initial = initial
        self._result: FixtureSelection | None = None
        self._msgbox: QMessageBox | None = None

        self._picker_page = _FixturePickerPage(board, initial)
        self._capability_page = _CapabilityPickerPage(self._picker_page, initial)
        self.addPage(self._picker_page)
        self.addPage(self._capability_page)

    def result_selection(self) -> FixtureSelection | None:
        """Return the chosen selection, or ``None`` if the user cancelled."""
        return self._result

    def _compose_selection(self) -> FixtureSelection:
        return FixtureSelection(
            entries=self._picker_page.selected_entries(),
            enabled_capabilities=self._capability_page.enabled_capabilities(),
            custom_fixtures=self._picker_page.checked_customs(),
        )

    def _removed_entries(self, candidate: FixtureSelection) -> list[FixtureSelectionEntry]:
        """Return the entries present in ``initial`` but missing from ``candidate``."""
        if self._initial is None:
            return []
        _, removed = self._initial.diff(candidate)
        return removed

    def accept(self) -> None:
        """Confirm the wizard, warning the user if the change loses prior data."""
        candidate = self._compose_selection()
        removed = self._removed_entries(candidate)
        if removed:
            msg = QMessageBox(self)
            msg.setIcon(QMessageBox.Icon.Warning)
            msg.setWindowTitle("Confirm fixture removal")
            removed_desc = ", ".join(f"{e.kind.value}:{e.id}" for e in removed)
            msg.setText(
                "The following previously-selected entries will be removed: "
                f"{removed_desc}.\n\n"
                "Per-fixture settings (preset bindings, offsets and other data) "
                "for the removed items will be lost.\n\n"
                "Do you want to continue?"
            )
            msg.setStandardButtons(
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel
            )
            msg.setDefaultButton(QMessageBox.StandardButton.Cancel)
            # Store on self so the non-blocking dialog isn't GC'd before the user responds.
            self._msgbox = msg
            msg.show()

            def _on_finished(_code: int) -> None:
                clicked = msg.standardButton(msg.clickedButton())
                self._msgbox = None
                if clicked == QMessageBox.StandardButton.Yes:
                    self._result = candidate
                    super(FixtureSelectionWizard, self).accept()

            msg.finished.connect(_on_finished)
            return

        self._result = candidate
        super().accept()
