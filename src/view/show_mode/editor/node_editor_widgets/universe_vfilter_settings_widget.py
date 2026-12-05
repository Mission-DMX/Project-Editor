"""Read-only description + adapter-config dispatcher for :class:`UniverseVFilter`.

The widget surfaces the linked fixture (name, UUID, universe + start address), the input
signature derived from the current fixture plan, and a row of
``Configure…`` / ``Reset`` buttons per configurable sub-adapter (currently only the
dimmer brightness mixin). "Configure" opens the adapter's own
:class:`NodeEditorFilterConfigWidget` in a modal dialog; on OK the collected overrides
land in the v-filter's ``filter_configurations`` under ``adapter__<id>__<key>`` keys.
"""

from __future__ import annotations

from logging import getLogger
from typing import TYPE_CHECKING, override

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from model.filter import FilterTypeEnumeration
from model.filters.factory import construct_filter_instance
from model.virtual_filters.universe_vfilter import UniverseVFilter
from view.show_mode.editor.node_editor_widgets import NodeEditorFilterConfigWidget

if TYPE_CHECKING:
    from PySide6.QtWidgets import QLayout

    from controller.show_manipulation.fixture_to_filter import FixtureFilterGraph
    from model import Filter

logger = getLogger(__name__)


class UniverseVFilterSettingsWidget(NodeEditorFilterConfigWidget):
    """Describe the fixture link, list exposed inputs, and dispatch adapter configuration."""

    def __init__(self, filter_: Filter, parent: QWidget | None = None) -> None:
        """Build the widget and populate it from ``filter_``'s current state."""
        super().__init__()
        self._filter = filter_
        self._widget = QWidget(parent=parent)
        self._widget.setMinimumSize(800, 600)
        self._adapter_buttons_container: QWidget | None = None
        self._adapter_buttons_layout: QVBoxLayout | None = None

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

        layout.addWidget(QLabel("<b>Exposed inputs:</b>", self._widget))
        self._inputs_table = QTableWidget(self._widget)
        self._inputs_table.setColumnCount(5)
        self._inputs_table.setHorizontalHeaderLabels(
            ["Input", "Data Type", "DMX Channel", "Default", "Adapter"]
        )
        self._inputs_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self._inputs_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self._inputs_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self._inputs_table.horizontalHeader().setStretchLastSection(True)
        self._inputs_table.verticalHeader().setVisible(False)
        layout.addWidget(self._inputs_table)

        self._adapters_label = QLabel("<b>Configurable adapters:</b>", self._widget)
        layout.addWidget(self._adapters_label)
        self._adapter_buttons_container = QWidget(self._widget)
        self._adapter_buttons_layout = QVBoxLayout()
        self._adapter_buttons_layout.setContentsMargins(0, 0, 0, 0)
        self._adapter_buttons_container.setLayout(self._adapter_buttons_layout)
        layout.addWidget(self._adapter_buttons_container)

        layout.addStretch(1)

        self._populate()

    def _populate(self) -> None:
        """Refresh the labels, input table, and adapter button rows from the current plan."""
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
            self._clear_adapter_buttons()
            self._adapters_label.setVisible(False)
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
            self._clear_adapter_buttons()
            self._adapters_label.setVisible(False)
            return
        plan = self._filter._build_plan()
        if plan is None:
            self._inputs_table.setRowCount(0)
            self._clear_adapter_buttons()
            self._adapters_label.setVisible(False)
            return

        self._inputs_table.setRowCount(len(plan.virtual_inputs))
        for row, spec in enumerate(plan.virtual_inputs):
            name_item = QTableWidgetItem(spec.name)
            type_item = QTableWidgetItem(str(spec.data_type))
            channel_item = QTableWidgetItem(_format_dmx_addresses(spec.dmx_addresses))
            if spec.has_default and spec.default_payload is not None:
                default_text = spec.default_payload
            elif spec.delegate_default_to_adapter:
                default_text = "— handled by adapter —"
            else:
                default_text = "— required —"
            default_item = QTableWidgetItem(default_text)
            adapter_item = QTableWidgetItem(spec.adapter_relative_id or "")
            for item in (name_item, type_item, channel_item, default_item, adapter_item):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._inputs_table.setItem(row, 0, name_item)
            self._inputs_table.setItem(row, 1, type_item)
            self._inputs_table.setItem(row, 2, channel_item)
            self._inputs_table.setItem(row, 3, default_item)
            self._inputs_table.setItem(row, 4, adapter_item)

        self._populate_adapter_buttons(plan)

    def _clear_adapter_buttons(self) -> None:
        if self._adapter_buttons_layout is None:
            return
        while self._adapter_buttons_layout.count():
            item = self._adapter_buttons_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
                continue
            child_layout = item.layout()
            if child_layout is not None:
                _clear_layout(child_layout)

    def _populate_adapter_buttons(self, plan: FixtureFilterGraph) -> None:
        """Add a (Configure, Reset) button row per configurable adapter in ``plan``."""
        self._clear_adapter_buttons()
        configurable = [a for a in plan.adapters if a.configurable]
        self._adapters_label.setVisible(bool(configurable))
        for adapter in configurable:
            row = QHBoxLayout()
            label = QLabel(
                f"<b>{adapter.relative_id}</b> "
                f"({_filter_type_display_name(adapter.filter_type)}) — "
                f"channels {_format_dmx_addresses(adapter.dmx_addresses)}",
                self._adapter_buttons_container,
            )
            row.addWidget(label)
            row.addStretch(1)
            configure_btn = QPushButton("Configure…", self._adapter_buttons_container)
            configure_btn.clicked.connect(
                lambda _checked=False, aid=adapter.relative_id, atype=adapter.filter_type:
                self._show_adapter_config_dialog(aid, atype)
            )
            reset_btn = QPushButton("Reset", self._adapter_buttons_container)
            reset_btn.clicked.connect(
                lambda _checked=False, aid=adapter.relative_id: self._reset_adapter(aid)
            )
            row.addWidget(configure_btn)
            row.addWidget(reset_btn)
            self._adapter_buttons_layout.addLayout(row)

    def _reset_adapter(self, adapter_relative_id: str) -> None:
        """Clear all stored overrides for ``adapter_relative_id`` and refresh the table."""
        self._filter.reset_adapter_configs(adapter_relative_id)
        self._populate()

    def _show_adapter_config_dialog(self, adapter_relative_id: str, adapter_filter_type: int) -> None:
        """Open the adapter's own settings widget in a modal; commit overrides on OK."""
        # Importing at call time keeps the module-level import cycle shallow.
        from view.show_mode.editor.filter_settings_item import check_if_filter_has_special_widget

        stored = self._filter.get_adapter_configs(adapter_relative_id)
        # Enrich with the structural defaults that live on the adapter instance
        # inside the fixture plan (fixture-uuid / colorwheel-id / colorwheel-
        # datatype for the colour-wheel adapter; etc.). The stored dict only
        # carries user overrides — the dialog would otherwise come up with the
        # fixture picker showing "No Fixture Selected" every time the user
        # opens it.
        effective = _adapter_plan_configuration(self._filter, adapter_relative_id)
        effective.update(stored)
        temp_filter = construct_filter_instance(
            scene=self._filter.scene,
            filter_id=f"__universe_vfilter_adapter_preview__{adapter_relative_id}",
            filter_type=adapter_filter_type,
            filter_configurations=effective,
        )
        if temp_filter is None:
            logger.warning(
                "UniverseVFilter %s: no filter class registered for adapter type %s",
                self._filter.filter_id,
                adapter_filter_type,
            )
            return
        adapter_widget = check_if_filter_has_special_widget(temp_filter)
        if adapter_widget is None:
            logger.warning(
                "UniverseVFilter %s: adapter %s has no settings widget registered",
                self._filter.filter_id,
                adapter_relative_id,
            )
            return

        # Adapter-owned output flags (dimmer mixin's has_8bit_output / has_16bit_output)
        # are structural: the surrounding v-filter sets them from the fixture's channel
        # layout and would desync from the universe filter's channel_links if the user
        # flipped them here. Hide them.
        if adapter_filter_type == int(FilterTypeEnumeration.VFILTER_DIMMER_BRIGHTNESS_MIXIN):
            set_output_editable = getattr(adapter_widget, "set_output_config_editable", None)
            if callable(set_output_editable):
                set_output_editable(False)

        # Fixture binding is structural for the colour-wheel adapter — the
        # universe v-filter already owns the fixture link via its own
        # ``fixture-uuid`` configuration. Hide the picker so the user can tune
        # the wheel index and mapping without being able to point the adapter
        # at a different fixture (which would desync it from the universe
        # filter's DMX terminals).
        if adapter_filter_type == int(FilterTypeEnumeration.VFILTER_COLOR_TO_COLORWHEEL):
            set_fixture_editable = getattr(adapter_widget, "set_fixture_selection_editable", None)
            if callable(set_fixture_editable):
                set_fixture_editable(False)

        dialog = QDialog(self._widget)
        dialog.setWindowTitle(f"Configure adapter: {adapter_relative_id}")
        dialog.setMinimumSize(500, 400)
        dialog.setModal(True)
        dlg_layout = QVBoxLayout()
        adapter_widget.configuration = temp_filter.filter_configurations
        adapter_widget.parameters = temp_filter.initial_parameters
        dlg_layout.addWidget(adapter_widget.get_widget())
        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        button_box.accepted.connect(dialog.accept)
        button_box.rejected.connect(dialog.reject)
        dlg_layout.addWidget(button_box)
        dialog.setLayout(dlg_layout)
        adapter_widget.parent_opened()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_configs = dict(adapter_widget.configuration)
            self._filter.set_adapter_configs(adapter_relative_id, new_configs)
            self._populate()

    @override
    def _get_configuration(self) -> dict[str, str]:
        """The widget writes directly via :meth:`UniverseVFilter.set_adapter_configs`."""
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


