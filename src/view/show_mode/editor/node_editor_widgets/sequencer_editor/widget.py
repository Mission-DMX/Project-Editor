"""Primary filter configuration widget of the sequencer filter."""

from __future__ import annotations

from logging import getLogger
from typing import TYPE_CHECKING

from PySide6.QtGui import QAction, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QInputDialog,
    QListWidget,
    QMessageBox,
    QScrollArea,
    QSplitter,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from model.control_desk import BankSet
from model.filter import DataType
from model.filter_data.sequencer.sequencer_channel import SequencerChannel
from model.filter_data.sequencer.sequencer_filter_model import SequencerFilterModel
from model.filter_data.sequencer.transition import Transition
from proto import Console_pb2
from view.dialogs.selection_dialog import SelectionDialog
from view.show_mode.editor.node_editor_widgets.cue_editor.channel_input_dialog import (
    ChannelInputDialog,
    MultiChannelInputDialog,
)
from view.show_mode.editor.node_editor_widgets.cue_editor.preview_edit_widget import (
    ExternalChannelDefinition,
    PreviewEditWidget,
)
from view.show_mode.editor.node_editor_widgets.cue_editor.yes_no_dialog import YesNoDialog
from view.show_mode.editor.node_editor_widgets.sequencer_editor.channel_edit_dialog import ChannelEditDialog
from view.show_mode.editor.node_editor_widgets.sequencer_editor.channel_label import ChannelLabel
from view.show_mode.editor.node_editor_widgets.sequencer_editor.event_selection_dialog import EventSelectionDialog
from view.show_mode.editor.node_editor_widgets.sequencer_editor.transition_label import TransitionLabel
from view.show_mode.editor.show_browser.annotated_item import AnnotatedListWidgetItem

if TYPE_CHECKING:
    from PySide6.QtWidgets import QAbstractButton

    from model import Filter

logger = getLogger(__name__)


