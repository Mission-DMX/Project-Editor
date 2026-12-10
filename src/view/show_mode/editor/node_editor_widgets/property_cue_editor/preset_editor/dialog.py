"""QDialog for creating/editing effect presets.

The keyframe editor is implemented as a plain ``QTableWidget`` rather than
reusing ``TimelineContainer``. The timeline container is tightly coupled to
the ``Cue``/``BankSet`` runtime (desk columns, live preview, etc.) and surfacing
a stand-alone keyframe-expression authoring experience through it would require
a substantial stubbing effort. Per-channel expression strings are authored
directly in a simple table that matches the preset JSON structure
one-for-one; dialed-in literal numbers get written as literal expression
strings on save.
"""

from __future__ import annotations

import json
import re
from logging import getLogger
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from model.filters._channel_names import sanitize_channel_name
from model.virtual_filters.property_cues._property_registry import (
    preset_channels_for,
    properties_in_order,
)
from model.virtual_filters.property_cues.presets import (
    EffectPreset,
    PresetHintSpec,
    PresetHintType,
    PresetKeyFrameEntry,
    builtin_preset_names,
    load_preset_library,
    reload_preset_library,
)
from model.virtual_filters.property_cues.presets.schema import validate
from view.show_mode.editor.node_editor_widgets.cue_editor.yes_no_dialog import YesNoDialog
from view.show_mode.editor.node_editor_widgets.property_cue_editor.editors._property_editor_base import (
    TRANSITION_LABELS,
)
from view.utility_widgets.jogwheel_spinbox import JogwheelDoubleSpinBox, JogwheelSpinBox
from view.utility_widgets.time_input_widget import TimeInputWidget

logger = getLogger(__name__)

# the "Applies for" choices and the per-property preset channel columns
# derive from :data:`_property_registry.REGISTRY` so there is no second table
# to keep in sync with the compiler.
_APPLIES_FOR_CHOICES = tuple(e.id for e in properties_in_order())
_HINT_TYPE_CHOICES = ("float", "int", "color", "time")

# Populated from the registry at import time; kept as a dict for subscript-style
# access by existing readers (tests, debugger utilities).
_PROPERTY_CHANNELS: dict[str, tuple[str, ...]] = {
    e.id: preset_channels_for(e.id) for e in properties_in_order()
}

_DEFAULT_USER_SUBDIR = "cuepresets"
_USER_STORAGE_DIRECTORY_MODE = 0o770

# Transition cells are rendered as sibling columns next to their channel
# column; the suffix is appended to the channel header so snapshot / collect
# can tell the two column kinds apart by header alone.
_TRANSITION_HEADER_SUFFIX = " transition"
_TRANSITION_INHERIT_LABEL = "(inherit)"


def _build_transition_combo(current_code: str) -> QComboBox:
    """Build the per-cell transition selector with "(inherit)" + 5 options.

    "(inherit)" (userData ``""``) is the default: it writes no override to
    the preset JSON so the compile-time ``default_transition`` (the step-
    level Transition combo in the property editor) is used.
    """
    combo = QComboBox()
    combo.addItem(_TRANSITION_INHERIT_LABEL, "")
    for tf, label in TRANSITION_LABELS:
        combo.addItem(label, tf.value)
    if current_code:
        idx = combo.findData(current_code)
        if idx >= 0:
            combo.setCurrentIndex(idx)
    return combo

# Allow only characters safe on all common filesystems for preset filenames.
# Anything outside the allow-list is dropped during sanitisation.
_FILENAME_SAFE = re.compile(r"[^A-Za-z0-9._-]+")


def _sanitize_filename(name: str) -> str:
    """Return a filename-safe form of ``name``.

    Uses the shared channel-name sanitiser to normalise visible whitespace
    and separator characters, then strips any remaining characters that are
    unsafe on common filesystems. The returned string is never empty.
    """
    base = _FILENAME_SAFE.sub("_", sanitize_channel_name(name)).strip("._-")
    return base or "preset"


def _build_hint_default_widget(hint_type: str, default: str) -> QWidget:
    """Return the editor widget appropriate for a hint's default value.

    colour hints get a plain :class:`QLineEdit` so ``"0,0,0"`` round-trips
    unchanged; int hints get :class:`JogwheelSpinBox`; time hints get a
    :class:`TimeInputWidget` showing ``HH:MM:SS.mmm``; float hints get the
    original :class:`JogwheelDoubleSpinBox`.
    """
    if hint_type == "color":
        line = QLineEdit(default)
        line.setPlaceholderText("H,S,I")
        return line
    if hint_type == "int":
        spin_i = JogwheelSpinBox()
        spin_i.setRange(-1_000_000, 1_000_000)
        try:
            spin_i.setValue(int(float(default)) if default else 0)
        except (TypeError, ValueError):
            spin_i.setValue(0)
        return spin_i
    if hint_type == "time":
        time_widget = TimeInputWidget()
        time_widget.setRange(0.0, 100000.0)
        try:
            time_widget.setValue(float(default) if default else 0.0)
        except (TypeError, ValueError):
            time_widget.setValue(0.0)
        return time_widget
    spin_f = JogwheelDoubleSpinBox()
    spin_f.setRange(-1_000_000.0, 1_000_000.0)
    spin_f.setDecimals(3)
    try:
        spin_f.setValue(float(default) if default else 0.0)
    except (TypeError, ValueError):
        spin_f.setValue(0.0)
    return spin_f


