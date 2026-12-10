"""Shared helpers for the per-property editors."""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QRadioButton,
    QStackedWidget,
    QWidget,
)

if TYPE_CHECKING:
    from PySide6.QtCore import SignalInstance

from model.virtual_filters.property_cues.distribution import Distribution, DistributionMethod
from view.utility_widgets.jogwheel_spinbox import JogwheelDoubleSpinBox
from view.utility_widgets.time_input_widget import TimeInputWidget

_TIME_AMPLITUDE_METHODS: frozenset[DistributionMethod] = frozenset({
    DistributionMethod.PHASE_SIN,
    DistributionMethod.PHASE_COS,
    DistributionMethod.PHASE_SAW,
})

# Per-method UI copy. Centralises the human-readable labels and the unit
# hints so the dropdown, the "Phase offset" / "Amplitude" labels and the
# description line under the group stay in sync when the method changes.
# Formula references the generator in :mod:`distribution` directly.
_METHOD_UI: dict[DistributionMethod, dict[str, str]] = {
    DistributionMethod.CONSTANT: {
        "label": "Constant (all fixtures in sync)",
        "phase_unit": "",
        "amplitude_unit": "",
        "phase_tooltip": "Unused for Constant.",
        "amplitude_tooltip": "Unused for Constant.",
        "description": (
            "No per-fixture delay. Every selected fixture renders the "
            "preset from the start of the step."
        ),
    },
    DistributionMethod.PHASE_LINEAR: {
        "label": "Linear (seconds per fixture)",
        "phase_unit": "seconds / fixture",
        "amplitude_unit": "multiplier",
        "phase_tooltip": (
            "Phase shift applied per fixture index, in seconds. Fixture N "
            "renders the preset as if its own clock were "
            "amplitude * phase_offset * N seconds ahead. Keyframes that "
            "would run past the step wrap back to its start so every "
            "fixture stays active for the full step."
        ),
        "amplitude_tooltip": (
            "Scales the per-fixture phase shift. 1.0 → use phase_offset "
            "as-is."
        ),
        "description": (
            "Each fixture is phase-shifted amplitude * phase_offset "
            "seconds further into the preset than the previous one. "
            "Keyframes that would land past the step wrap back to its "
            "start, so the full step shows a phase-shifted wave."
        ),
    },
    DistributionMethod.PHASE_SIN: {
        "label": "Sine wave (radians per fixture)",
        "phase_unit": "radians / fixture",
        "amplitude_unit": "seconds",
        "phase_tooltip": (
            "Radians advanced per fixture index along a sine curve. "
            "π (≈3.14) spans a full half-period; 2π (≈6.28) spans "
            "one full period. Delay follows (sin(phase_offset * N) + 1) / 2."
        ),
        "amplitude_tooltip": (
            "Peak delay in seconds. The sine output is remapped to [0, "
            "amplitude]."
        ),
        "description": (
            "Delay traces a sine curve across fixture indices, remapped "
            "to a non-negative value up to amplitude seconds."
        ),
    },
    DistributionMethod.PHASE_COS: {
        "label": "Cosine wave (radians per fixture)",
        "phase_unit": "radians / fixture",
        "amplitude_unit": "seconds",
        "phase_tooltip": (
            "Radians advanced per fixture index along a cosine curve. "
            "Delay follows (cos(phase_offset * N) + 1) / 2."
        ),
        "amplitude_tooltip": (
            "Peak delay in seconds. The cosine output is remapped to [0, "
            "amplitude]."
        ),
        "description": (
            "Delay traces a cosine curve across fixture indices, "
            "remapped to a non-negative value up to amplitude seconds."
        ),
    },
    DistributionMethod.PHASE_SAW: {
        "label": "Sawtooth (radians per fixture)",
        "phase_unit": "radians / fixture",
        "amplitude_unit": "seconds",
        "phase_tooltip": (
            "Radians advanced per fixture index along a sawtooth ramp. "
            "Delay ramps linearly from 0 to amplitude as the phase sweeps "
            "0 → 2π, then wraps."
        ),
        "amplitude_tooltip": (
            "Peak delay in seconds. The sawtooth sweeps from 0 to this value."
        ),
        "description": (
            "Delay sweeps linearly from 0 to amplitude seconds across "
            "fixtures, wrapping every 2π radians of phase."
        ),
    },
}


