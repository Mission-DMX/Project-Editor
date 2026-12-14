"""ABC widget for filters supporting live preview.

ExternalChannelDefinition -- POD describing a preview channel.
PreviewEditWidget -- The editor base class.
"""

from abc import ABC, abstractmethod
from logging import getLogger
from typing import TYPE_CHECKING, override

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QIcon
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from controller.file.transmitting_to_fish import transmit_to_fish
from model import Broadcaster, DataType, Filter
from model.control_desk import BankSet, ColorDeskColumn, DeskColumn, RawDeskColumn
from model.media_assets.image import AbstractImageAsset
from model.media_assets.media_type import MediaType
from model.virtual_filters.cue_vfilter import PreviewFilter
from view.show_mode.editor.node_editor_widgets.cue_editor.gen_keyframes_from_image import generate_keyframes_from_image
from view.show_mode.editor.node_editor_widgets.cue_editor.timeline_editor import TimelineContainer
from view.show_mode.editor.node_editor_widgets.node_editor_widget import NodeEditorFilterConfigWidget
from view.utility_widgets.asset_selection_widget import AssetSelectionWidget

logger = getLogger(__name__)

if TYPE_CHECKING:
    from view.show_mode.editor.nodes import FilterNode


class ExternalChannelDefinition:
    """In case we're in preview mode we need to instantiate filters for the preview based on this information.

    As I didn't want to write a tuple of the channel name, its type as well as fader source, this class provides them
    in a named fashion.
    """

    def __init__(self, data_type: DataType, name: str, associated_fader: DeskColumn, bank_set: BankSet) -> None:
        """Initialize the pod.

        Args:
            data_type: The data type of the channel.
            name: The name of the channel.
            associated_fader: The fader source of the channel.
            bank_set: The bank set of the channel.

        """
        self.data_type = data_type
        self.name = name
        self.fader = associated_fader
        self.bankset = bank_set
        self.enabled = True


