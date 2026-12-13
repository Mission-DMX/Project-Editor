"""Contains settings dialog class."""

from typing import TYPE_CHECKING

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from controller.file.user_defaults import get_user_default, set_user_default
from view.show_mode.player.external_ui_windows import update_window_count

if TYPE_CHECKING:
    from model import BoardConfiguration


class SettingsDialog(QDialog):
    """Settings dialog class.

    Class provides settings that are stored in show file.
    """

    def __init__(self, parent: QWidget | None, show: "BoardConfiguration") -> None:
        """Initialize the dialog."""
        super().__init__(parent)
        self.setMinimumHeight(300)
        self.setMinimumWidth(300)
        self.setWindowTitle("Setting: " + show.show_name)
        exit_buttons = (
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Apply
            | QDialogButtonBox.StandardButton.Cancel
        )

        self._category_tab_bar = QTabWidget(self)
        self._general_settings_tab = QWidget(self._category_tab_bar)
        general_layout = QFormLayout()
        self.show_file_tb = QLineEdit(self._general_settings_tab)
        general_layout.addRow("Show File Name: ", self.show_file_tb)
        self._stage_filename_tb = QLineEdit(self._general_settings_tab)
        self._stage_filename_tb.setToolTip("The specified stage file will be loaded when the show file is loaded.")
        general_layout.addRow("Stage Filename: ", self._stage_filename_tb)
        self.show_notes_tb = QTextEdit(self._general_settings_tab)
        general_layout.addRow("Notes: ", self.show_notes_tb)
        self._startup_tab_cbox = QComboBox(self._general_settings_tab)
        self._startup_tab_cbox.addItem("Console Mode", "console")
        self._startup_tab_cbox.addItem("Editor Mode", "editor")
        self._startup_tab_cbox.setToolTip("Which main window tab is active after the editor starts.")
        general_layout.addRow("Startup Tab", self._startup_tab_cbox)
        self._general_settings_tab.setLayout(general_layout)
        self._category_tab_bar.addTab(self._general_settings_tab, "General")

        self._play_tab = QWidget(self._category_tab_bar)
        play_layout = QFormLayout()
        self._default_main_brightness_tb = QSpinBox(self._play_tab)
        self._default_main_brightness_tb.setMinimum(0)
        self._default_main_brightness_tb.setMaximum(255)
        self._default_main_brightness_tb.setToolTip(
            "At which brightness level should the main fader be after the show file has been loaded?"
        )
        play_layout.addRow("Default Main Brightness", self._default_main_brightness_tb)
        self._remote_cli_port_cb = QCheckBox(
            "Enable remote control port (takes effect on next start)", self._play_tab
        )
        self._remote_cli_port_cb.setToolTip(
            "If enabled, the CLI remote control server binds TCP/2929 at app startup. Off by default."
        )
        play_layout.addRow("Remote Control Port", self._remote_cli_port_cb)
        self._play_tab.setLayout(play_layout)
        self._category_tab_bar.addTab(self._play_tab, "Play")

        self._editor_tab = QWidget(self._category_tab_bar)
        editor_layout = QFormLayout()
        self._brightness_mixin_enbled_cb = QCheckBox("Enable if no global dimmer", self._editor_tab)
        self._brightness_mixin_enbled_cb.setToolTip(
            "If this is checked, a fixture that is added will automatically "
            "connected to color brightness mixins, if no global dimmer is "
            "present."
        )
        self._brightness_mixin_enbled_cb.setChecked(True)
        editor_layout.addRow("Brightness Mixins", self._brightness_mixin_enbled_cb)
        self._show_ui_window_count_tb = QSpinBox(self._editor_tab)
        self._show_ui_window_count_tb.setMinimum(0)
        self._show_ui_window_count_tb.setMaximum(1024)
        editor_layout.addRow("Additional UI Window Count", self._show_ui_window_count_tb)

        self._column_count_cbox = QComboBox(self._editor_tab)
        self._column_count_cbox.addItems(["0", "8", "16"])
        self._column_count_cbox.setToolTip(
            "Must match the physically connected fish hardware "
            "(X-Touch alone = 8, X-Touch + extender = 16, headless setups = 0)."
        )
        editor_layout.addRow("General purpose fader columns per bank", self._column_count_cbox)

        self._fish_binary_path_tb = QLineEdit(self._editor_tab)
        self._fish_binary_path_tb.setToolTip(
            "Absolute path to the fish binary used by the visualizer to spawn a headless "
            "preview instance while readymode is active. Leave empty to disable the preview."
        )
        fish_path_row = QWidget(self._editor_tab)
        fish_path_row_layout = QHBoxLayout()
        fish_path_row_layout.setContentsMargins(0, 0, 0, 0)
        fish_path_row_layout.addWidget(self._fish_binary_path_tb, 1)
        browse_btn = QPushButton("Browse…", fish_path_row)
        browse_btn.clicked.connect(self._browse_for_fish_binary)
        fish_path_row_layout.addWidget(browse_btn)
        fish_path_row.setLayout(fish_path_row_layout)
        editor_layout.addRow("Headless fish binary", fish_path_row)

        self._editor_tab.setLayout(editor_layout)
        self._category_tab_bar.addTab(self._editor_tab, "Editor")

        self.button_box = QDialogButtonBox(exit_buttons)
        self._set_default_btn = QPushButton("Save as defaults for new shows")
        self._set_default_btn.setToolTip(
            "Persist the current values as user defaults applied to new show files."
        )
        self._set_default_btn.clicked.connect(self._set_all_as_default)
        self.button_box.addButton(self._set_default_btn, QDialogButtonBox.ButtonRole.ActionRole)
        self.button_box.accepted.connect(self._ok_button_pressed)
        self.button_box.rejected.connect(self._cancle_button_pressed)
        self.button_box.button(QDialogButtonBox.StandardButton.Apply).clicked.connect(self.apply)

        self.layout = QVBoxLayout()
        self.layout.addWidget(self._category_tab_bar)
        self.layout.addWidget(self.button_box)
        self.setLayout(self.layout)
        self.show_file = show
        self.setModal(True)
        self.setVisible(True)

    @property
    def show_file(self) -> "BoardConfiguration":
        """Get or set show file whose settings should be edited."""
        return self._show

    @show_file.setter
    def show_file(self, new_show: "BoardConfiguration") -> None:
        self._show = new_show
        self.show_file_tb.setText(new_show.show_name)
        self.show_notes_tb.setText(new_show.notes)
        self._stage_filename_tb.setText(new_show.ui_hints.get("associated_stage_file", ""))
        self._brightness_mixin_enbled_cb.setChecked(
            str(new_show.ui_hints.get("color-mixin-auto-add-disabled")).lower() != "true"
        )
        try:
            self._default_main_brightness_tb.setValue(int(new_show.ui_hints.get("default_main_brightness") or "255"))
        except ValueError:
            self._default_main_brightness_tb.setValue(255)
        try:
            self._show_ui_window_count_tb.setValue(int(new_show.ui_hints.get("show_ui_window_count", "0")))
        except ValueError:
            self._show_ui_window_count_tb.setValue(0)
        column_count_default = get_user_default("hardware", "general_purpose_fader_column_count", "8")
        column_count_raw = new_show.ui_hints.get("general_purpose_fader_column_count", column_count_default)
        if column_count_raw not in ("0", "8", "16"):
            column_count_raw = "8"
        self._column_count_cbox.setCurrentIndex(self._column_count_cbox.findText(column_count_raw))
        self._remote_cli_port_cb.setChecked(
            str(get_user_default("play", "remote_control_port_enabled", "false")).lower() == "true"
        )
        startup_value = get_user_default("general", "startup_tab", "console")
        if startup_value not in ("console", "editor"):
            startup_value = "console"
        self._startup_tab_cbox.setCurrentIndex(max(self._startup_tab_cbox.findData(startup_value), 0))
        self._fish_binary_path_tb.setText(get_user_default("editor", "fish_binary_path", "") or "")

    def apply(self) -> None:
        """Apply the current dialed in settings."""
        self._show.show_name = self.show_file_tb.text()
        self._show.notes = self.show_notes_tb.toPlainText()
        self._show.ui_hints["default_main_brightness"] = str(self._default_main_brightness_tb.value())
        self._show.ui_hints["color-mixin-auto-add-disabled"] = (
            "false" if self._brightness_mixin_enbled_cb.isChecked() else "true"
        )
        self._show.ui_hints["show_ui_window_count"] = str(self._show_ui_window_count_tb.value())
        self._show.ui_hints["general_purpose_fader_column_count"] = self._column_count_cbox.currentText()
        stage_filename = str(self._stage_filename_tb.text()).strip()
        if stage_filename and not stage_filename.endswith((".yaml", ".yml")):
            stage_filename += ".yaml"
        self._show.ui_hints["associated_stage_file"] = stage_filename
        set_user_default(
            "play",
            "remote_control_port_enabled",
            "true" if self._remote_cli_port_cb.isChecked() else "false",
        )
        set_user_default("general", "startup_tab", str(self._startup_tab_cbox.currentData()))
        set_user_default("editor", "fish_binary_path", self._fish_binary_path_tb.text().strip())
        update_window_count(self._show_ui_window_count_tb.value(), self._show)

    def _ok_button_pressed(self) -> None:
        self.apply()
        self.accept()

    def _cancle_button_pressed(self) -> None:
        self.reject()

    def _browse_for_fish_binary(self) -> None:
        current = self._fish_binary_path_tb.text().strip()
        path, _ = QFileDialog.getOpenFileName(
            self, "Select fish binary", current or "", "Executables (*);;All files (*)",
        )
        if path:
            self._fish_binary_path_tb.setText(path)

    def _set_all_as_default(self) -> None:
        set_user_default("play", "default_main_brightness", str(self._default_main_brightness_tb.value()))
        set_user_default(
            "editor",
            "color-mixin-auto-add-disabled",
            "false" if self._brightness_mixin_enbled_cb.isChecked() else "true",
        )
        set_user_default("editor", "show_ui_window_count", str(self._show_ui_window_count_tb.value()))
        set_user_default(
            "hardware",
            "general_purpose_fader_column_count",
            self._column_count_cbox.currentText(),
        )
        set_user_default("editor", "fish_binary_path", self._fish_binary_path_tb.text().strip())
        original = self._set_default_btn.text()
        self._set_default_btn.setText("Saved")
        QTimer.singleShot(1500, lambda: self._set_default_btn.setText(original))