class DistributionControls(QGroupBox):
    """Distribution method + numeric parameters group."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Distribution", parent)
        layout = QFormLayout()
        self._method = QComboBox()
        for m in DistributionMethod:
            ui = _METHOD_UI.get(m, {})
            self._method.addItem(ui.get("label", m.value), m)
        self._phase_offset = JogwheelDoubleSpinBox()
        self._phase_offset.setRange(-1000.0, 1000.0)
        self._phase_offset.setDecimals(4)
        self._amplitude = JogwheelDoubleSpinBox()
        self._amplitude.setRange(-1000.0, 1000.0)
        self._amplitude.setDecimals(4)
        self._amplitude.setValue(1.0)
        # Mode-swapped secondary editor shown when the amplitude value is
        # semantically "seconds of peak delay" (SINE/COS/SAW). The stack
        # keeps both widgets alive so they can mirror each other on method
        # change without losing the dialled value.
        self._amplitude_time = TimeInputWidget()
        self._amplitude_time.setRange(0.0, 1000.0)
        self._amplitude_time.setValue(1.0)
        self._amplitude_stack = QStackedWidget()
        self._amplitude_stack.addWidget(self._amplitude)
        self._amplitude_stack.addWidget(self._amplitude_time)
        self._introduction_only = QCheckBox("Introduction delay only")
        self._phase_label = QLabel("Phase offset")
        self._amplitude_label = QLabel("Amplitude")
        layout.addRow("Method", self._method)
        layout.addRow(self._phase_label, self._phase_offset)
        layout.addRow(self._amplitude_label, self._amplitude_stack)
        layout.addRow("", self._introduction_only)
        self._description = QLabel()
        self._description.setWordWrap(True)
        self._description.setStyleSheet("color: gray; font-size: 10px;")
        layout.addRow(self._description)
        # Operator-facing overrun warning. Hidden by default; populated by
        # :meth:`_refresh_warning` whenever the context (step duration and
        # child count) or the distribution inputs change. Red + bold so it
        # jumps out against the gray description above.
        self._warning = QLabel()
        self._warning.setWordWrap(True)
        self._warning.setStyleSheet("color: #d04040; font-weight: bold;")
        self._warning.setVisible(False)
        layout.addRow(self._warning)
        self._step_duration_seconds: float = 0.0
        self._child_count: int = 0
        self.setLayout(layout)
        self._method.currentIndexChanged.connect(self._refresh_method_ui)
        self._method.currentIndexChanged.connect(self._refresh_warning)
        self._phase_offset.valueChanged.connect(self._refresh_warning)
        self._amplitude.valueChanged.connect(self._refresh_warning)
        self._amplitude.valueChanged.connect(self._amplitude_time.setValue)
        self._amplitude_time.valueChanged.connect(self._refresh_warning)
        self._amplitude_time.valueChanged.connect(self._amplitude.setValue)
        self._refresh_method_ui()
        self._refresh_warning()

    def set_context(self, step_duration_seconds: float, child_count: int) -> None:
        """Inform the warning check about the current step and selection.

        Called by the hosting property editor whenever a different step or
        fixture node is loaded so the warning re-evaluates against the
        right step duration and child count. ``child_count`` is 1 for a
        single-fixture selection and the fixture-selection size for a
        step-level (empty ``node_path``) edit.
        """
        self._step_duration_seconds = max(0.0, float(step_duration_seconds))
        self._child_count = max(0, int(child_count))
        self._refresh_warning()

    def _refresh_warning(self) -> None:
        """Flag a per-child delay span that would overrun the step.

        The check uses the authored distribution's own ``delay_for_child``
        output for the last child index so every method (linear, sine,
        cosine, sawtooth) is evaluated under its own shape. Hidden when
        there is no meaningful comparison (constant distribution, single
        child, zero-duration step).
        """
        dist = self.distribution()
        if (
            dist.method is DistributionMethod.CONSTANT
            or self._child_count <= 1
            or self._step_duration_seconds <= 0.0
        ):
            self._warning.setVisible(False)
            return
        span = dist.delay_for_child(self._child_count - 1)
        if span <= self._step_duration_seconds:
            self._warning.setVisible(False)
            return
        self._warning.setText(
            f"Stagger span {span:.3f}s exceeds step duration "
            f"{self._step_duration_seconds:.3f}s for {self._child_count} fixtures: "
            "intermediate steps clamp overflowing delays to the last tick of "
            "the step (collapsing the stagger); the last step of a cue instead "
            "extends past its declared end.",
        )
        self._warning.setVisible(True)

    def _refresh_method_ui(self) -> None:
        """Sync the Phase offset / Amplitude label suffix, tooltips, and description.

        Called when the user picks a new method in the dropdown. Keeps the
        inputs enabled even for CONSTANT so the previously-dialed numbers
        don't disappear on a round-trip; the compiler still ignores them
        for CONSTANT (``delay_for_child`` returns 0).
        """
        method = self._method.currentData() or DistributionMethod.CONSTANT
        ui = _METHOD_UI.get(method, {})
        phase_unit = ui.get("phase_unit", "")
        amp_unit = ui.get("amplitude_unit", "")
        self._phase_label.setText(
            f"Phase offset ({phase_unit})" if phase_unit else "Phase offset",
        )
        self._amplitude_label.setText(
            f"Amplitude ({amp_unit})" if amp_unit else "Amplitude",
        )
        self._phase_offset.setToolTip(ui.get("phase_tooltip", ""))
        self._amplitude.setToolTip(ui.get("amplitude_tooltip", ""))
        self._amplitude_time.setToolTip(ui.get("amplitude_tooltip", ""))
        self._description.setText(ui.get("description", ""))
        self._amplitude_stack.setCurrentWidget(
            self._amplitude_time if method in _TIME_AMPLITUDE_METHODS else self._amplitude,
        )

    def set_distribution(self, dist: Distribution) -> None:
        for i in range(self._method.count()):
            if self._method.itemData(i) == dist.method:
                self._method.setCurrentIndex(i)
                break
        self._phase_offset.setValue(dist.phase_offset)
        self._amplitude.setValue(dist.amplitude)
        self._introduction_only.setChecked(dist.introduction_delay_only)

    def distribution(self) -> Distribution:
        method = self._method.currentData() or DistributionMethod.CONSTANT
        return Distribution(
            method=method,
            phase_offset=float(self._phase_offset.value()),
            amplitude=float(self._amplitude.value()),
            introduction_delay_only=self._introduction_only.isChecked(),
        )


class ModeToggle(QGroupBox):
    """Radio button pair for manual vs preset mode."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("Mode", parent)
        from PySide6.QtWidgets import QHBoxLayout
        layout = QHBoxLayout()
        self._manual = QRadioButton("Manual")
        self._preset = QRadioButton("Preset")
        self._manual.setChecked(True)
        self._group = QButtonGroup(self)
        self._group.addButton(self._manual, 0)
        self._group.addButton(self._preset, 1)
        layout.addWidget(self._manual)
        layout.addWidget(self._preset)
        self.setLayout(layout)

    @property
    def is_manual(self) -> bool:
        return self._manual.isChecked()

    def set_manual(self, manual: bool) -> None:
        if manual:
            self._manual.setChecked(True)
        else:
            self._preset.setChecked(True)

    @property
    def toggled_signal(self) -> SignalInstance:
        return self._manual.toggled
