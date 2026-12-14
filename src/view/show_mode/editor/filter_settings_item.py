"""Module for filter settings editor."""

from __future__ import annotations

import os.path
from logging import getLogger
from typing import TYPE_CHECKING, ClassVar, override

from PySide6.QtCore import Qt
from PySide6.QtSvgWidgets import QGraphicsSvgItem
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QGraphicsItem,
    QLabel,
    QLineEdit,
    QPushButton,
    QStyleOptionGraphicsItem,
    QVBoxLayout,
    QWidget,
)

from model.filter import Filter, FilterTypeEnumeration
from utility import resource_path
from view.show_mode.editor.node_editor_widgets.chaser_editor.color_chaser_widget import ColorChaserFilterConfigWidget
from view.show_mode.editor.node_editor_widgets.cue_editor import CueEditor
from view.show_mode.editor.node_editor_widgets.pan_tilt_constant.pan_tilt_constant_widget import PanTiltConstantWidget
from view.show_mode.editor.node_editor_widgets.property_cue_editor.widget import PropertyCueEditor
from view.show_mode.effect_stacks.filter_config_widget import EffectsStackFilterConfigWidget

from .node_editor_widgets.autotracker_settings import AutotrackerSettingsWidget
from .node_editor_widgets.color_mixing_setup_widget import ColorMixingSetupWidget
from .node_editor_widgets.color_to_colorwheel_adapter_settings_widget import ColorToColorwheelAdapterSetupWidget
from .node_editor_widgets.colordirector_editor.widget import ColordirectorEditorWidget
from .node_editor_widgets.column_select import ColumnSelect
from .node_editor_widgets.dimmer_brightness_mixin_config_widget import DimmerBrightnessMixinConfigWidget
from .node_editor_widgets.dimmer_director_editor import DimmerDirectorEditorWidget
from .node_editor_widgets.event_scheduler_config_widget.event_scheduler_filter_config_widget import (
    EventSchedulerSettingsWidget,
)
from .node_editor_widgets.import_vfilter_settings_widget import ImportVFilterSettingsWidget
from .node_editor_widgets.lua_widget import LuaScriptConfigWidget
from .node_editor_widgets.number_constant_settings_widget import NumberConstantSettingsWidget
from .node_editor_widgets.sequencer_editor.widget import SequencerEditor
from .node_editor_widgets.strobe_generator_config_widget import StrobeGeneratorConfigWidget
from .node_editor_widgets.universe_vfilter_settings_widget import UniverseVFilterSettingsWidget

if TYPE_CHECKING:
    from PySide6.QtGui import QCloseEvent, QFocusEvent, QKeyEvent, QMouseEvent, QPainter

    from .node_editor_widgets import NodeEditorFilterConfigWidget
    from .nodes import FilterNode
logger = getLogger(__name__)


class FilterSettingsItem(QGraphicsSvgItem):
    """GraphicsItem to handle opening filter settings dialog."""

    _open_dialogs: ClassVar[list[QDialog]] = []

    def __init__(self, filter_node: FilterNode, parent: QGraphicsItem, filter_: Filter) -> None:
        """Initialize a filter settings item.

        Args:
            filter_node: The filter node this item belongs to.
            parent: The parent QGraphicsItem.
            filter_: The filter that should be configured.

        """
        super().__init__(resource_path(os.path.join("resources", "icons", "settings.svg")), parent)
        self._dialog = None
        self._filter_node = filter_node
        self._on_update = lambda: None
        self._parent = parent
        self.setScale(0.2)
        self.update_position()
        self._filter = filter_
        self._mb_updated: bool = False

    def update_position(self) -> None:
        """Update the position of the button after the filter node size changed."""
        self.setPos(0, 0)
        self.moveBy(self._parent.boundingRect().width() / 2 - 6, self._parent.boundingRect().height() - 20)

    @override
    def focusOutEvent(self, ev: QFocusEvent) -> None:
        super().focusOutEvent(ev)
        if self._on_update is not None:
            self._on_update()

    @override
    def keyPressEvent(self, ev: QKeyEvent) -> None:
        if ev.key() == Qt.Key.Key_Enter or (ev.key() == Qt.Key.Key_Return and self._on_update is not None):
            self._on_update()
            return
        super().keyPressEvent(ev)

    @override
    def mousePressEvent(self, ev: QMouseEvent) -> None:
        """Handle left mouse button click by opening filter settings dialog."""
        if not self._filter.configuration_supported:
            return
        if ev.button() == Qt.MouseButton.LeftButton:
            # TODO make sure that we're opening it in the same dialog, fixed to a screen unless settings request
            #  otherwise
            if self._dialog is not None:
                self._dialog.deleteLater()
            self._dialog = FilterSettingsDialog(self._filter_node)
            self._dialog.show()

    @override
    def paint(self, painter: QPainter, option: QStyleOptionGraphicsItem, widget: QWidget | None = ...) -> None:
        if not self._filter.configuration_supported:
            if not self._mb_updated:
                self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                self._mb_updated = True
        else:
            # TODO draw a round rect around borders
            super().paint(painter, option, widget)