def _adapter_plan_configuration(
    uvf: UniverseVFilter, adapter_relative_id: str,
) -> dict[str, str]:
    """Return the structural ``filter_configurations`` the plan sets on an adapter.

    Rebuilds the plan to find the adapter filter whose ``relative_id`` matches
    the one the user clicked, then returns a shallow copy of that filter's
    ``filter_configurations``. Structural fields seeded by
    :func:`controller.show_manipulation.fixture_to_filter.build_fixture_filter_graph`
    (e.g. the colour-wheel adapter's fixture UUID) land in the dialog that
    way instead of being dropped onto the floor by a dict of pure overrides.
    """
    plan = uvf._build_plan()
    if plan is None:
        return {}
    # The target_filter_id on the matching VirtualInputSpec is the only direct
    # link from a relative id to a concrete plan filter.
    target_filter_id: str | None = None
    for spec in plan.virtual_inputs:
        if spec.adapter_relative_id == adapter_relative_id:
            target_filter_id = spec.target_filter_id
            break
    if target_filter_id is None:
        return {}
    for aux in plan.auxiliary_filters:
        if aux.filter_id == target_filter_id:
            return dict(aux.filter_configurations)
    return {}


def _format_dmx_addresses(addresses: list[int]) -> str:
    """Compact human-readable rendering: ``5``, ``5-8``, or ``5, 7, 9``."""
    if not addresses:
        return "—"
    if len(addresses) == 1:
        return str(addresses[0])
    sorted_addrs = sorted(addresses)
    if sorted_addrs == list(range(sorted_addrs[0], sorted_addrs[-1] + 1)):
        return f"{sorted_addrs[0]}-{sorted_addrs[-1]}"
    return ", ".join(str(a) for a in sorted_addrs)


def _filter_type_display_name(filter_type: int) -> str:
    """Resolve a :class:`FilterTypeEnumeration` value to its member name for the UI."""
    try:
        return FilterTypeEnumeration(filter_type).name
    except ValueError:
        return f"type {filter_type}"


def _clear_layout(layout: QLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()
            continue
        child = item.layout()
        if child is not None:
            _clear_layout(child)