class SequencerEditor(PreviewEditWidget):
    """Editor for the sequencer filter."""

    def __init__(self, parent: QWidget = None, f: Filter | None = None) -> None:
        """Instantiate a sequencer editor.

        Args:
            parent: The parent widget.
            f: The filter to edit the settings for.

        """
        super().__init__(f)
        self._timeline_container.generate_individual_frames = True
        self._parent_widget = QSplitter(parent=parent)
        self._parent_widget.setMinimumWidth(1000)
        self._parent_widget.setOrientation(Qt.Orientation.Vertical)
        self._model = SequencerFilterModel()
        self._transition_widget_map: dict[Transition, TransitionLabel] = {}
        settings_splitter = QSplitter(self._parent_widget)
        channel_panel = QWidget(settings_splitter)
        layout = QVBoxLayout()
        channel_toolbar = QToolBar(channel_panel)
        add_channel_action = QAction("Add Channel", channel_toolbar)
        add_channel_action.setShortcut("Ctrl+K")
        add_channel_action.triggered.connect(self._add_channel_pressed)
        channel_toolbar.addAction(add_channel_action)
        add_multi_channel_action = QAction("Add Multiple Channels", channel_toolbar)
        add_multi_channel_action.triggered.connect(self._add_multi_channel_action_triggered)
        channel_toolbar.addAction(add_multi_channel_action)
        self._edit_channel_action = QAction("Edit Channel", channel_toolbar)
        self._edit_channel_action.triggered.connect(self._edit_channel_triggered)
        channel_toolbar.addAction(self._edit_channel_action)
        channel_toolbar.addSeparator()
        remove_channel_action = QAction("Remove Channel", channel_toolbar)
        remove_channel_action.setShortcut("Ctrl+R")
        remove_channel_action.triggered.connect(self._remove_channel_pressed)
        channel_toolbar.addAction(remove_channel_action)
        layout.addWidget(channel_toolbar)
        self._channel_list_widget = QListWidget(channel_panel)
        layout.addWidget(self._channel_list_widget)
        channel_panel.setLayout(layout)
        settings_splitter.addWidget(channel_panel)

        transition_panel = QWidget(settings_splitter)
        layout = QVBoxLayout()
        transition_toolbar = QToolBar(transition_panel)
        add_transition_action = QAction("Add Transition", transition_toolbar)
        add_transition_action.setShortcut("Ctrl+N")
        add_transition_action.triggered.connect(self._add_transition_pressed)
        transition_toolbar.addAction(add_transition_action)
        self.transition_add_channel_action = QAction("Add Channel to Transition", transition_toolbar)
        self.transition_add_channel_action.triggered.connect(self._add_channel_to_transition_pressed)
        self.transition_add_channel_action.setEnabled(False)
        transition_toolbar.addAction(self.transition_add_channel_action)
        self._link_event_action = QAction("Link Events", transition_toolbar)
        self._link_event_action.setEnabled(False)
        self._link_event_action.setShortcut("Ctrl+L")
        self._link_event_action.triggered.connect(self._link_event_action_clicked)
        transition_toolbar.addAction(self._link_event_action)
        self._rename_transition_action = QAction("Rename Transition", transition_toolbar)
        self._rename_transition_action.setEnabled(False)
        self._rename_transition_action.triggered.connect(self._rename_transition_triggered)
        transition_toolbar.addAction(self._rename_transition_action)
        transition_toolbar.addSeparator()
        self._remove_transition_action = QAction("Remove Transition", transition_toolbar)
        self._remove_transition_action.triggered.connect(self._remove_transition_clicked)
        self._remove_transition_action.setEnabled(False)
        transition_toolbar.addAction(self._remove_transition_action)
        transition_toolbar.addSeparator()
        self._preload_on_cue_switch_cb = QCheckBox("Preload defaults on cue switch")
        self._preload_on_cue_switch_cb.setToolTip(
            "When enabled, selecting a different cue in live preview also resets each fader "
            "to the channel's configured default value."
        )
        self._preload_on_cue_switch_cb.toggled.connect(self._preload_on_cue_switch_toggled)
        transition_toolbar.addWidget(self._preload_on_cue_switch_cb)
        layout.addWidget(transition_toolbar)
        self._transition_list_widget = QListWidget(transition_panel)
        self._transition_list_widget.currentRowChanged.connect(self._transition_selected)
        layout.addWidget(self._transition_list_widget)
        transition_panel.setLayout(layout)
        settings_splitter.addWidget(transition_panel)
        self._parent_widget.addWidget(settings_splitter)

        timeline_scroll_area = QScrollArea()
        timeline_panel = QWidget(self._parent_widget)
        layout = QVBoxLayout()
        timeline_toolbar = QToolBar(timeline_panel)
        timeline_toolbar.addWidget(self.transition_type_select_widget)
        timeline_toolbar.addAction(self._gui_rec_action)
        timeline_toolbar.addAction(self._record_from_image_action)
        timeline_toolbar.addWidget(self.zoom_panel)
        layout.addWidget(timeline_toolbar)
        layout.addWidget(self._timeline_container)
        timeline_panel.setLayout(layout)

        timeline_scroll_area.setWidget(timeline_panel)
        timeline_scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        timeline_scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        timeline_scroll_area.horizontalScrollBar().setEnabled(False)
        timeline_scroll_area.setWidgetResizable(True)
        self._parent_widget.addWidget(timeline_scroll_area)
        self._parent_widget.setStretchFactor(1, 3)

        self._input_dialog: QDialog | None = None
        self._selected_transition: Transition | None = None

    def _get_configuration(self) -> dict[str, str]:
        """Get the configuration of the sequencer filter."""
        if self._selected_transition is not None and self._timeline_container.cue is not None:
            self._selected_transition.update_frames_from_cue(self._timeline_container.cue, self._model.channels)
        return self._model.get_configuration()

    def _load_configuration(self, conf: dict[str, str]) -> None:
        """Load the current configuration of the sequencer filter."""
        self._model.load_configuration(conf)
        self._populate_data()
        self._restore_preload_on_cue_switch_state()

    @property
    def _preload_on_cue_switch_hint_key(self) -> str | None:
        """Return the ui_hints key used to persist the preload-on-cue-switch flag, or None if unavailable."""
        if self._filter_instance is None:
            return None
        return f"sequencer-preload-on-cue-switch:{self._filter_instance.filter_id}"

    def _restore_preload_on_cue_switch_state(self) -> None:
        """Restore the preload-on-cue-switch checkbox state from board ui_hints if present."""
        key = self._preload_on_cue_switch_hint_key
        if key is None:
            return
        stored = self._filter_instance.scene.board_configuration.ui_hints.get(key)
        if stored is None:
            return
        self._preload_on_cue_switch_cb.blockSignals(True)
        try:
            self._preload_on_cue_switch_cb.setChecked(stored.lower() == "true")
        finally:
            self._preload_on_cue_switch_cb.blockSignals(False)

    def _preload_on_cue_switch_toggled(self, checked: bool) -> None:
        """Persist the checkbox state to board ui_hints."""
        key = self._preload_on_cue_switch_hint_key
        if key is None:
            return
        self._filter_instance.scene.board_configuration.ui_hints[key] = "true" if checked else "false"

    def _link_bankset(self) -> None:
        """Link the bankset and preload each channel's default value onto its fader."""
        super()._link_bankset()
        self._preload_channel_defaults_to_faders()

    def _preload_channel_defaults_to_faders(self) -> None:
        """Set each linked fader to the default value configured on its sequencer channel."""
        if self._bankset is None:
            return
        for channel in self._model.channels:
            col = self.bs_to_channel_mapping.get(channel.name)
            if col is None:
                continue
            value = channel.default_value
            match channel.data_type:
                case DataType.DT_COLOR:
                    col.color = value
                case DataType.DT_8_BIT:
                    col.fader_position = round(int(value) * 65535 / 255)
                case DataType.DT_16_BIT:
                    col.fader_position = int(value)
                case DataType.DT_DOUBLE:
                    col.fader_position = max(0, min(65535, round(float(value) * 65535)))
                case DataType.DT_BOOL:
                    col.fader_position = 0 if not value else 65535
                case _:
                    logger.warning("Cannot preload default for channel %s: unsupported data type %s.",
                                   channel.name, channel.data_type)
        self._bankset.update()
        BankSet.push_messages_now()

    def get_widget(self) -> QWidget:
        """Return the widget to be placed in the editor dialog."""
        return self._parent_widget

    def _load_parameters(self, parameters: dict[str, str]) -> None:
        """As the sequencer filter does not use parameters, this method does nothing."""
        return  # Nothing to do here

    def _get_parameters(self) -> dict[str, str]:
        """Return an empty dictionary as the sequencer filter does not use parameters."""
        return {}

    def _get_model_channels(self) -> list[tuple[str, DataType]]:
        """Retrieve all available channels as a list of tuples."""
        return [(c.name, c.data_type) for c in self._model.channels]

    def get_channel_list(self) -> list[ExternalChannelDefinition]:
        """Retrieve all available channels as a list of ExternalChannelDefinition objects."""
        cdef_list: list[ExternalChannelDefinition] = []
        for c in self._model.channels:
            ec = ExternalChannelDefinition(c.data_type, c.name, self.bs_to_channel_mapping.get(c.name), self._bankset)
            cdef_list.append(ec)
        return cdef_list

    def _transition_selected(self, new_transition: Transition | int | None) -> None:
        """Handle when the user select a transition."""
        if isinstance(new_transition, int):
            logger.info("Looking up transition %i.", new_transition)
            item = self._transition_list_widget.item(new_transition)
            new_transition = item.annotated_data if item is not None else None
        if self._selected_transition is not None:
            self._deselect_transition()
        if new_transition is not None:
            self._timeline_container.cue = new_transition.to_cue()
            self._remove_transition_action.setEnabled(True)
            self.set_editing_enabled(True)
            self.transition_add_channel_action.setEnabled(True)
            self._link_event_action.setEnabled(True)
            self._rename_transition_action.setEnabled(True)
        else:
            self._timeline_container.cue = None
            self._remove_transition_action.setEnabled(False)
            self.set_editing_enabled(False)
            self.transition_add_channel_action.setEnabled(False)
            self._link_event_action.setEnabled(False)
            self._rename_transition_action.setEnabled(False)
        self._selected_transition = new_transition
        self._recolor_bankset()
        if (
            new_transition is not None
            and self._bankset is not None
            and self._preload_on_cue_switch_cb.isChecked()
        ):
            self._preload_channel_defaults_to_faders()

    def _deselect_transition(self) -> None:
        """Deselect any previous transition."""
        if self._selected_transition is None:
            return
        cue = self._timeline_container.cue
        if cue is not None:
            self._selected_transition.update_frames_from_cue(cue, self._model.channels)
        self._timeline_container.cue = None
        self._selected_transition = None
        self._remove_transition_action.setEnabled(False)
        self.set_editing_enabled(False)
        self.transition_add_channel_action.setEnabled(False)
        self._link_event_action.setEnabled(False)

    def _add_transition(self, t: Transition, is_new_transition: bool = True) -> None:
        """Add a transition to the sequence editor.

        Args:
            t: Transition to add.
            is_new_transition: Whether the transition is new or already present in the model.

        """
        if is_new_transition:
            self._model.append_transition(t)
        li = AnnotatedListWidgetItem(self._transition_list_widget)
        li.annotated_data = t
        item_widget = TransitionLabel(t, self._transition_list_widget.count(), self._transition_list_widget)
        li.setSizeHint(item_widget.sizeHint())
        self._transition_list_widget.addItem(li)
        self._transition_list_widget.setItemWidget(li, item_widget)
        self._transition_widget_map[t] = item_widget
        if is_new_transition or self._selected_transition is None:
            self._transition_selected(t)

    def _add_channel(self, c: SequencerChannel, is_new_channel: bool = True) -> None:
        """Add a channel to the sequence editor.

        Args:
            c: Channel to add.
            is_new_channel: Whether the channel is new or already present in the model.

        """
        if self._model.get_channel_by_name(c.name) is not None:
            logger.warning("Skipping adding of channel as name '%s' is not unique.", c.name)
            self._input_dialog = QMessageBox(
                QMessageBox.Icon.Warning,
                "Channel name not unique",
                "The channel was not added due to its name being not unique.",
            )
            self._input_dialog.setModal(True)
            self._input_dialog.show()
            return
        if is_new_channel:
            self._model.append_channel(c)
        self._add_existing_channel_to_list(c, is_new_channel)

    def _add_existing_channel_to_list(self, c: SequencerChannel, is_new_channel: bool) -> None:
        """Add a given channel to the channel selection list.

        Args:
            c: Channel to add.
            is_new_channel: Whether the channel is new or already present in the model.

        """
        li = AnnotatedListWidgetItem(self._channel_list_widget)
        li.annotated_data = c
        item_widget = ChannelLabel(c, self._channel_list_widget)
        li.setSizeHint(item_widget.sizeHint())
        if self._filter_instance is not None and self._filter_instance.in_preview_mode:
            self.link_column_to_channel(c.name, c.data_type, not is_new_channel)
        self._channel_list_widget.addItem(li)
        self._channel_list_widget.setItemWidget(li, item_widget)

    def _add_channel_pressed(self) -> None:
        """Handle the user activating the add_channel action."""
        self._input_dialog = ChannelInputDialog(
            self._parent_widget, lambda name, dtype: self._add_channel(SequencerChannel(name=name, dtype=dtype))
        )
        self._input_dialog.show()

    def _add_multi_channel_action_triggered(self) -> None:
        """Same as _add_channel_pressed but for multi dialog."""
        self._input_dialog = MultiChannelInputDialog(
            self._parent_widget, lambda name, dtype: self._add_channel(SequencerChannel(name=name, dtype=dtype))
        )
        self._input_dialog.show()

    def _remove_channel_pressed(self) -> None:
        """Handle the user activating the remove_channel action."""
        self._input_dialog = SelectionDialog(
            "Remove Channels",
            "Please select Channels to remove.",
            [c.name for c in self._model.channels],
            self._parent_widget,
        )
        self._input_dialog.accepted.connect(self._remove_channels_button_pressed_final)
        self._input_dialog.show()

    def _remove_channels_button_pressed_final(self) -> None:
        """Handle the user confirming the deletion of the selected channels."""
        if not isinstance(self._input_dialog, SelectionDialog):
            return
        orig_t = self._selected_transition
        self._deselect_transition()
        channels_to_remove = self._input_dialog.selected_items
        self._model.remove_channels(channels_to_remove)
        items_to_remove = []
        for item_index in range(self._channel_list_widget.count()):
            item = self._channel_list_widget.item(item_index)
            if not isinstance(item, AnnotatedListWidgetItem):
                continue
            if item.annotated_data.name in channels_to_remove:
                items_to_remove.append(item)
        for item in items_to_remove:
            self._channel_list_widget.takeItem(self._channel_list_widget.row(item))
        self._transition_selected(orig_t)
        self._input_dialog.deleteLater()

    def _add_transition_pressed(self) -> None:
        """Handle the user activating the add_transition action."""
        self._input_dialog = SelectionDialog(
            "Select Channels",
            "Please select Channels to add in the new transition.",
            [c.name for c in self._model.channels],
            self._parent_widget,
        )
        self._input_dialog.accepted.connect(self._add_transition_pressed_final)
        self._input_dialog.show()

    def _add_transition_pressed_final(self) -> None:
        """Handle the user selecting all channels to add to the new transition."""
        t = Transition()
        if not isinstance(self._input_dialog, SelectionDialog):
            logger.error("Expected SelectionDialog.")
            return
        channel_dict = {}
        for c_name in self._input_dialog.selected_items:
            channel_dict[c_name] = self._model.get_channel_by_name(c_name).data_type
        t.preselected_channels = channel_dict
        t.name = "No Name"
        self._add_transition(t, True)
        self._input_dialog.deleteLater()

    def _add_channel_to_transition_pressed(self) -> None:
        """Handle the callback that lets the user add channels to an existing transition."""
        channels_avail = []
        existing_channel_names = self._selected_transition.preselected_channels.keys()
        for c in self._model.channels:
            channel_name = c.name
            if channel_name in existing_channel_names:
                continue
            channels_avail.append(channel_name)
        self._input_dialog = SelectionDialog(
            "Select Channels",
            "Please select Channels to add in the existing transition.",
            channels_avail,
            self._parent_widget,
        )
        self._input_dialog.accepted.connect(self._add_channel_to_transition_pressed_final)
        self._input_dialog.show()

    def _add_channel_to_transition_pressed_final(self) -> None:
        """Handle the callback after the user selects which channels to add to an existing transition."""
        if self._selected_transition is None:
            logger.error("No transition selected while adding channels to it.")
            return
        if not isinstance(self._input_dialog, SelectionDialog):
            logger.error("Expected SelectionDialog.")
            return
        channel_dict: dict[str, DataType] = {}
        for c_name in self._input_dialog.selected_items:
            channel_dict[c_name] = self._model.get_channel_by_name(c_name).data_type
        self._selected_transition.update_preselected_channels(channel_dict)
        self._transition_selected(self._selected_transition)

    def _remove_transition_clicked(self) -> None:
        """Handle the callback if the user chooses to delete a transition."""
        self._input_dialog = QMessageBox(self._parent_widget)
        self._input_dialog.setModal(True)
        self._input_dialog.setWindowTitle("Delete Transition")
        self._input_dialog.setText("Do you really want to delete this transition?")
        self._input_dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Abort)
        self._input_dialog.setIcon(QMessageBox.Icon.Warning)
        self._input_dialog.buttonClicked.connect(self._remove_transition_final)
        self._input_dialog.show()

    def _remove_transition_final(self, button: QAbstractButton) -> None:
        """Handle the callback after the user confirms deletion of a transition."""
        if not isinstance(self._input_dialog, QMessageBox):
            logger.error("Expected message box as delete dialog.")
            return
        if (
            self._input_dialog.buttonRole(button) == QMessageBox.ButtonRole.YesRole
            and self._selected_transition is not None
        ):
            self._model.remove_transition(self._selected_transition)
            items_to_remove = []
            for item_index in range(self._transition_list_widget.count()):
                item = self._transition_list_widget.item(item_index)
                if not isinstance(item, AnnotatedListWidgetItem):
                    continue
                if item.annotated_data == self._selected_transition:
                    items_to_remove.append(item)
            for item in items_to_remove:
                self._transition_list_widget.takeItem(self._transition_list_widget.row(item))
            self._deselect_transition()
        self._input_dialog.deleteLater()

    def _link_event_action_clicked(self) -> None:
        """Handle the callback when the user clicks the link action button."""
        self._input_dialog = EventSelectionDialog(self._parent_widget)
        self._input_dialog.accepted.connect(self._link_event_action_clicked_final)
        self._input_dialog.show()

    def _link_event_action_clicked_final(self) -> None:
        """Handle the callback after the user specifies which actions to link."""
        if not isinstance(self._input_dialog, EventSelectionDialog):
            logger.error("Expected event selection dialog.")
            return
        if self._selected_transition is None:
            logger.error("Expected selected transition to exist")
            return
        self._selected_transition.trigger_event = self._input_dialog.selected_event
        self._transition_widget_map[self._selected_transition].update_labels(self._selected_transition)

    def _recolor_bankset(self) -> None:
        """Set the LCD background color of associated bank set columns based on the current transition state.

        The color is set according to whether the channel is present in the current transition in the timeline editor.

        """
        if self._bankset is None:
            return
        active_channels: set[str] = set()
        if self._timeline_container.cue is not None:
            for c in self._timeline_container.cue.channels:
                active_channels.add(c[0])
        for channel in self.channels:
            if channel.fader is None:
                continue
            if channel.name in active_channels:
                channel.fader.display_color = Console_pb2.lcd_color.white
            else:
                channel.fader.display_color = Console_pb2.lcd_color.black
            channel.fader.update()

    def _populate_data(self) -> None:
        """Load all channel and transition data from the model."""
        for c in self._model.channels:
            self._add_existing_channel_to_list(c, is_new_channel=False)
        if len(self._model.transitions) > 0:
            for t in self._model.transitions:
                self._add_transition(t, is_new_transition=False)
            self._transition_selected(self._model.transitions[-1])

    def _rec_pressed(self) -> None:
        """Handle the callback for the record action."""
        super()._rec_pressed()
        if self._selected_transition is not None:
            self._transition_widget_map[self._selected_transition].update_labels(self._selected_transition)

    def parent_opened(self) -> None:
        """Prompts the user to go into live preview or not upon opening of the sequence editor."""
        self._input_dialog = YesNoDialog(
            self.get_widget(), "Live Preview", "Would you like to switch to live preview now?", self._link_bankset
        )

    def _edit_channel_triggered(self) -> None:
        selected_channel_items = self._channel_list_widget.selectedItems()
        if len(selected_channel_items) == 0:
            return
        if not isinstance(selected_channel_items[0], AnnotatedListWidgetItem):
            return
        self._input_dialog = ChannelEditDialog(selected_channel_items[0], self._channel_list_widget)
        self._input_dialog.show()

    def _rename_transition_triggered(self) -> None:
        if self._selected_transition is None:
            logger.error("No transition for renaming selected.")
            return
        self._input_dialog = QInputDialog(self._parent_widget)
        self._input_dialog.setModal(True)
        self._input_dialog.setInputMode(QInputDialog.InputMode.TextInput)
        self._input_dialog.setLabelText(f"Please enter a new name for transition '{self._selected_transition.name}'.")
        self._input_dialog.setWindowTitle("Rename Transition")
        self._input_dialog.setTextValue(self._selected_transition.name)
        self._input_dialog.accepted.connect(self._transition_rename_dialog_accepted)
        self._input_dialog.show()

    def _transition_rename_dialog_accepted(self) -> None:
        if self._selected_transition is None:
            logger.error("Expected selected transition for renaming to exist.")
            return
        if not isinstance(self._input_dialog, QInputDialog):
            logger.error("Expected input dialog for renaming to exist.")
            return
        self._selected_transition.name = self._input_dialog.textValue()
        self._transition_widget_map[self._selected_transition].update_labels(self._selected_transition)
        self._input_dialog = None