class PreviewEditWidget(NodeEditorFilterConfigWidget, ABC):
    """Shared ABC for widgets providing live WYSIWYG editing."""

    def __init__(self, f: Filter | None = None) -> None:
        """Initialize the preview edit widget.

        The filter needs to be virtual and support live previews.
        see also model.virtual_filters.cue_vfilter.PreviewFilter
        """
        super().__init__()
        self._broadcaster: Broadcaster = Broadcaster()
        self._broadcaster_signals_connected = False
        self._bankset: BankSet = None
        self.bs_to_channel_mapping: dict[str, DeskColumn] = {}

        self._timeline_container = TimelineContainer(None)
        self._timeline_container.setEnabled(False)
        self._timeline_container.transition_type = "lin"
        self._jw_zoom_mode = False
        self._gui_rec_action = QAction("Record keyframe")
        self._gui_rec_action.setStatusTip("Insert a Keyframe at the current cursor position")
        self._gui_rec_action.setIcon(QIcon.fromTheme("media-record"))
        self._gui_rec_action.setEnabled(False)
        self._gui_rec_action.triggered.connect(self._rec_pressed)

        self._record_from_image_action = QAction("Record from image")
        self._record_from_image_action.setStatusTip("Insert Keyframes at the current cursor position from image.")
        self._record_from_image_action.setEnabled(False)
        self._record_from_image_action.triggered.connect(self._rec_from_image_pressed)

        self._zoom_label: QLabel | None = QLabel()
        self.zoom_panel = QWidget()
        zoom_panel_layout = QHBoxLayout()
        self.zoom_panel.setLayout(zoom_panel_layout)
        zoom_panel_layout.addWidget(self._zoom_label)
        increase_zoom_button = QPushButton("+", self.zoom_panel)
        increase_zoom_button.pressed.connect(self.increase_zoom)
        zoom_panel_layout.addWidget(increase_zoom_button)
        decrease_zoom_button = QPushButton("-", self.zoom_panel)
        decrease_zoom_button.pressed.connect(self.decrease_zoom)
        zoom_panel_layout.addWidget(decrease_zoom_button)
        self.transition_type_select_widget = QComboBox()
        self.transition_type_select_widget.addItems(["lin", "edg", "sig", "e_i", "e_o"])
        self.transition_type_select_widget.currentTextChanged.connect(self._transition_type_changed)

        self._filter_instance: PreviewFilter | None = f if isinstance(f, PreviewFilter) else None
        if self._filter_instance:
            self._filter_instance.associated_editor_widget = self
        else:
            logger.error("Preview editor widget received invalid filter: %s.", f)
        self._set_zoom_label_text()

    @abstractmethod
    def get_channel_list(self) -> list[ExternalChannelDefinition]:
        """Return the list of exposed channels.

        Implementation Required.
        It may return a mutable list as it will be copied anyway.

        Returns: A list of ExternalChannelDefinition objects

        """
        raise NotImplementedError

    @property
    def channels(self) -> list[ExternalChannelDefinition]:
        """Get a list of channels associated with the filter."""
        return self.get_channel_list().copy()

    def connect_to_broadcaster(self) -> None:
        """Register callbacks for the media section of the x-touch."""
        # TODO use FF and FB buttons to jump between key frames, accepting their value as the current preset.
        self._broadcaster.desk_media_rec_pressed.connect(self._rec_pressed)
        self._broadcaster.jogwheel_rotated_right.connect(self.jg_right)
        self._broadcaster.jogwheel_rotated_left.connect(self.jg_left)
        self._broadcaster.desk_media_scrub_pressed.connect(self.scrub_pressed)
        self._broadcaster.desk_media_scrub_released.connect(self.scrub_released)
        self._broadcaster_signals_connected = True

    def _link_bankset(self) -> None:
        """Assemble and activate the bank set used for live preview."""
        if not self._broadcaster_signals_connected:
            self.connect_to_broadcaster()
        if self._bankset is not None:
            self._bankset.unlink()
            BankSet.push_messages_now()
        self._bankset = BankSet(gui_controlled=True)
        self._bankset.description = (
            f"Live Editor BS for {self._filter_instance.filter_id if self._filter_instance is not None else ''}"
        )
        self._bankset.link()
        self._bankset.activate()

        self._timeline_container.bankset = self._bankset
        for c in self._get_model_channels():
            self.link_column_to_channel(c[0], c[1], True)
        self._bankset.update()
        BankSet.push_messages_now()
        if self._filter_instance:
            self._filter_instance.in_preview_mode = True
            transmit_to_fish(self._filter_instance.scene.board_configuration, False)
            # TODO switch to scene of filter if different scene

    def disconnect_from_broadcaster(self) -> None:
        """Remove the x-touch media callbacks."""
        self._broadcaster.desk_media_rec_pressed.disconnect(self._rec_pressed)
        self._broadcaster.jogwheel_rotated_right.disconnect(self.jg_right)
        self._broadcaster.jogwheel_rotated_left.disconnect(self.jg_left)
        self._broadcaster.desk_media_scrub_pressed.disconnect(self.scrub_pressed)
        self._broadcaster.desk_media_scrub_released.disconnect(self.scrub_released)
        self._broadcaster_signals_connected = False

    def _rec_pressed(self) -> None:
        """Record a keyframe."""
        self._timeline_container.record_pressed()

    def _get_model_channels(self) -> list[tuple[str, DataType]]:
        """Provide the channels from the timeline widget model."""
        cue = self._timeline_container.cue
        if cue is None:
            return []
        return cue.channels

    def jg_right(self) -> None:
        """Handle jog wheel right event.

        Move the cursor right or increase the zoom.
        """
        if self._jw_zoom_mode:
            self._timeline_container.increase_zoom(1.25)
            self._set_zoom_label_text()
        else:
            self._timeline_container.move_cursor_right()

    def jg_left(self) -> None:
        """Handle jog wheel left event.

        Move the cursor left or decrease the zoom.
        """
        if self._jw_zoom_mode:
            self._timeline_container.decrease_zoom(1.25)
            self._set_zoom_label_text()
        else:
            self._timeline_container.move_cursor_left()

    def scrub_pressed(self) -> None:
        """Activate alternative use of the jog wheel.

        (Switches between cursor moving and zoom manipulation.)
        """
        self._jw_zoom_mode = True

    def scrub_released(self) -> None:
        """Deactivate alternative jog wheel mode."""
        self._jw_zoom_mode = False

    def _set_zoom_label_text(self) -> None:
        """Update the zoom label text."""
        self._zoom_label.setText(self._timeline_container.format_zoom())

    def increase_zoom(self) -> None:
        """Increase the zoom level."""
        self._timeline_container.increase_zoom()
        self._set_zoom_label_text()

    def decrease_zoom(self) -> None:
        """Decrease the zoom level."""
        self._timeline_container.decrease_zoom()
        self._set_zoom_label_text()

    def _transition_type_changed(self, text: str) -> None:
        """Handle user selecting a different transition type."""
        self._timeline_container.transition_type = text

    def set_editing_enabled(self, new_state: bool) -> None:
        """Set or reset editing capability."""
        self._timeline_container.setEnabled(new_state)
        self._gui_rec_action.setEnabled(new_state)
        self._record_from_image_action.setEnabled(new_state)

    def link_column_to_channel(self, channel_name: str, channel_type: DataType, is_part_of_mass_update: bool) -> None:
        """Link a bank set column to a channel in the model.

        Args:
            channel_name: The name of the channel to link.
            channel_type: The type of the channel to link.
            is_part_of_mass_update: If True, no immediate update of the bank set is triggered.
                The user is responsible for triggering it afterward. This improves performance.

        """
        if not self._bankset:
            return
        c = ColorDeskColumn() if channel_type == DataType.DT_COLOR else RawDeskColumn()
        c.display_name = channel_name
        max_columns = (
            self._filter_instance.scene.board_configuration.general_purpose_fader_column_count
            if self._filter_instance is not None
            else 8
        )
        if max_columns <= 0:
            return
        self._bankset.add_column_to_next_bank(c, max_columns_per_bank=max_columns)
        self.bs_to_channel_mapping[channel_name] = c
        if not is_part_of_mass_update:
            self._bankset.update()

    def _update_terminals(self, filter_node: "FilterNode") -> None:
        """Update filter terminals based on current channels."""
        if self._filter_instance is None:
            return
        required_channels: set[tuple[str, DataType]] = set()
        existing_channels: set[tuple[str, DataType]] = set()
        for c in self.channels:
            required_channels.add((c.name, c.data_type))
        for t in filter_node.outputs():
            existing_channels.add((t, self._filter_instance.out_data_types.get(t)))
        for name, _ in existing_channels - required_channels:
            self._filter_instance.out_data_types.pop(name)
            filter_node.removeTerminal(name)
        for name, dtype in required_channels - existing_channels:
            filter_node.addOutput(name=name)
            self._filter_instance.out_data_types[name] = dtype

    def parent_closed(self, filter_node: "FilterNode") -> None:
        """Update the filter after the parent was closed."""
        self._timeline_container.clear_display()
        self._update_terminals(filter_node)
        if self._bankset:
            self._bankset.unlink()
            BankSet.push_messages_now()
        show_reset_required = False
        if self._broadcaster and self._broadcaster_signals_connected:
            self.disconnect_from_broadcaster()
            show_reset_required = True
        if self._filter_instance:
            self._filter_instance.in_preview_mode = False
            if show_reset_required:
                transmit_to_fish(self._filter_instance.scene.board_configuration, False)
                # TODO switch to scene of filter
        super().parent_closed(filter_node)

    def _rec_from_image_pressed(self) -> None:
        if self._filter_instance is None:
            logger.warning("Cannot record keyframes from an image without a filter instance.")
            return
        if self._timeline_container.cue is None:
            logger.warning("Cannot record keyframes from an image without a loaded cue.")
            return
        self._show_dialog(
            _AddKFFromImageDialog(
                self._timeline_container, self.transition_type_select_widget.currentText(), self._filter_instance
            )
        )

    def _show_dialog(self, dialog: QDialog) -> None:
        """Show the given dialog and delete it once it has been closed.

        Args:
            dialog: the dialog to show

        """
        dialog.finished.connect(dialog.deleteLater)
        dialog.show()


