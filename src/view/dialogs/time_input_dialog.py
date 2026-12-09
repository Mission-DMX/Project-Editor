"""Touch-friendly modal dialog for editing a time duration in seconds."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from model.filter_data.utility import format_seconds
from view.utility_widgets.jogwheel_spinbox import JogwheelDoubleSpinBox

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget


_BUTTON_MIN_W = 80
_BUTTON_MIN_H = 56
_SIDE_SPACING = 24

# Columns in the stepper grid: (step_seconds, label_x1, label_x5).
# ``label_x5`` is separate so the 10 ms column reads ``50ms`` instead of
# the confusing ``5·10ms`` / ``510ms`` concatenation.
_UNIT_COLUMNS: tuple[tuple[float, str, str], ...] = (
    (3600.0, "h", "5h"),
    (60.0, "min", "5min"),
    (1.0, "s", "5s"),
    (0.01, "10ms", "50ms"),
)

# Rows above and below the label + spinbox. Positive deltas go above
# (top-down: +5X, +X), negative deltas go below (top-down: -X, -5X).
_TOP_MULTIPLIERS: tuple[float, ...] = (5.0, 1.0)
_BOTTOM_MULTIPLIERS: tuple[float, ...] = (-1.0, -5.0)


class TimeInputDialog(QDialog):
    """Modal time-duration editor sized for touchscreen use.

    The stepper grid stacks ``+5X`` / ``+X`` buttons across the top, the
    formatted-time label and raw-seconds :class:`JogwheelDoubleSpinBox` in
    the middle, and ``-X`` / ``-5X`` buttons across the bottom. Four
    columns cover hours, minutes, seconds and 10 ms. ``OK`` and ``Cancel``
    are centered vertically on the right.
    """

    def __init__(
        self,
        initial_seconds: float,
        minimum: float = 0.0,
        maximum: float = 100000.0,
        parent: QWidget | None = None,
    ) -> None:
        """Initialize the dialog with the starting value and allowed range."""
        super().__init__(parent)
        self.setWindowTitle("Edit time")

        self._minimum = float(minimum)
        self._maximum = float(maximum)
        start = max(self._minimum, min(self._maximum, float(initial_seconds)))

        root = QHBoxLayout(self)
        root.addLayout(self._build_stepper(start), stretch=1)
        root.addSpacing(_SIDE_SPACING)
        root.addLayout(self._build_ok_cancel(), stretch=0)

    def _build_stepper(self, start: float) -> QGridLayout:
        grid = QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        n_cols = len(_UNIT_COLUMNS)

        for row, multiplier in enumerate(_TOP_MULTIPLIERS):
            self._add_step_row(grid, row, multiplier)

        center_row = len(_TOP_MULTIPLIERS)
        self._label = QLabel(format_seconds(start))
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        font = self._label.font()
        font.setPointSize(max(font.pointSize() * 2, 20))
        self._label.setFont(font)
        grid.addWidget(self._label, center_row, 0, 1, n_cols)

        self._spin = JogwheelDoubleSpinBox()
        self._spin.setRange(self._minimum, self._maximum)
        self._spin.setDecimals(3)
        self._spin.setSingleStep(0.01)
        self._spin.setSuffix(" s")
        self._spin.setMinimumHeight(_BUTTON_MIN_H)
        self._spin.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._spin.setValue(start)
        self._spin.valueChanged.connect(self._on_value_changed)
        grid.addWidget(self._spin, center_row + 1, 0, 1, n_cols)

        bottom_offset = center_row + 2
        for row_idx, multiplier in enumerate(_BOTTOM_MULTIPLIERS):
            self._add_step_row(grid, bottom_offset + row_idx, multiplier)

        return grid

    def _add_step_row(self, grid: QGridLayout, row: int, multiplier: float) -> None:
        sign = "+" if multiplier > 0 else "-"
        magnitude = int(abs(multiplier))
        for col, (step, label_x1, label_x5) in enumerate(_UNIT_COLUMNS):
            label = label_x1 if magnitude == 1 else label_x5
            btn = QPushButton(f"{sign}{label}")
            btn.setMinimumSize(_BUTTON_MIN_W, _BUTTON_MIN_H)
            delta = step * multiplier
            btn.clicked.connect(lambda _checked=False, d=delta: self._apply_delta(d))
            grid.addWidget(btn, row, col)

    def _build_ok_cancel(self) -> QVBoxLayout:
        side = QVBoxLayout()
        side.addStretch(1)
        self._ok_button = QPushButton("OK")
        self._ok_button.setMinimumSize(_BUTTON_MIN_W, _BUTTON_MIN_H)
        self._ok_button.setDefault(True)
        self._ok_button.clicked.connect(self.accept)
        self._cancel_button = QPushButton("Cancel")
        self._cancel_button.setMinimumSize(_BUTTON_MIN_W, _BUTTON_MIN_H)
        self._cancel_button.clicked.connect(self.reject)
        side.addWidget(self._ok_button)
        side.addWidget(self._cancel_button)
        side.addStretch(1)
        return side

    def _apply_delta(self, delta_seconds: float) -> None:
        target = self._spin.value() + delta_seconds
        target = max(self._minimum, min(self._maximum, target))
        self._spin.setValue(target)

    def _on_value_changed(self, new_value: float) -> None:
        self._label.setText(format_seconds(new_value))

    def value(self) -> float:
        """Return the currently dialed seconds value."""
        return float(self._spin.value())