class PresetEditorDialog(QDialog):
    """Dialog for authoring :class:`EffectPreset` instances."""

    def __init__(self, existing: EffectPreset | None = None,
                 user_dir: Path | None = None, parent: QWidget | None = None) -> None:
        """Open the dialog, optionally pre-populated with ``existing``.

        Modifications are always written below ``user_dir`` (defaulting to the
        standard missionDMX user storage sub-directory) so built-in presets are
        never overwritten.
        """
        super().__init__(parent)
        self.setWindowTitle("Edit effect preset")
        self._user_dir = Path(user_dir) if user_dir is not None else self._default_user_dir()
        self._result_preset: EffectPreset | None = None
        self._msgbox: QMessageBox | None = None
        # track the original filename when editing so a rename can
        # delete the stale file instead of orphaning it alongside the new one.
        self._original_source_path: Path | None = None
        # ``_rebuild_kf_columns`` is wired to the "Applies for" combo's
        # change signal and also runs after :meth:`_populate_from` inserts
        # preset-specific rows. Suppress the rebuild while populating so
        # colour defaults don't get coerced through the float spin box.
        self._populating = False

        self._load_button = QPushButton("Load preset...")
        self._load_button.clicked.connect(self._on_load_clicked)
        self._open_folder_button = QPushButton("Open preset folder")
        self._open_folder_button.clicked.connect(self._on_open_folder_clicked)
        self._picker_dialog: _PresetPickerDialog | None = None
        self._shadow_dialog: YesNoDialog | None = None

        # Multi-check applies-for: presets like Pan Sweep need to drive channels
        # from several properties (position + dimmer) in one kf_requests entry.
        # Checking multiple items adds every property's channels to the
        # keyframe table; ``applies_for`` on disk stores the id the user
        # checked *first* (tracked in ``_check_order``) so the preset panel
        # still filters cleanly on it and the user stays in control of which
        # property is the "primary" target.
        self._check_order: list[str] = []
        self._applies_list = QListWidget()
        self._applies_list.setSelectionMode(QListWidget.SelectionMode.NoSelection)
        for prop in properties_in_order():
            item = QListWidgetItem(prop.label)
            item.setData(Qt.ItemDataRole.UserRole, prop.id)
            item.setFlags(
                (item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                & ~Qt.ItemFlag.ItemIsSelectable,
            )
            item.setCheckState(Qt.CheckState.Unchecked)
            self._applies_list.addItem(item)
        if self._applies_list.count() > 0:
            first = self._applies_list.item(0)
            first.setCheckState(Qt.CheckState.Checked)
            self._check_order.append(first.data(Qt.ItemDataRole.UserRole))
        self._applies_list.setMaximumHeight(140)
        self._applies_list.itemChanged.connect(self._on_applies_item_changed)

        self._name_edit = QLineEdit()
        self._description_edit = QTextEdit()
        self._description_edit.setFixedHeight(60)

        self._hints_table = QTableWidget(0, 6)
        self._hints_table.setHorizontalHeaderLabels(["id", "type", "default", "min", "max", ""])
        self._hints_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._add_hint_button = QPushButton("+ Add hint")
        self._add_hint_button.clicked.connect(lambda: self._add_hint_row())  # noqa: PLW0108 - prevents Qt passing checked bool as hint_id positional

        self._kf_table = QTableWidget(0, 1)
        # Interactive resize + default column size so that selecting many
        # properties (and thus many channel columns) produces a horizontal
        # scrollbar rather than squashing cells until expressions are
        # unreadable.
        kf_header = self._kf_table.horizontalHeader()
        kf_header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        kf_header.setDefaultSectionSize(120)
        kf_header.setStretchLastSection(False)
        self._kf_table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        self._add_kf_button = QPushButton("+ Add keyframe")
        self._add_kf_button.clicked.connect(lambda: self._add_kf_row())  # noqa: PLW0108 - prevents Qt passing checked bool as duration_expr positional

        self._buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self._buttons.accepted.connect(self._save)
        self._buttons.rejected.connect(self.reject)

        self._build_layout()
        self._rebuild_kf_columns()

        if existing is not None:
            self._populate_from(existing)
        self.setMinimumWidth(max(self.minimumSizeHint().width(), 1) * 2)

    @staticmethod
    def _default_user_dir() -> Path:
        from controller.file.user_data_storage import _USER_STORAGE_PATH
        return _USER_STORAGE_PATH / _DEFAULT_USER_SUBDIR

    def _build_layout(self) -> None:
        root = QVBoxLayout()
        load_bar = QHBoxLayout()
        load_bar.addWidget(self._load_button)
        load_bar.addWidget(self._open_folder_button)
        load_bar.addStretch(1)
        root.addLayout(load_bar)
        form = QFormLayout()
        form.addRow("Applies for", self._applies_list)
        form.addRow("Name", self._name_edit)
        form.addRow("Description", self._description_edit)
        root.addLayout(form)

        hints_box = QGroupBox("Hints")
        hints_layout = QVBoxLayout()
        hints_layout.addWidget(self._hints_table)
        hints_layout.addWidget(self._add_hint_button)
        hints_box.setLayout(hints_layout)
        root.addWidget(hints_box)

        kf_box = QGroupBox("Keyframes")
        kf_layout = QVBoxLayout()
        kf_layout.addWidget(QLabel("Enter expression strings (jinja); literals accepted."))
        kf_layout.addWidget(self._kf_table)
        kf_layout.addWidget(self._add_kf_button)
        kf_box.setLayout(kf_layout)
        root.addWidget(kf_box)

        root.addWidget(self._buttons)
        self.setLayout(root)

    def _checked_property_ids(self) -> list[str]:
        """Return the ids of every checked property, in the order the user checked them.

        Order matters: the first-checked id becomes ``applies_for`` on save
        so the user picks the "primary" property simply by checking it first.
        The list also drives keyframe table column order so the primary
        property's channels sit on the left where the user expects them.
        """
        return list(self._check_order)

    def _primary_property_id(self) -> str:
        """First checked property id -- serialised as the preset's ``applies_for``."""
        return self._check_order[0] if self._check_order else ""

    def _channels_for_selected_properties(self) -> tuple[str, ...]:
        """Aggregate preset-editor channels across every checked property.

        Follows the user's check order (primary first) and each property's
        registered channel order. Duplicate names (unlikely but possible if
        two properties share a channel label) are de-duplicated on first sight.
        """
        seen: set[str] = set()
        ordered: list[str] = []
        for prop_id in self._check_order:
            for channel in _PROPERTY_CHANNELS.get(prop_id, ()):
                if channel in seen:
                    continue
                seen.add(channel)
                ordered.append(channel)
        return tuple(ordered)

    def _set_only_applies_for(self, property_id: str) -> None:
        """Replace the current check set with a single property.

        Used by :meth:`_populate_from` and the test suite to collapse the
        multi-check back to the "edit one property" default so existing
        callers don't need to know about the new multi-select model. Issues
        a single rebuild afterwards when called from outside a populate
        sequence (``_populate_from`` triggers its own rebuild).
        """
        prior = self._populating
        self._populating = True
        try:
            for row in range(self._applies_list.count()):
                item = self._applies_list.item(row)
                desired = (
                    Qt.CheckState.Checked
                    if item.data(Qt.ItemDataRole.UserRole) == property_id
                    else Qt.CheckState.Unchecked
                )
                if item.checkState() != desired:
                    item.setCheckState(desired)
            # Programmatic toggles are suppressed by _populating so the
            # ``_check_order`` bookkeeping stays our responsibility here.
            self._check_order = [property_id]
        finally:
            self._populating = prior
        if not prior:
            self._rebuild_kf_columns()

    def _on_applies_item_changed(self, item: QListWidgetItem) -> None:
        """Keep ``_check_order`` in sync and refresh the keyframe columns.

        Enforces the "at least one property must stay checked" invariant by
        reverting the last uncheck. No-op while :meth:`_populate_from` or
        :meth:`_set_only_applies_for` drive the check states programmatically;
        those flows maintain ``_check_order`` and run a single rebuild at
        their tail.
        """
        if self._populating:
            return
        property_id = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            if property_id not in self._check_order:
                self._check_order.append(property_id)
        else:
            if property_id in self._check_order:
                self._check_order.remove(property_id)
            if not self._check_order:
                # Snap the last uncheck back -- a preset must target >=1 property.
                self._populating = True
                try:
                    item.setCheckState(Qt.CheckState.Checked)
                finally:
                    self._populating = False
                self._check_order.append(property_id)
                return
        self._rebuild_kf_columns()

    def _snapshot_kf_rows(self) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
        """Capture expressions and transitions per row in the keyframe table.

        Returns ``(exprs_per_row, transitions_per_row)`` where each list has
        one entry per visible row. Expression cells are plain
        :class:`QTableWidgetItem` text; transition cells are :class:`QComboBox`
        widgets whose ``currentData()`` is the TransferFunction string code
        (or ``""`` for the "(inherit)" sentinel, which we drop from the snapshot).
        """
        headers = [
            self._kf_table.horizontalHeaderItem(c).text() if self._kf_table.horizontalHeaderItem(c) else ""
            for c in range(self._kf_table.columnCount())
        ]
        exprs_per_row: list[dict[str, str]] = []
        transitions_per_row: list[dict[str, str]] = []
        for r in range(self._kf_table.rowCount()):
            row_exprs: dict[str, str] = {}
            row_transitions: dict[str, str] = {}
            for c, header in enumerate(headers):
                if not header or header == "duration":
                    continue
                if header.endswith(_TRANSITION_HEADER_SUFFIX):
                    channel = header[: -len(_TRANSITION_HEADER_SUFFIX)]
                    combo = self._kf_table.cellWidget(r, c)
                    if isinstance(combo, QComboBox):
                        code = combo.currentData()
                        if isinstance(code, str) and code:
                            row_transitions[channel] = code
                else:
                    cell = self._kf_table.item(r, c)
                    if cell is not None:
                        row_exprs[header] = cell.text()
            exprs_per_row.append(row_exprs)
            transitions_per_row.append(row_transitions)
        return exprs_per_row, transitions_per_row

    def _rebuild_kf_columns(self) -> None:
        """Rebuild the keyframe table columns for every checked property.

        a prior snapshot of per-channel expressions and transitions is
        carried across the rebuild so toggling which properties are
        checked does not drop the user's authored data. Unknown channels
        (ones no currently-checked property exposes) are preserved in
        ``self._passthrough_rows`` (expressions) and
        ``self._passthrough_transitions`` (transition codes) and written
        back on save so round-tripping an existing preset doesn't lose
        any data.
        """
        channels = self._channels_for_selected_properties()
        headers: list[str] = ["duration"]
        for ch in channels:
            headers.append(ch)
            headers.append(f"{ch}{_TRANSITION_HEADER_SUFFIX}")
        headers.append("")
        prior_exprs, prior_transitions = self._snapshot_kf_rows()
        prior_passthrough_exprs = list(getattr(self, "_passthrough_rows", []))
        prior_passthrough_transitions = list(getattr(self, "_passthrough_transitions", []))
        prior_durations = [
            self._kf_table.item(r, 0).text() if self._kf_table.item(r, 0) else ""
            for r in range(self._kf_table.rowCount())
        ]
        self._kf_table.clear()
        self._kf_table.setColumnCount(len(headers))
        self._kf_table.setHorizontalHeaderLabels(headers)
        self._kf_table.setRowCount(0)
        # Carry the unknown-channel data forward so it's written back on
        # save; both lists are keyed by row index.
        self._passthrough_rows: list[dict[str, str]] = []
        self._passthrough_transitions: list[dict[str, str]] = []
        for i, duration in enumerate(prior_durations):
            # Combine the currently-displayed row with the previous
            # passthrough map so expressions and transitions we already
            # couldn't show get considered again under the new applies_for.
            combined_exprs: dict[str, str] = {}
            combined_exprs.update(prior_exprs[i] if i < len(prior_exprs) else {})
            if i < len(prior_passthrough_exprs):
                combined_exprs.update(prior_passthrough_exprs[i])
            combined_transitions: dict[str, str] = {}
            combined_transitions.update(
                prior_transitions[i] if i < len(prior_transitions) else {},
            )
            if i < len(prior_passthrough_transitions):
                combined_transitions.update(prior_passthrough_transitions[i])
            known_exprs = {k: v for k, v in combined_exprs.items() if k in channels}
            passthrough_exprs = {k: v for k, v in combined_exprs.items() if k not in channels}
            known_transitions = {k: v for k, v in combined_transitions.items() if k in channels}
            passthrough_transitions = {
                k: v for k, v in combined_transitions.items() if k not in channels
            }
            self._add_kf_row(
                duration_expr=duration,
                channel_exprs=known_exprs,
                channel_transitions=known_transitions,
                passthrough=passthrough_exprs,
                passthrough_transitions=passthrough_transitions,
            )

    def _add_hint_row(self, hint_id: str = "", hint_type: str = "float",
                      default: str = "0", minimum: str = "", maximum: str = "") -> None:
        row = self._hints_table.rowCount()
        self._hints_table.insertRow(row)
        self._hints_table.setItem(row, 0, QTableWidgetItem(hint_id))
        type_combo = QComboBox()
        type_combo.addItems(_HINT_TYPE_CHOICES)
        if hint_type in _HINT_TYPE_CHOICES:
            type_combo.setCurrentText(hint_type)
        else:
            hint_type = "float"
        self._hints_table.setCellWidget(row, 1, type_combo)
        # honour the hint's declared type when choosing the default
        # widget. The old code always used a float spin box, so a colour
        # hint's ``"0,0,0"`` default was coerced to ``0.0`` on load and the
        # preset silently lost its colour information.
        self._hints_table.setCellWidget(
            row, 2, _build_hint_default_widget(hint_type, default),
        )
        type_combo.currentTextChanged.connect(
            lambda new_type, r=row: self._on_hint_type_changed(r, new_type),
        )
        self._hints_table.setCellWidget(row, 3, self._make_optional_edit(minimum))
        self._hints_table.setCellWidget(row, 4, self._make_optional_edit(maximum))
        remove_btn = QPushButton("x")
        remove_btn.clicked.connect(lambda _checked=False, b=remove_btn: self._remove_hint_row(self._hints_table, b))
        self._hints_table.setCellWidget(row, 5, remove_btn)

    def _on_hint_type_changed(self, row: int, new_type: str) -> None:
        """Swap the default widget when the user changes a hint's type.

        Preserves whatever representation the previous widget had (best
        effort: colour string stays colour-ish, numeric stays numeric).
        """
        if row >= self._hints_table.rowCount():
            return
        current = self._hints_table.cellWidget(row, 2)
        prior_value = ""
        if isinstance(current, (JogwheelDoubleSpinBox, JogwheelSpinBox, TimeInputWidget)):
            prior_value = str(current.value())
        elif isinstance(current, QLineEdit):
            prior_value = current.text()
        self._hints_table.setCellWidget(
            row, 2, _build_hint_default_widget(new_type, prior_value),
        )

    @staticmethod
    def _make_optional_edit(value: str) -> QLineEdit:
        edit = QLineEdit(value)
        edit.setPlaceholderText("blank = none")
        return edit

    def _add_kf_row(
        self, duration_expr: str = "1.0",
        channel_exprs: dict[str, str] | None = None,
        channel_transitions: dict[str, str] | None = None,
        passthrough: dict[str, str] | None = None,
        passthrough_transitions: dict[str, str] | None = None,
    ) -> None:
        row = self._kf_table.rowCount()
        self._kf_table.insertRow(row)
        self._kf_table.setItem(row, 0, QTableWidgetItem(duration_expr))
        channels = self._channels_for_selected_properties()
        # columns layout per row: duration, (ch_expr, ch_transition)*, remove
        for idx, channel in enumerate(channels):
            expr_col = 2 * idx + 1
            trans_col = 2 * idx + 2
            value = (channel_exprs or {}).get(channel, "0")
            self._kf_table.setItem(row, expr_col, QTableWidgetItem(value))
            combo = _build_transition_combo((channel_transitions or {}).get(channel, ""))
            self._kf_table.setCellWidget(row, trans_col, combo)
        remove_btn = QPushButton("x")
        remove_btn.clicked.connect(lambda _checked=False, b=remove_btn: self._remove_row(b))
        self._kf_table.setCellWidget(row, len(channels) * 2 + 1, remove_btn)
        # keep both passthrough lists in step with the kf_table so unknown
        # expressions AND unknown transition overrides (ones the dialog's
        # columns don't show but the loaded preset carried) round-trip
        # through save.
        if not hasattr(self, "_passthrough_rows"):
            self._passthrough_rows = []
        if not hasattr(self, "_passthrough_transitions"):
            self._passthrough_transitions = []
        while len(self._passthrough_rows) < row:
            self._passthrough_rows.append({})
        while len(self._passthrough_transitions) < row:
            self._passthrough_transitions.append({})
        if len(self._passthrough_rows) == row:
            self._passthrough_rows.append(dict(passthrough or {}))
        else:
            self._passthrough_rows[row] = dict(passthrough or {})
        if len(self._passthrough_transitions) == row:
            self._passthrough_transitions.append(dict(passthrough_transitions or {}))
        else:
            self._passthrough_transitions[row] = dict(passthrough_transitions or {})

    def _remove_row(self, button: QPushButton) -> None:
        table = self._kf_table
        for row in range(table.rowCount()):
            if table.cellWidget(row, table.columnCount() - 1) is button:
                table.removeRow(row)
                if hasattr(self, "_passthrough_rows") and row < len(self._passthrough_rows):
                    del self._passthrough_rows[row]
                if (
                    hasattr(self, "_passthrough_transitions")
                    and row < len(self._passthrough_transitions)
                ):
                    del self._passthrough_transitions[row]
                return

    @staticmethod
    def _remove_hint_row(table: QTableWidget, button: QPushButton) -> None:
        for row in range(table.rowCount()):
            if table.cellWidget(row, table.columnCount() - 1) is button:
                table.removeRow(row)
                return

    def _populate_from(self, preset: EffectPreset) -> None:
        # suppress rebuild side effects while filling the dialog --
        # the check-state toggles below would otherwise trigger
        # ``_on_applies_item_changed`` -> ``_rebuild_kf_columns`` and clobber
        # the just-cleared ``_passthrough_rows``.
        self._populating = True
        try:
            if preset.applies_for in _APPLIES_FOR_CHOICES:
                self._set_only_applies_for(preset.applies_for)
                # Auto-check any additional properties whose channels are
                # authored inside the preset (e.g. pan_sweep's brightness_raw)
                # so those columns appear directly in the keyframe table
                # instead of silently living in the passthrough map.
                authored = {
                    ch for entry in preset.kf_requests for ch in entry.channel_exprs
                }
                for row in range(self._applies_list.count()):
                    item = self._applies_list.item(row)
                    prop_id = item.data(Qt.ItemDataRole.UserRole)
                    if prop_id == preset.applies_for:
                        continue
                    if authored & set(_PROPERTY_CHANNELS.get(prop_id, ())):
                        if item.checkState() != Qt.CheckState.Checked:
                            item.setCheckState(Qt.CheckState.Checked)
                        if prop_id not in self._check_order:
                            self._check_order.append(prop_id)
            self._name_edit.setText(preset.name)
            self._description_edit.setPlainText(preset.description)
            for hint in preset.hints:
                self._add_hint_row(
                    hint_id=hint.id,
                    hint_type=hint.type.value,
                    default=str(hint.default),
                    minimum="" if hint.minimum is None else str(hint.minimum),
                    maximum="" if hint.maximum is None else str(hint.maximum),
                )
            # Record the source path so a rename on save can delete the stale
            # file -- but only for user-authored presets. Built-in presets
            # live elsewhere (shipped alongside the editor) and must never
            # be touched: the user's rename always writes a fresh copy to
            # the user dir.
            if preset.source_path and not preset.is_builtin:
                self._original_source_path = Path(preset.source_path)
            self._rebuild_kf_columns()
            self._kf_table.setRowCount(0)
            self._passthrough_rows = []
            self._passthrough_transitions = []
            channels = self._channels_for_selected_properties()
            for entry in preset.kf_requests:
                known_exprs = {k: v for k, v in entry.channel_exprs.items() if k in channels}
                passthrough_exprs = {
                    k: v for k, v in entry.channel_exprs.items() if k not in channels
                }
                known_transitions = {
                    k: v for k, v in entry.channel_transitions.items() if k in channels
                }
                passthrough_transitions = {
                    k: v for k, v in entry.channel_transitions.items() if k not in channels
                }
                self._add_kf_row(
                    duration_expr=entry.duration_expr,
                    channel_exprs=known_exprs,
                    channel_transitions=known_transitions,
                    passthrough=passthrough_exprs,
                    passthrough_transitions=passthrough_transitions,
                )
        finally:
            self._populating = False

    def _collect_hints_blob(self) -> list[dict]:
        out: list[dict] = []
        for row in range(self._hints_table.rowCount()):
            id_item = self._hints_table.item(row, 0)
            type_combo = self._hints_table.cellWidget(row, 1)
            default_widget = self._hints_table.cellWidget(row, 2)
            type_name = type_combo.currentText() if isinstance(type_combo, QComboBox) else "float"
            # read the hint's default value in the representation its
            # widget uses so colour defaults don't get coerced to float
            # (``"0.0"``) and ints don't get silently promoted to floats.
            if type_name == "color":
                if isinstance(default_widget, QLineEdit):
                    default_value: int | float | str = default_widget.text()
                else:
                    default_value = "0,0,0"
            elif type_name == "int":
                if isinstance(default_widget, (JogwheelSpinBox, JogwheelDoubleSpinBox)):
                    default_value = int(default_widget.value())
                else:
                    default_value = 0
            elif type_name == "time":
                if isinstance(default_widget, (TimeInputWidget, JogwheelDoubleSpinBox, JogwheelSpinBox)):
                    default_value = float(default_widget.value())
                else:
                    default_value = 0.0
            else:  # float
                if isinstance(default_widget, (JogwheelDoubleSpinBox, JogwheelSpinBox)):
                    default_value = float(default_widget.value())
                else:
                    default_value = 0.0
            hint: dict = {
                "id": id_item.text() if id_item else "",
                "type": type_name,
                "default": default_value,
            }
            for key, col in (("min", 3), ("max", 4)):
                val = self._read_optional_number(self._hints_table.cellWidget(row, col))
                if val is not None:
                    hint[key] = val
            out.append(hint)
        return out

    @staticmethod
    def _read_optional_number(edit: QWidget | None) -> float | None:
        if not isinstance(edit, QLineEdit):
            return None
        text = edit.text().strip()
        if not text:
            return None
        try:
            return float(text)
        except ValueError:
            return None

    def _collect_kf_blob(self) -> list[dict]:
        out: list[dict] = []
        channels = self._channels_for_selected_properties()
        for row in range(self._kf_table.rowCount()):
            duration_item = self._kf_table.item(row, 0)
            duration = duration_item.text() if duration_item else ""
            channel_exprs: dict[str, str] = {}
            channel_transitions: dict[str, str] = {}
            for idx, channel in enumerate(channels):
                expr_col = 2 * idx + 1
                trans_col = 2 * idx + 2
                cell = self._kf_table.item(row, expr_col)
                channel_exprs[channel] = cell.text() if cell else ""
                combo = self._kf_table.cellWidget(row, trans_col)
                if isinstance(combo, QComboBox):
                    code = combo.currentData()
                    if isinstance(code, str) and code:
                        channel_transitions[channel] = code
            # merge any passthrough (unknown-column) channels we
            # captured in :meth:`_populate_from` or during an applies_for
            # swap so they survive the round-trip to disk.
            if hasattr(self, "_passthrough_rows") and row < len(self._passthrough_rows):
                for key, expr in self._passthrough_rows[row].items():
                    channel_exprs.setdefault(key, expr)
            if (
                hasattr(self, "_passthrough_transitions")
                and row < len(self._passthrough_transitions)
            ):
                for key, code in self._passthrough_transitions[row].items():
                    channel_transitions.setdefault(key, code)
            entry: dict = {"duration": duration, "channels": channel_exprs}
            # Omit the key when no overrides were authored so built-in-shaped
            # presets round-trip through save without gaining an empty object.
            if channel_transitions:
                entry["channel_transitions"] = channel_transitions
            out.append(entry)
        return out

    def _save(self) -> None:
        name = self._name_edit.text().strip()
        blob = {
            "name": name,
            "description": self._description_edit.toPlainText(),
            "applies_for": self._primary_property_id(),
            "hints": self._collect_hints_blob(),
            "kf_requests": self._collect_kf_blob(),
        }
        errors = validate(blob)
        if not name:
            errors.insert(0, "Preset name must not be empty.")
        if not self._checked_property_ids():
            errors.insert(0, "At least one property must be checked under 'Applies for'.")
        if errors:
            self._show_validation_errors(errors)
            return
        if name in builtin_preset_names():
            # Non-blocking Yes/No prompt: :class:`YesNoDialog` only invokes
            # ``_write_and_accept`` on Yes, so the dialog stays open on No and
            # the user can rename.
            self._prompt_shadow_builtin(name, lambda: self._write_and_accept(name, blob))
            return
        self._write_and_accept(name, blob)

    def _write_and_accept(self, name: str, blob: dict) -> None:
        """Commit ``blob`` to disk, build the result preset, and accept the dialog.

        Split from :meth:`_save` so the built-in shadow confirmation can defer
        the write until the user says Yes without the save flow blocking the
        event loop on a modal prompt.
        """
        try:
            self._user_dir.mkdir(parents=True, mode=_USER_STORAGE_DIRECTORY_MODE, exist_ok=True)
        except OSError as exc:
            self._show_validation_errors([f"Could not create user directory: {exc}"])
            return
        # sanitise the filename so names with spaces, slashes or other
        # characters unsafe on the host filesystem don't fail silently.
        safe_name = _sanitize_filename(name)
        target_path = self._user_dir / f"{safe_name}.json"
        try:
            target_path.write_text(json.dumps(blob, indent=2), encoding="utf-8")
        except OSError as exc:
            self._show_validation_errors([f"Could not write preset file: {exc}"])
            return
        # if the user renamed the preset while editing, drop the stale
        # file so we don't accumulate orphaned ``*.json`` files in the user
        # library. Built-in presets live elsewhere and are never touched here.
        if (
            self._original_source_path is not None
            and self._original_source_path.exists()
            and self._original_source_path != target_path
        ):
            try:
                self._original_source_path.unlink()
            except OSError as exc:
                logger.warning(
                    "Could not remove old preset file %s: %s",
                    self._original_source_path, exc,
                )
        hints = tuple(PresetHintSpec(id=h["id"], type=PresetHintType(h["type"]), default=h["default"],
                                     minimum=h.get("min"), maximum=h.get("max")) for h in blob["hints"])
        kf = tuple(PresetKeyFrameEntry(
            duration_expr=e["duration"],
            channel_exprs=dict(e["channels"]),
            channel_transitions=dict(e.get("channel_transitions") or {}),
        ) for e in blob["kf_requests"])
        self._result_preset = EffectPreset(
            name=name, description=blob["description"], applies_for=blob["applies_for"],
            hints=hints, kf_requests=kf, source_path=str(target_path), is_builtin=False,
        )
        # invalidate the module-level preset cache so the next compile
        # and any still-open PresetPanel pick up the saved changes without
        # having to be re-instantiated.
        reload_preset_library()
        self.accept()

    def _on_open_folder_clicked(self) -> None:
        """Open the user preset folder in the system file manager.

        Creates the folder if it does not exist yet so first-time users get
        a real target to explore instead of an error.
        """
        try:
            self._user_dir.mkdir(parents=True, mode=_USER_STORAGE_DIRECTORY_MODE, exist_ok=True)
        except OSError as exc:
            self._show_validation_errors([f"Could not create user directory: {exc}"])
            return
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._user_dir))):
            self._show_validation_errors(
                [f"Could not open preset folder: {self._user_dir}"],
            )

    def _on_load_clicked(self) -> None:
        """Open a picker to load an existing user preset or import a built-in."""
        library = load_preset_library(user_dir=str(self._user_dir))
        if not library:
            self._show_validation_errors(["No presets available to load."])
            return
        presets = sorted(library.values(), key=lambda p: (p.is_builtin, p.name.lower()))
        self._picker_dialog = _PresetPickerDialog(presets, parent=self)
        if not self._picker_dialog.exec():
            return
        chosen = self._picker_dialog.selected_preset()
        if chosen is None:
            return
        self._clear_all()
        self._populate_from(chosen)

    def _clear_all(self) -> None:
        """Reset every editable widget so :meth:`_populate_from` starts clean."""
        self._hints_table.setRowCount(0)
        self._kf_table.setRowCount(0)
        self._passthrough_rows = []
        self._passthrough_transitions = []
        self._name_edit.setText("")
        self._description_edit.setPlainText("")
        self._original_source_path = None

    def _prompt_shadow_builtin(self, name: str, on_yes: Callable[[], None]) -> None:
        """Ask the user before saving under a name that shadows a built-in preset.

        Saving under a built-in's name writes a user-dir JSON that shadows the
        shipped built-in in the merged library (the built-in on disk is never
        touched). That is usually not what the user wants if they just typed
        a fresh name, so we gate the save on an explicit Yes. The dialog is
        kept on ``self._shadow_dialog`` so Qt does not garbage-collect the
        non-blocking :class:`YesNoDialog` before the user clicks.
        """
        self._shadow_dialog = YesNoDialog(
            self,
            "Overwrite built-in preset?",
            f'A built-in preset named "{name}" already exists. '
            "Saving under this name will shadow it in your library "
            "(the shipped preset JSON itself is left untouched). "
            "Do you want to continue?",
            on_yes,
            icon=QMessageBox.Icon.Warning,
            default_accept=False,
        )

    def _show_validation_errors(self, errors: list[str]) -> None:
        self._msgbox = QMessageBox(self)
        self._msgbox.setIcon(QMessageBox.Icon.Warning)
        self._msgbox.setWindowTitle("Preset validation failed")
        self._msgbox.setText("The preset could not be saved.")
        self._msgbox.setDetailedText("\n".join(errors))
        self._msgbox.setStandardButtons(QMessageBox.StandardButton.Ok)
        self._msgbox.show()

    def result_preset(self) -> EffectPreset | None:
        """Return the authored preset, or None if the dialog was cancelled."""
        return self._result_preset