class _AddKFFromImageDialog(QDialog):
    """Dialog to set up key frames from selected image."""

    def __init__(
        self, timeline_container: TimelineContainer, transition_method: str, filter_instance: PreviewFilter
    ) -> None:
        """Initialize the dialog used to add key frames from an image asset."""
        super().__init__(timeline_container)
        self._timeline_container = timeline_container
        self._transition_type = transition_method
        self._message_box: QMessageBox | None = None
        self._filter_instance = filter_instance
        self._ui_hint_key = f"kf-from-image-settings:{filter_instance.filter_id}"

        self.setModal(True)
        self.setWindowTitle("Add Key Frames From Image")
        self.setMinimumSize(600, 800)

        layout = QVBoxLayout()
        self._image_selection = AssetSelectionWidget(allowed_types=[MediaType.IMAGE], multiselection_allowed=False)
        self._image_selection.setFixedHeight(600)
        layout.addWidget(self._image_selection)
        layout.addStretch()
        radio_button_layout = QHBoxLayout()
        self._columns_first_rb = QRadioButton("Columns First")
        self._columns_first_rb.setChecked(True)
        radio_button_layout.addWidget(self._columns_first_rb)
        self._rows_first_rb = QRadioButton("Rows first")
        radio_button_layout.addWidget(self._rows_first_rb)
        radio_button_layout.addStretch()
        layout.addLayout(radio_button_layout)

        self._break_point_sb = QSpinBox()
        self._break_point_sb.setRange(0, 65535)
        self._break_point_sb.setValue(0)
        self._break_point_sb.setSingleStep(1)
        self._break_point_sb.setToolTip(
            "After this many pixels, the cursor should break. Leave this at 0 in order to "
            "use the image width or height (depending on columns or rows first)."
        )
        layout.addWidget(self._break_point_sb)

        button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, Qt.Orientation.Horizontal, self
        )
        button_box.accepted.connect(self.accept)
        button_box.rejected.connect(self.reject)
        layout.addWidget(button_box)
        self.setLayout(layout)

        stored_settings = filter_instance.scene.board_configuration.ui_hints.get(self._ui_hint_key)
        if stored_settings:
            try:
                columns_first, break_point = stored_settings.split(";")
                columns_first = columns_first.lower() == "true"
                self._columns_first_rb.setChecked(columns_first)
                self._rows_first_rb.setChecked(not columns_first)
                self._break_point_sb.setValue(int(break_point))
            except ValueError:
                logger.warning("Ignoring malformed key frame from image settings: %r", stored_settings)

    @override
    def accept(self) -> None:
        try:
            selection = self._image_selection.selected_asset
            if len(selection) == 0:
                self._message_box = QMessageBox(
                    QMessageBox.Icon.Information,
                    "Select Image First",
                    "Please select an image first.",
                    parent=self,
                )
                self._message_box.setModal(True)
                self._message_box.show()
                return
            asset = selection[0]
            if not isinstance(asset, AbstractImageAsset):
                logger.warning("Cannot generate keyframes from a non image asset: %s", type(asset).__name__)
                return
            cue = self._timeline_container.cue
            if cue is None:
                self._message_box = QMessageBox(
                    QMessageBox.Icon.Warning,
                    "No Cue Loaded",
                    "There is no cue loaded to insert the key frames into.",
                    parent=self,
                )
                self._message_box.setModal(True)
                self._message_box.show()
                return
            cursor_position = self._timeline_container.cursor_position
            generate_keyframes_from_image(
                asset,
                self._columns_first_rb.isChecked(),
                cursor_position,
                self._break_point_sb.value(),
                [self._transition_type] * len(cue.channels),
                cue,
            )
            self._timeline_container.update_cue_display()
            self._timeline_container.cursor_position = cursor_position
            settings = f"{str(self._columns_first_rb.isChecked()).lower()};{self._break_point_sb.value()}"
            self._filter_instance.scene.board_configuration.ui_hints[self._ui_hint_key] = settings
            super().accept()
        except ValueError as e:
            self._message_box = QMessageBox(QMessageBox.Icon.Warning, "KeyFrame generation failed", str(e), parent=self)
            self._message_box.setModal(True)
            self._message_box.show()
        except NotImplementedError as e:
            self._message_box = QMessageBox(
                QMessageBox.Icon.Critical, "KeyFrame generation failed", str(e), parent=self
            )
            self._message_box.setModal(True)
            self._message_box.show()