def check_if_filter_has_special_widget(filter_: Filter) -> NodeEditorFilterConfigWidget | None:
    """Check for special configuration widgets.

    This method checks if there is a special configuration widget implemented for the given filter.
    If there is, it will instantiate and return it. Otherwise, it returns None and leaves the
    task of generating a generic one to the dialog.

    Args:
        filter_: The filter to check for.

    Returns:
        The instantiated settings widget or None.

    """
    if 39 <= filter_.filter_type <= 43:
        return ColumnSelect(filter_)
    if filter_.filter_type in [FilterTypeEnumeration.FILTER_TYPE_CUES, FilterTypeEnumeration.VFILTER_CUES]:
        return CueEditor(f=filter_)
    if filter_.filter_type == FilterTypeEnumeration.VFILTER_PROPERTY_BASED_CUES:
        return PropertyCueEditor(f=filter_)
    if filter_.filter_type == 50:
        return LuaScriptConfigWidget()
    if filter_.filter_type == FilterTypeEnumeration.VFILTER_POSITION_CONSTANT:
        return PanTiltConstantWidget(filter_)
    if filter_.filter_type == int(FilterTypeEnumeration.VFILTER_AUTOTRACKER):
        return AutotrackerSettingsWidget()
    if filter_.filter_type == int(FilterTypeEnumeration.VFILTER_UNIVERSE):
        return UniverseVFilterSettingsWidget(filter_)
    if filter_.filter_type == int(FilterTypeEnumeration.VFILTER_EFFECTSSTACK):
        return EffectsStackFilterConfigWidget(filter_)
    if filter_.filter_type == int(FilterTypeEnumeration.VFILTER_IMPORT):
        return ImportVFilterSettingsWidget(filter_)
    if filter_.filter_type == int(FilterTypeEnumeration.VFILTER_COLOR_MIXER):
        return ColorMixingSetupWidget()
    if filter_.filter_type == int(FilterTypeEnumeration.VFILTER_COLOR_TO_COLORWHEEL):
        return ColorToColorwheelAdapterSetupWidget(filter_)
    if filter_.filter_type == FilterTypeEnumeration.VFILTER_SEQUENCER:
        return SequencerEditor(f=filter_)
    if filter_.filter_type == FilterTypeEnumeration.VFILTER_DIMMER_BRIGHTNESS_MIXIN:
        return DimmerBrightnessMixinConfigWidget()
    if filter_.filter_type == FilterTypeEnumeration.VFILTER_COLORDIRECTOR:
        return ColordirectorEditorWidget(filter_)
    if filter_.filter_type == FilterTypeEnumeration.FILTER_DIMMER_DIRECTOR:
        return DimmerDirectorEditorWidget(filter_)
    if filter_.filter_type == FilterTypeEnumeration.FILTER_COLOR_CHASER:
        return ColorChaserFilterConfigWidget(filter_)
    if filter_.filter_type in [FilterTypeEnumeration.FILTER_CONSTANT_8BIT,
                               FilterTypeEnumeration.FILTER_CONSTANT_16_BIT,
                               FilterTypeEnumeration.FILTER_CONSTANT_FLOAT,
                               FilterTypeEnumeration.FILTER_RESPONDING_CONSTANT_8BIT,
                               FilterTypeEnumeration.FILTER_RESPONDING_CONSTANT_16BIT,
                               FilterTypeEnumeration.FILTER_RESPONDING_CONSTANT_FLOAT]:
        return NumberConstantSettingsWidget(filter_)
    if filter_.filter_type == FilterTypeEnumeration.FILTER_EVENT_SCHEDULER:
        return EventSchedulerSettingsWidget()
    if filter_.filter_type in [FilterTypeEnumeration.FILTER_SERIES_STROBE_GENERATOR_8BIT,
                               FilterTypeEnumeration.FILTER_SERIES_STROBE_GENERATOR_16BIT,
                               FilterTypeEnumeration.FILTER_SERIES_STROBE_GENERATOR_FLOAT]:
        return StrobeGeneratorConfigWidget(filter_)
    return None


