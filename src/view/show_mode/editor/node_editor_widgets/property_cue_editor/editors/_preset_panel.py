"""Preset selection + hint-value form shared by property editors."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QWidget,
)

from model.color_hsi import ColorHSI
from model.virtual_filters.property_cues.presets.evaluator import evaluate_warnings
from model.virtual_filters.property_cues.presets.loader import load_preset_library
from model.virtual_filters.property_cues.presets.model import PresetHintType
from view.show_mode.show_ui_widgets.debug_viz_widgets import ColorLabel
from view.utility_widgets.jogwheel_spinbox import JogwheelDoubleSpinBox, JogwheelSpinBox
from view.utility_widgets.time_input_widget import TimeInputWidget

if TYPE_CHECKING:
    from model.virtual_filters.property_cues.presets.model import EffectPreset, PresetHintSpec


class _ColorHintWidget(QWidget):
    """Colour swatch + pick button backing a ``PresetHintType.COLOR`` hint.

    Pairs the shared :class:`ColorLabel` swatch with a :class:`QColorDialog`,
    matching the pattern used by ``ColorParameter``, ``ConstantUpdateDialog``
    and ``ColorToColorwheelAdapterSetupWidget``. Exposes the authored colour
    as the ``"h,s,i"`` string the preset evaluator expects.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        self._color_label = ColorLabel()
        self._color_label.setFixedSize(16, 16)
        self._pick_button = QPushButton("Pick colour...")
        row.addWidget(self._color_label)
        row.addWidget(self._pick_button)
        self.setLayout(row)
        self._dialog: QColorDialog | None = None
        self._pick_button.clicked.connect(self._on_pick)

    def value(self) -> str:
        return self._color_label.get_color().format_for_filter()

    def set_value(self, text: str) -> None:
        try:
            self._color_label.set_color(ColorHSI.from_filter_str(str(text), strict=True))
        except (TypeError, ValueError):
            return

    def _on_pick(self) -> None:
        if self._dialog is None:
            self._dialog = QColorDialog(self)
            self._dialog.accepted.connect(self._on_color_accepted)
        self._dialog.setCurrentColor(self._color_label.get_color().to_qt_color())
        self._dialog.setModal(True)
        self._dialog.show()

    def _on_color_accepted(self) -> None:
        if self._dialog is None:
            return
        self._color_label.set_color(ColorHSI.from_qt_color(self._dialog.currentColor()))


