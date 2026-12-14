"""Definition of a single logging item in logging Widget."""
from PySide6 import QtCore, QtWidgets
from PySide6.QtWidgets import QTreeWidget, QTreeWidgetItem

from src.view.dialogs.fish_exception_dialog import FishExceptionsDialog, error_dict

from .search import Operation, Search


class LoggingItemWidget(QtWidgets.QTreeWidgetItem):
    """Widget of a single logging item."""

    def __init__(self, parent: QTreeWidget, message: dict, level: str, visible: bool,
                 visible_change: QtCore.Signal(str, bool)) -> None:
        """Populate the tree item from ``message`` and wire visibility to ``visible_change``."""
        super().__init__(parent)
        visible_change.connect(self._level_visible_change)
        self._content: dict = message
        self.setText(0, level)
        self._level = level
        self._possible_visible = visible
        self.setHidden(not visible)
        self.setText(1, message["message"].split("\n")[0])
        for key, value in message.items():
            self.addChild(QTreeWidgetItem([key, str(value)]))

        message_text = message["message"]
        self._fish_dialog: FishExceptionsDialog | None = None
        for key in error_dict:
            if key in message_text:
                # Fish embeds "Reason:" inside per-scene E003/E004 lines, so a naive
                # ``split("Reason: ")`` strips SCENE_ID: into one half and TYPE: markers
                # into the other, which breaks diagnostics parsing. Hand the whole
                # post-"Logs:\n" content through as ``raw_log`` and let the dialog's
                # parser extract per-filter errors.
                raw_log = message_text.split("Logs:\n", 1)[1]
                self._fish_dialog = FishExceptionsDialog(raw_log, "", "")
                self._fish_dialog.open()
                break

    def _level_visible_change(self, level: tuple[str, bool]) -> None:
        """Change the visibility of a logging item by level."""
        if self._level == level[0]:
            self._possible_visible = level[1]
            if not self._possible_visible:
                self.setHidden(True)
            else:
                self.setHidden(False)  # TODO eigentlich search

    def search(self, search: list[Search]) -> None:
        """Hide all not feasible items."""
        visible = self._possible_visible
        if visible:
            for entry in search:
                match entry.operation:
                    case Operation.IS:
                        if not (
                                entry.items[0] in self._content and entry.items[1] in self._content[entry.items[0]]
                        ):
                            visible = False
        self.setHidden(not visible)
