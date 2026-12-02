"""Read-only settings widget for :class:`UniverseVFilter`.

The widget surfaces the linked fixture (name, UUID, universe + start address) and the
input signature derived from the current fixture plan. Nothing is editable — the v-filter
is driven entirely by its ``fixture-uuid`` configuration, which is set at construction
time from the universe browser double-click handler.
"""

from __future__ import annotations

from typing import override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from model import Filter
from model.virtual_filters.universe_vfilter import UniverseVFilter
from view.show_mode.editor.node_editor_widgets import NodeEditorFilterConfigWidget


class UniverseVFilterSettingsWidget(NodeEditorFilterConfigWidget):
    """Read-only description of the fixture link and the generated input ports."""

    def __init__(self, filter_: Filter, parent: QWidget | None = None) -> None:
        """Build the widget and populate it from ``filter_``'s current state."""
        super().__init__()
        self._filter = filter_
        self._widget = QWidget(parent=parent)
        layout = QVBoxLayout()
        self._widget.setLayout(layout)

        self._fixture_label = QLabel(self._widget)
        self._fixture_label.setWordWrap(True)
        layout.addWidget(self._fixture_label)

        self._address_label = QLabel(self._widget)
        layout.addWidget(self._address_label)

        self._status_label = QLabel(self._widget)
        self._status_label.setStyleSheet("color: #aa6600;")
        layout.addWidget(self._status_label)

        self._inputs_table = QTableWidget(self._widget)
        self._inputs_table.setColumnCount(3)
        self._inputs_table.setHorizontalHeaderLabels(["Input", "Data Type", "Default"])
        self._inputs_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._inputs_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._inputs_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._inputs_table.verticalHeader().setVisible(False)
        layout.addWidget(self._inputs_table)

        self._populate()

    def _populate(self) -> None:
        """Refresh the labels and the input table from the v-filter's current plan."""
        fixture_uuid = self._filter.filter_configurations.get("fixture-uuid", "")
        fixture = None
        if fixture_uuid and self._filter.scene is not None:
            fixture = self._filter.scene.board_configuration.get_fixture(fixture_uuid)

        if fixture is None:
            self._fixture_label.setText(f"<b>Linked fixture:</b> &lt;unbound&gt; (uuid: {fixture_uuid or '—'})")
            self._address_label.setText("")
            self._status_label.setText(
                "No fixture is bound. The v-filter will not emit any output when serialized."
            )
            self._inputs_table.setRowCount(0)
            return

        self._fixture_label.setText(
            f"<b>Linked fixture:</b> {fixture.name} ({fixture.short_name})<br>"
            f"<b>UUID:</b> {fixture.uuid}"
        )
        self._address_label.setText(
            f"<b>Universe:</b> {fixture.universe_id} &nbsp;&nbsp; "
            f"<b>Start channel:</b> {fixture.start_index + 1} &nbsp;&nbsp; "
            f"<b>Channels:</b> {fixture.channel_length}"
        )
        self._status_label.setText("")

        if not isinstance(self._filter, UniverseVFilter):
            self._inputs_table.setRowCount(0)
            return
        plan = self._filter._build_plan()
        if plan is None:
            self._inputs_table.setRowCount(0)
            return

        self._inputs_table.setRowCount(len(plan.virtual_inputs))
        for row, spec in enumerate(plan.virtual_inputs):
            name_item = QTableWidgetItem(spec.name)
            type_item = QTableWidgetItem(str(spec.data_type))
            default_text = spec.default_payload if (spec.has_default and spec.default_payload is not None) else "— required —"
            default_item = QTableWidgetItem(default_text)
            for item in (name_item, type_item, default_item):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._inputs_table.setItem(row, 0, name_item)
            self._inputs_table.setItem(row, 1, type_item)
            self._inputs_table.setItem(row, 2, default_item)

    @override
    def _get_configuration(self) -> dict[str, str]:
        """Read-only widget — no configuration changes are ever committed from here."""
        return {}

    @override
    def _load_configuration(self, conf: dict[str, str]) -> None:
        """Refresh the display when the dialog re-synchronises the filter configuration."""
        self._populate()

    @override
    def get_widget(self) -> QWidget:
        return self._widget

    @override
    def _load_parameters(self, parameters: dict[str, str]) -> None:
        pass

    @override
    def _get_parameters(self) -> dict[str, str]:
        return {}

    @override
    def parent_opened(self) -> None:
        self._populate()