class PresetPanel(QGroupBox):
    """Dropdown of presets whose ``applies_for`` matches, plus a hint-value form."""

    def __init__(
        self,
        property_id: str,
        parent: QWidget | None = None,
        library: dict[str, EffectPreset] | None = None,
    ) -> None:
        super().__init__("Preset", parent)
        self._property_id = property_id
        self._library: dict[str, EffectPreset] = library if library is not None else self._load_safe_library()
        self._filtered: list[EffectPreset] = [
            p for p in self._library.values() if p.applies_for == property_id
        ]
        layout = QFormLayout()
        self._combo = QComboBox()
        self._combo.addItem("", None)
        for preset in self._filtered:
            self._combo.addItem(preset.name, preset)
        self._combo.currentIndexChanged.connect(self._rebuild_hints)
        layout.addRow("Preset", self._combo)
        self._hints_container = QWidget()
        self._hints_layout = QFormLayout()
        self._hints_container.setLayout(self._hints_layout)
        self._hint_widgets: dict[str, QWidget] = {}
        layout.addRow(self._hints_container)
        # Operator-facing preset warnings rendered from each preset's
        # ``warnings[]`` block (Jinja ``when`` + ``message``). Hidden when
        # no warning is active. Updated whenever the selection, hint values
        # or editor context (step duration, child count) change.
        self._warning = QLabel()
        self._warning.setWordWrap(True)
        self._warning.setStyleSheet("color: #d04040; font-weight: bold;")
        self._warning.setVisible(False)
        layout.addRow(self._warning)
        self._step_duration_seconds: float = 0.0
        self._child_count: int = 0
        self.setLayout(layout)

    @staticmethod
    def _load_safe_library() -> dict[str, EffectPreset]:
        try:
            return load_preset_library()
        except Exception:
            return {}

    def set_library(self, library: dict[str, EffectPreset]) -> None:
        self._library = library
        self._filtered = [p for p in self._library.values() if p.applies_for == self._property_id]
        self._combo.blockSignals(True)
        self._combo.clear()
        self._combo.addItem("", None)
        for preset in self._filtered:
            self._combo.addItem(preset.name, preset)
        self._combo.blockSignals(False)
        self._rebuild_hints()

    def _rebuild_hints(self) -> None:
        while self._hints_layout.rowCount():
            self._hints_layout.removeRow(0)
        self._hint_widgets = {}
        preset = self._combo.currentData()
        if preset is None:
            self._refresh_warning()
            return
        for hint in preset.hints:
            widget = self._build_hint_widget(hint)
            self._hint_widgets[hint.id] = widget
            self._hints_layout.addRow(hint.id, widget)
            # Any hint value that feeds a Jinja warning expression could flip
            # a warning on or off; wire each widget's change signal so the
            # label refreshes as the user dials values in.
            if isinstance(widget, (JogwheelDoubleSpinBox, JogwheelSpinBox, TimeInputWidget)):
                widget.valueChanged.connect(self._refresh_warning)
            elif isinstance(widget, QLineEdit):
                widget.textChanged.connect(self._refresh_warning)
        self._refresh_warning()

    def set_context(self, step_duration_seconds: float, child_count: int) -> None:
        """Inform the warning check about the current step and selection.

        Called by the hosting property editor whenever a different step or
        fixture node is loaded so the Jinja ``warnings[]`` block in the
        currently-selected preset re-evaluates against the right step
        duration and child count.
        """
        self._step_duration_seconds = max(0.0, float(step_duration_seconds))
        self._child_count = max(0, int(child_count))
        self._refresh_warning()

    def _refresh_warning(self) -> None:
        preset = self._combo.currentData()
        # ``step_duration_seconds == 0.0`` means the host hasn't called
        # ``set_context`` yet (new PresetPanel before a step is loaded, or a
        # recently-cleared selection). Suppressing warnings here avoids a
        # false positive on initial render: without this guard every preset
        # whose ``when`` references ``step_duration_seconds`` -- i.e. the
        # usual "preset longer than step" check -- would fire the moment the
        # user opens the preset dropdown.
        if (
            preset is None
            or not preset.warnings
            or self._step_duration_seconds <= 0.0
        ):
            self._warning.setVisible(False)
            return
        try:
            messages = evaluate_warnings(
                preset, self.hint_values(),
                self._step_duration_seconds, self._child_count,
            )
        except (TypeError, ValueError):
            self._warning.setVisible(False)
            return
        if not messages:
            self._warning.setVisible(False)
            return
        self._warning.setText("\n".join(messages))
        self._warning.setVisible(True)

    def _build_hint_widget(self, hint: PresetHintSpec) -> QWidget:
        if hint.type is PresetHintType.FLOAT:
            w = JogwheelDoubleSpinBox()
            w.setDecimals(4)
            lo = hint.minimum if hint.minimum is not None else -1_000_000.0
            hi = hint.maximum if hint.maximum is not None else 1_000_000.0
            w.setRange(lo, hi)
            if hint.minimum is not None and hint.maximum is not None:
                rng = float(hint.maximum) - float(hint.minimum)
                if 0.0 < rng <= 10.0:
                    w.setSingleStep(rng / 100.0)
            try:
                w.setValue(float(hint.default))
            except (TypeError, ValueError):
                pass
            return w
        if hint.type is PresetHintType.INT:
            w2 = JogwheelSpinBox()
            lo_i = int(hint.minimum) if hint.minimum is not None else -1_000_000
            hi_i = int(hint.maximum) if hint.maximum is not None else 1_000_000
            w2.setRange(lo_i, hi_i)
            try:
                w2.setValue(int(hint.default))
            except (TypeError, ValueError):
                pass
            return w2
        if hint.type is PresetHintType.COLOR:
            w3 = _ColorHintWidget()
            w3.set_value(str(hint.default))
            return w3
        if hint.type is PresetHintType.TIME:
            w4 = TimeInputWidget()
            lo_t = float(hint.minimum) if hint.minimum is not None else 0.0
            hi_t = float(hint.maximum) if hint.maximum is not None else 100000.0
            w4.setRange(lo_t, hi_t)
            try:
                w4.setValue(float(hint.default))
            except (TypeError, ValueError):
                pass
            return w4
        line = QLineEdit()
        line.setText(str(hint.default))
        return line

    def selected_preset_name(self) -> str | None:
        preset = self._combo.currentData()
        return preset.name if preset is not None else None

    def hint_values(self) -> dict[str, Any]:
        preset = self._combo.currentData()
        if preset is None:
            return {}
        out: dict[str, Any] = {}
        for hint in preset.hints:
            widget = self._hint_widgets.get(hint.id)
            if widget is None:
                continue
            if isinstance(widget, (JogwheelDoubleSpinBox, JogwheelSpinBox, _ColorHintWidget, TimeInputWidget)):
                out[hint.id] = widget.value()
            elif isinstance(widget, QLineEdit):
                out[hint.id] = widget.text()
        return out

    def set_selected_preset(self, name: str, hint_values: dict[str, Any] | None = None) -> None:
        """Restore the saved preset selection AND its saved hint values.

        Without ``hint_values`` the hint widgets keep whatever the combo's
        ``currentIndexChanged`` hook produced -- i.e. each hint's ``default``
        from the preset spec. That defeats editing: the user dials
        ``speed = 30``, hits Apply (the model stores ``speed = 30``), re-opens
        the step and sees ``speed = 60`` again because
        :meth:`_rebuild_hints` seeded the spin boxes from
        ``PresetHintSpec.default`` instead of the stored assignment.
        """
        for i in range(self._combo.count()):
            preset = self._combo.itemData(i)
            if preset is not None and preset.name == name:
                self._combo.setCurrentIndex(i)
                break
        else:
            return
        if hint_values is None:
            return
        for hint_id, value in hint_values.items():
            widget = self._hint_widgets.get(hint_id)
            if widget is None:
                continue
            if isinstance(widget, (JogwheelDoubleSpinBox, JogwheelSpinBox)):
                try:
                    widget.setValue(type(widget.value())(value))
                except (TypeError, ValueError):
                    continue
            elif isinstance(widget, TimeInputWidget):
                try:
                    widget.setValue(float(value))
                except (TypeError, ValueError):
                    continue
            elif isinstance(widget, _ColorHintWidget):
                widget.set_value(str(value))
            elif isinstance(widget, QLineEdit):
                widget.setText(str(value))