class FilterSettingsDialog(QDialog):
    """A dialog to configure a filter."""

    def __init__(self, filter_node: FilterNode) -> None:
        """Initialize the dialog."""
        super().__init__()
        self._filter_node = filter_node
        self.filter = filter_node.filter

        self.setWindowTitle(f"Filter Settings: {filter_node.filter.filter_id}")
        # Form layout:
        # Initial Parameters
        # ip1_name: ip1_value_editable
        # ip2_name: ip2_value_editable
        # Filter Configurations
        # fc1_name: fc1_value_editable
        # fc2_name: fc2_value_editable
        # Function pointer to handle patching information. Only set, when filter is universe filter

        self._special_widget = check_if_filter_has_special_widget(self.filter)
        if self._special_widget:
            layout = QVBoxLayout()
            self._special_widget.configuration = self.filter.filter_configurations
            self._special_widget.parameters = self.filter.initial_parameters
            layout.addWidget(self._special_widget.get_widget())
        else:
            layout = QFormLayout()
            add_patch_info: bool = self.filter.filter_type == 11
            # Only add initial parameters section if present
            if len(self.filter.initial_parameters) > 0:
                layout.addRow("Initial Parameters", QLabel(""))
                for key, value in self.filter.initial_parameters.items():
                    line_edit = QLineEdit()
                    line_edit.setText(value)
                    line_edit.textChanged.connect(lambda new_value, _key=key: self._ip_value_changed(_key, new_value))
                    layout.addRow(key, line_edit)
            # Only add filter configuration section if present
            if len(self.filter.filter_configurations) > 0:
                layout.addRow("Filter Configurations", QLabel(""))
                for key, value in self.filter.filter_configurations.items():
                    display_key = self._add_patch_info(key, value) if add_patch_info else key
                    line_edit = QLineEdit()
                    line_edit.setText(value)
                    line_edit.textChanged.connect(lambda new_value, _key=key: self._fc_value_changed(_key, new_value))
                    layout.addRow(display_key, line_edit)
        self._ok_button = QPushButton("Ok")
        self._ok_button.pressed.connect(self._ok_button_pressed)

        if isinstance(layout, QFormLayout):
            layout.addRow("", self._ok_button)
        else:
            layout.addWidget(self._ok_button)

        self.setLayout(layout)

    def _add_patch_info(self, key: str, value: str) -> str:
        if self.filter.filter_type != 11:
            return key
        # Only channel inputs have patching info
        if key == "universe":
            return key
        universe_id = int(self.filter.filter_configurations["universe"])
        if not self.filter.scene.board_configuration.universe(universe_id):
            logger.warning("FilterSettingsItem: Could not find universe %s", universe_id)
            return key

        # Fetch patching short name
        key = "Empty"
        for fixture in self.filter.scene.board_configuration.fixtures:
            if fixture.universe_id == universe_id and value in range(
                fixture.start_index, fixture.start_index + fixture.channel_length + 1
            ):
                key = f"{key} : {fixture.short_name}"
                break

        return key

    def _ip_value_changed(self, key: str, value: str) -> None:
        # Todo rework to direct dict action
        self.filter.initial_parameters[key] = value

    def _fc_value_changed(self, key: str, value: str) -> None:
        # Todo rework to direct dict action
        self.filter.filter_configurations[key] = value

    def _ok_button_pressed(self) -> None:
        if self._special_widget:
            self.filter.filter_configurations.update(self._special_widget.configuration)
            self.filter.initial_parameters.update(self._special_widget.parameters)
        self.close()

    @override
    def closeEvent(self, arg__1: QCloseEvent) -> None:
        if self._special_widget:
            self._special_widget.parent_closed(self._filter_node)
        else:
            self._filter_node.update_node_after_settings_changed()
            if self._filter_node.fsi is not None:
                self._filter_node.fsi.update_position()
        super().closeEvent(arg__1)

    @override
    def show(self) -> None:
        super().show()
        if self._special_widget:
            self._special_widget.parent_opened()
