"""Compact button widget that displays a formatted time and opens a dialog on click."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QWidget

from model.filter_data.utility import format_seconds
from view.dialogs.time_input_dialog import TimeInputDialog


class TimeInputWidget(QWidget):
    """Drop-in button-style editor for a time duration in seconds.

    Exposes the ``value()`` / ``setValue()`` / ``valueChanged(float)``
    contract of :class:`JogwheelDoubleSpinBox` so it can be swapped in where
    a float seconds value is edited.
    """

    valueChanged = Signal(float)  # noqa: N815 - mirrors Qt signal naming

    def __init__(self, parent: QWidget | None = None) -> None:
        """Initialize the widget with a zero value and the default range."""
        super().__init__(parent)
        self._value: float = 0.0
        self._minimum: float = 0.0
        self._maximum: float = 100000.0

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._button = QPushButton(format_seconds(self._value))
        self._button.clicked.connect(self._on_clicked)
        layout.addWidget(self._button)

    def value(self) -> float:
        """Return the current seconds value."""
        return self._value

    def setValue(self, seconds: float) -> None:  # noqa: N802 - Qt-style API
        """Clamp ``seconds`` to the allowed range and update the display."""
        clamped = max(self._minimum, min(self._maximum, float(seconds)))
        if clamped == self._value:
            return
        self._value = clamped
        self._button.setText(format_seconds(self._value))
        self.valueChanged.emit(self._value)

    def setRange(self, minimum: float, maximum: float) -> None:  # noqa: N802 - Qt-style API
        """Set the allowed ``[minimum, maximum]`` range and re-clamp the current value."""
        self._minimum = float(minimum)
        self._maximum = float(maximum)
        if self._value < self._minimum or self._value > self._maximum:
            self.setValue(self._value)

    def _on_clicked(self) -> None:
        dialog = TimeInputDialog(self._value, self._minimum, self._maximum, self)
        if dialog.exec() == TimeInputDialog.DialogCode.Accepted:
            self.setValue(dialog.value())