class _PresetPickerDialog(QDialog):
    """Modal picker listing user and built-in presets available for loading.

    Built-in picks are offered as "imports" — :meth:`PresetEditorDialog._populate_from`
    only records an ``_original_source_path`` for non-builtin presets, so saving
    after importing a built-in always writes a fresh copy into the user dir.
    """

    def __init__(self, presets: list[EffectPreset], parent: QWidget | None = None) -> None:
        """Build the picker with user presets grouped above built-ins."""
        super().__init__(parent)
        self.setWindowTitle("Load preset")
        self._selected: EffectPreset | None = None

        layout = QVBoxLayout()
        layout.addWidget(QLabel("Select a preset to load:"))

        self._list = QListWidget()
        user_presets = [p for p in presets if not p.is_builtin]
        builtin_presets = [p for p in presets if p.is_builtin]
        if user_presets:
            self._add_section_header("— User presets —")
            for preset in user_presets:
                self._add_preset_item(preset)
        if builtin_presets:
            self._add_section_header("— Built-in presets (imported as new user preset) —")
            for preset in builtin_presets:
                self._add_preset_item(preset)
        self._list.itemDoubleClicked.connect(lambda _item: self._on_accept())
        self._list.currentItemChanged.connect(self._on_selection_changed)
        layout.addWidget(self._list)

        self._details_label = QLabel("")
        self._details_label.setWordWrap(True)
        self._details_label.setMinimumHeight(40)
        layout.addWidget(self._details_label)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.setLayout(layout)
        self.resize(360, 400)

    def _add_section_header(self, text: str) -> None:
        header = QListWidgetItem(text)
        header.setFlags(Qt.ItemFlag.NoItemFlags)
        self._list.addItem(header)

    def _add_preset_item(self, preset: EffectPreset) -> None:
        item = QListWidgetItem(preset.name)
        item.setData(Qt.ItemDataRole.UserRole, preset)
        self._list.addItem(item)

    def _on_selection_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None,
    ) -> None:
        if current is None:
            self._details_label.setText("")
            return
        preset = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(preset, EffectPreset):
            self._details_label.setText("")
            return
        origin = "built-in" if preset.is_builtin else "user"
        summary = f"applies for: {preset.applies_for} ({origin})"
        if preset.description:
            summary = f"{summary}\n{preset.description}"
        self._details_label.setText(summary)

    def _on_accept(self) -> None:
        current = self._list.currentItem()
        if current is None:
            return
        preset = current.data(Qt.ItemDataRole.UserRole)
        if not isinstance(preset, EffectPreset):
            return
        self._selected = preset
        self.accept()

    def selected_preset(self) -> EffectPreset | None:
        """Return the picked preset or ``None`` if the user cancelled."""
        return self._selected
