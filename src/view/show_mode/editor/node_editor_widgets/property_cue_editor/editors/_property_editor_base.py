"""Shared skeleton for per-property editors (manual + preset + distribution)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from model.filter_data.transfer_function import TransferFunction
from model.virtual_filters.property_cues.model.property_step import (
    ManualPropertyAssignment,
    PresetPropertyAssignment,
    PropertyAssignments,
)

from ._common import DistributionControls, ModeToggle
from ._preset_panel import PresetPanel

TRANSITION_LABELS: tuple[tuple[TransferFunction, str], ...] = (
    (TransferFunction.LINEAR, "Linear"),
    (TransferFunction.EDGE, "Edge (step)"),
    (TransferFunction.SIGMOIDAL, "Sigmoidal"),
    (TransferFunction.EASE_IN, "Ease in"),
    (TransferFunction.EASE_OUT, "Ease out"),
)

if TYPE_CHECKING:
    from model.virtual_filters.property_cues.model.model import PropertyCueFilterModel
    from model.virtual_filters.property_cues.model.property_step import PropertyAssignment


class PropertyEditorBase(QWidget):
    """Base class providing the manual/preset/distribution/apply plumbing."""

    applied = Signal()

    def __init__(
        self,
        model: PropertyCueFilterModel,
        property_id: str,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._model = model
        self._property_id = property_id
        self._cue_index: int = 0
        self._step_index: int = 0
        # Multi-selection: ``load`` populates this with every node_path the
        # user selected; _on_apply iterates over the list. A single-selection
        # caller still passes a string, which normalises to a one-element
        # list. ``_node_path`` is kept as a property-like alias for test and
        # read-site compatibility (returns the first path, i.e. the "primary"
        # one).
        self._node_paths: list[str] = [""]

        self._outer = QVBoxLayout()

        # Apply + Remove are docked to the top-right on every property tab
        # so they stay in thumb's reach on small screens. Keeping them above
        # the Mode toggle also means the user can always find them without
        # scrolling the inner panels (preset hints + distribution + warning
        # label can push the tab tall enough for a bottom-row button to fall
        # off a half-height editor pane).
        action_row = QHBoxLayout()
        action_row.addStretch(1)
        self._apply_button = QPushButton("Apply")
        self._apply_button.clicked.connect(self._on_apply)
        action_row.addWidget(self._apply_button)
        # an explicit "Remove assignment" action so the user can undo a
        # mis-authored property-pane value without re-running the wizard.
        self._remove_button = QPushButton("Remove assignment")
        self._remove_button.setToolTip(
            "Drop this (step, node, property) assignment so the fixture "
            "falls back to the compiler's default channel values.",
        )
        self._remove_button.clicked.connect(self._on_remove)
        action_row.addWidget(self._remove_button)
        self._outer.addLayout(action_row)

        self._mode = ModeToggle()
        self._outer.addWidget(self._mode)

        self._stack = QStackedWidget()
        self._manual_widget = QWidget()
        self._manual_layout = QVBoxLayout()
        self._manual_widget.setLayout(self._manual_layout)
        self._stack.addWidget(self._manual_widget)

        self._preset_panel = PresetPanel(property_id)
        self._stack.addWidget(self._preset_panel)
        self._outer.addWidget(self._stack)

        self._distribution = DistributionControls()
        self._outer.addWidget(self._distribution)

        # expose a transition selector so users can pick between linear,
        # sigmoidal, ease in/out and EDGE (hold-until-next-keyframe). The
        # compiler still forces EDGE for discrete channels (gobo slot, pan/
        # tilt curvesel, prism selection) per L26; this control affects the
        # continuous channels of the same property.
        transition_row = QHBoxLayout()
        transition_row.addWidget(QLabel("Transition"))
        self._transition_combo = QComboBox()
        for tf, label in TRANSITION_LABELS:
            self._transition_combo.addItem(label, tf.value)
        self._transition_combo.setCurrentIndex(0)  # default linear
        transition_row.addWidget(self._transition_combo)
        transition_row.addStretch(1)
        self._outer.addLayout(transition_row)
        self.setLayout(self._outer)

        self._mode.toggled_signal.connect(self._on_mode_toggle)
        self._install_manual_widgets(self._manual_layout)

    def _install_manual_widgets(self, layout: QVBoxLayout) -> None:
        raise NotImplementedError

    def _manual_values(self) -> dict[str, Any]:
        raise NotImplementedError

    def _load_manual_values(self, values: dict[str, Any]) -> None:
        raise NotImplementedError

    def _on_mode_toggle(self, manual: bool) -> None:
        self._stack.setCurrentIndex(0 if manual else 1)

    @property
    def _node_path(self) -> str:
        """Return the primary (first) node_path for backward compatibility."""
        return self._node_paths[0] if self._node_paths else ""

    @_node_path.setter
    def _node_path(self, value: str) -> None:
        """Set the editor to a single-node selection (tests still write to this name)."""
        self._node_paths = [value]

    def set_context(self, step_duration_seconds: float, child_count: int) -> None:
        """Inform the distribution + preset warnings about the current step/selection.

        The property pane calls this before each :meth:`load` so both
        children evaluate their warnings against the right step duration
        and fixture count.
        """
        self._distribution.set_context(step_duration_seconds, child_count)
        self._preset_panel.set_context(step_duration_seconds, child_count)

    def load(self, cue_index: int, step_index: int, node_path: str | list[str]) -> None:
        self._cue_index = cue_index
        self._step_index = step_index
        if isinstance(node_path, str):
            self._node_paths = [node_path]
        else:
            self._node_paths = list(node_path) if node_path else [""]
        assignment = self._current_assignment()
        if isinstance(assignment, PresetPropertyAssignment):
            self._mode.set_manual(False)
            self._stack.setCurrentIndex(1)
            self._preset_panel.set_selected_preset(assignment.preset_id, assignment.hint_values)
            self._distribution.set_distribution(assignment.distribution)
            # The step-level transition serves as the ``default_transition``
            # the compiler hands the preset evaluator; per-channel overrides
            # authored in the preset JSON win over it.
            self._set_transition_combo(assignment.transition)
        elif isinstance(assignment, ManualPropertyAssignment):
            self._mode.set_manual(True)
            self._stack.setCurrentIndex(0)
            self._load_manual_values(assignment.values)
            self._distribution.set_distribution(assignment.distribution)
            self._set_transition_combo(assignment.transition)
        else:
            # no assignment exists at the new (cue, step, node) selection.
            # Reset the manual widgets to their spec defaults and the
            # distribution controls to CONSTANT so the previous node's state
            # doesn't leak through visually.
            self._mode.set_manual(True)
            self._stack.setCurrentIndex(0)
            self._load_manual_values({})
            from model.virtual_filters.property_cues.distribution import Distribution
            self._distribution.set_distribution(Distribution())
            self._set_transition_combo(TransferFunction.LINEAR.value)

    def _set_transition_combo(self, transition_value: str) -> None:
        """Select the combo entry whose userData matches ``transition_value``."""
        idx = self._transition_combo.findData(transition_value)
        if idx < 0:
            idx = 0
        self._transition_combo.setCurrentIndex(idx)

    def _current_transition_value(self) -> str:
        """Return the TransferFunction string value (e.g. ``"lin"``) from the combo."""
        value = self._transition_combo.currentData()
        if isinstance(value, str) and value:
            return value
        return TransferFunction.LINEAR.value

    def _current_assignment(self) -> PropertyAssignment | None:
        """Return the assignment for the primary (first) selected node_path."""
        if self._cue_index < 0 or self._cue_index >= len(self._model.cues):
            return None
        cue = self._model.cues[self._cue_index]
        if self._step_index < 0 or self._step_index >= len(cue.steps):
            return None
        step = cue.steps[self._step_index]
        bucket = step.assignments.get(self._node_path)
        if bucket is None:
            return None
        return bucket.by_property.get(self._property_id)

    def _ensure_bucket_for(self, node_path: str) -> PropertyAssignments | None:
        """Return (or create) the assignments bucket for a specific (step, node) pair.

        ``node_path == ""`` represents a step-level assignment that applies to
        every selected child; the compiler expands it in :func:`_resolve_path_children`.
        """
        if self._cue_index < 0 or self._cue_index >= len(self._model.cues):
            return None
        cue = self._model.cues[self._cue_index]
        if self._step_index < 0 or self._step_index >= len(cue.steps):
            return None
        step = cue.steps[self._step_index]
        bucket = step.assignments.get(node_path)
        if bucket is None:
            bucket = PropertyAssignments()
            step.assignments[node_path] = bucket
        return bucket

    def _ensure_bucket(self) -> PropertyAssignments | None:
        """Return the assignments bucket for the primary node_path (compat shim)."""
        return self._ensure_bucket_for(self._node_path)

    def _build_assignment(self):  # noqa: ANN202 — returns Manual or Preset assignment
        """Build the assignment to apply from the current widget state, or ``None``."""
        distribution = self._distribution.distribution()
        if self._mode.is_manual:
            return ManualPropertyAssignment(
                values=self._manual_values(),
                distribution=distribution,
                transition=self._current_transition_value(),
            )
        preset_name = self._preset_panel.selected_preset_name()
        if preset_name is None:
            return None
        return PresetPropertyAssignment(
            preset_id=preset_name,
            hint_values=self._preset_panel.hint_values(),
            distribution=distribution,
            transition=self._current_transition_value(),
        )

    def _on_apply(self) -> None:
        assignment = self._build_assignment()
        if assignment is None:
            return
        # Multi-fixture selection: write the same assignment to every
        # selected node_path's bucket. For single selection this loops once.
        touched = False
        for path in self._node_paths:
            bucket = self._ensure_bucket_for(path)
            if bucket is None:
                continue
            bucket.by_property[self._property_id] = assignment
            touched = True
        if touched:
            self.applied.emit()

    def _on_remove(self) -> None:
        """Pop this property's assignment from every selected (step, node) bucket.

        No-op if no assignment exists on any selected path. Empty assignment
        buckets are left behind — the compiler ignores them, and keeping them
        lets the user re-apply the same node_path without the bucket having
        to be recreated.
        """
        if self._cue_index < 0 or self._cue_index >= len(self._model.cues):
            return
        cue = self._model.cues[self._cue_index]
        if self._step_index < 0 or self._step_index >= len(cue.steps):
            return
        step = cue.steps[self._step_index]
        touched = False
        for path in self._node_paths:
            bucket = step.assignments.get(path)
            if bucket is None:
                continue
            if bucket.by_property.pop(self._property_id, None) is not None:
                touched = True
        if not touched:
            return
        # Reset the editor's widgets so what remains on screen matches the
        # now-empty assignment.
        self._load_manual_values({})
        from model.virtual_filters.property_cues.distribution import Distribution
        self._distribution.set_distribution(Distribution())
        self.applied.emit()
