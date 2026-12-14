"""Dialogs to display fish exceptions."""
from typing import ClassVar, override

from PySide6 import QtGui, QtWidgets
from PySide6.QtCore import Qt
from PySide6.QtGui import QMouseEvent

from model.broadcaster import Broadcaster
from view.dialogs.fish_error_parser import ParsedFishError, parse_fish_log

error_dict: dict[str, str] = {
    "E001": "Fish Error: Filter not implemented in Allocation",
    "E002": "Fish Error: Filter not implemented in Construction",
    "E003": "Fish Error: Filter configuration exception",
    "E004": "Fish Error: Filter scheduling exception",
    "E005": "Fish Error: Cyclic or broken dependency while scheduling",
    "E006": "Fish Error: Unknown requested output channel",
}


class FishExceptionsDialog(QtWidgets.QDialog):
    """Dialog to display fish exceptions with decoded diagnostics."""

    _open_dialogs: ClassVar[list[QtWidgets.QDialog]] = []

    def __init__(self, log: str, reason: str, cause: str) -> None:
        """Build the dialog from the fish ``log`` and optional ``reason``/``cause`` text."""
        super().__init__()
        self.setWindowTitle("Fish Error")
        self.setMinimumSize(800, 600)

        self._parsed: list[ParsedFishError] = parse_fish_log(log)

        root = QtWidgets.QVBoxLayout(self)

        splitter = QtWidgets.QSplitter(Qt.Orientation.Horizontal)

        self._log_view = QtWidgets.QPlainTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setPlainText(log)
        splitter.addWidget(self._log_view)

        self._diagnostics = self._build_diagnostics_panel()
        splitter.addWidget(self._diagnostics)
        splitter.setStretchFactor(0, 2)
        splitter.setStretchFactor(1, 1)

        if not self._parsed:
            self._diagnostics.hide()

        root.addWidget(splitter, 1)

        if reason:
            reason_box = QtWidgets.QGroupBox("Reason")
            reason_layout = QtWidgets.QVBoxLayout(reason_box)
            reason_layout.addWidget(HoverTextBrowser(reason))
            root.addWidget(reason_box)

        if cause:
            cause_box = QtWidgets.QGroupBox("Possible causes")
            cause_layout = QtWidgets.QVBoxLayout(cause_box)
            cause_layout.addWidget(HoverTextBrowser(cause))
            root.addWidget(cause_box)

    def _build_diagnostics_panel(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(panel)

        layout.addWidget(QtWidgets.QLabel("Decoded diagnostics"))

        self._error_list = QtWidgets.QListWidget()
        for err in self._parsed:
            scene_part = f"scene {err.scene_id}" if err.scene_id is not None else "scene ?"
            item = QtWidgets.QListWidgetItem(f"[{scene_part}] [{err.type_name}] {err.filter_id}")
            item.setData(Qt.ItemDataRole.UserRole, err)
            self._error_list.addItem(item)
        self._error_list.currentItemChanged.connect(self._on_selection_changed)
        layout.addWidget(self._error_list, 1)

        self._details = QtWidgets.QPlainTextEdit()
        self._details.setReadOnly(True)
        layout.addWidget(self._details, 1)

        self._goto_button = QtWidgets.QPushButton("Go to Filter")
        self._goto_button.setEnabled(False)
        self._goto_button.clicked.connect(self._on_goto_clicked)
        layout.addWidget(self._goto_button)

        if self._parsed:
            self._error_list.setCurrentRow(0)
        return panel

    def _on_selection_changed(
        self,
        current: QtWidgets.QListWidgetItem | None,
        _previous: QtWidgets.QListWidgetItem | None,
    ) -> None:
        if current is None:
            self._details.setPlainText("")
            self._goto_button.setEnabled(False)
            return
        err: ParsedFishError = current.data(Qt.ItemDataRole.UserRole)
        scene_part = str(err.scene_id) if err.scene_id is not None else "(unknown)"
        self._details.setPlainText(
            f"Scene ID: {scene_part}\n"
            f"Type:     {err.type_name} ({err.type_code})\n"
            f"Filter:   {err.filter_id}\n"
            f"\n"
            f"Reason:\n{err.reason}"
        )
        self._goto_button.setEnabled(err.scene_id is not None)

    def _on_goto_clicked(self) -> None:
        current = self._error_list.currentItem()
        if current is None:
            return
        err: ParsedFishError = current.data(Qt.ItemDataRole.UserRole)
        if err.scene_id is None:
            return
        Broadcaster().navigate_to_filter_in_editor.emit(err.scene_id, err.filter_id)
        self.accept()

    @override
    def open(self) -> None:
        """Open the dialog and keep a reference alive until it finishes."""
        self._open_dialogs.append(self)
        self.finished.connect(lambda: self._open_dialogs.remove(self))
        super().open()


class HoverTextBrowser(QtWidgets.QTextBrowser):
    """Text browser that shows a tooltip when hovering over error codes."""

    def __init__(self, text: str) -> None:
        """Initialise the browser with ``text`` and highlight known error codes."""
        super().__init__()
        self.setMouseTracking(True)
        self.setHtml("<p>" + text + "</p>")
        self.highlight_words()

    def highlight_words(self) -> None:
        """Underline and recolour occurrences of known error codes in the document."""
        cursor = self.textCursor()
        document_text = self.toPlainText()

        for word in error_dict:
            start_pos = 0
            while True:
                start_pos = document_text.find(word, start_pos)
                if start_pos == -1:
                    break
                cursor.setPosition(start_pos)
                cursor.movePosition(
                    QtGui.QTextCursor.MoveOperation.Right, QtGui.QTextCursor.MoveMode.KeepAnchor, len(word),
                )
                text_format = QtGui.QTextCharFormat()
                text_format.setForeground(QtGui.QColor("blue"))
                text_format.setFontUnderline(True)
                cursor.setCharFormat(text_format)
                start_pos += len(word)

    @override
    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        cursor = self.cursorForPosition(event.pos())
        cursor.select(QtGui.QTextCursor.SelectionType.WordUnderCursor)
        hovered_text = cursor.selectedText()

        if hovered_text in error_dict:
            QtWidgets.QToolTip.showText(event.globalPosition().toPoint(), error_dict[hovered_text], self)
        else:
            QtWidgets.QToolTip.hideText()

        super().mouseMoveEvent(event)
