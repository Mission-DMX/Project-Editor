"""Dataclasses describing an effect preset in memory."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class PresetHintType(Enum):
    """Supported hint value types.

    Hints with type ``COLOR`` encode their default as an ``"h,s,i"`` string
    consumable by :meth:`ColorHSI.from_filter_str`. Hints with type
    ``TIME`` store a float number of seconds; the editor renders them with
    the formatted :class:`TimeInputWidget` instead of a raw spin box.
    """

    FLOAT = "float"
    INT = "int"
    COLOR = "color"
    TIME = "time"


@dataclass(slots=True, frozen=True)
class PresetHintSpec:
    """Metadata for a single hint the user can dial in on a preset."""

    id: str
    type: PresetHintType
    default: float | int | str
    minimum: float | None = None
    maximum: float | None = None


@dataclass(slots=True, frozen=True)
class PresetKeyFrameEntry:
    """One step of the preset's kf-requests array.

    ``duration_expr`` is a jinja expression that renders to a float number of
    seconds. ``channel_exprs`` maps channel names to jinja expressions whose
    rendered output is either a numeric string or an ``"h,s,i"`` color string.
    ``channel_transitions`` optionally overrides the step-level default
    transfer function per channel; missing keys inherit the evaluator's
    ``default_transition`` argument.
    """

    duration_expr: str
    channel_exprs: dict[str, str]
    channel_transitions: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class PresetWarning:
    """Operator-facing warning rendered from Jinja templates.

    ``when`` is a Jinja expression that must evaluate to a truthy value for
    the warning to show. ``message`` is a Jinja template rendered to the
    user-facing text. Both expressions receive the current
    ``step_duration_seconds`` and ``child_count`` plus every hint value as
    named variables -- so a preset can say e.g.
    ``{"when": "amplitude * phase_offset * (child_count - 1) > step_duration_seconds"}``
    to flag a stagger span that overruns its step.
    """

    when: str
    message: str


@dataclass(slots=True, frozen=True)
class EffectPreset:
    """A loaded effect preset ready for evaluation.

    ``source_path`` is kept for round-trip editing and so the UI can show
    where a preset lives. ``is_builtin`` distinguishes shipped presets from
    user-authored ones.
    """

    name: str
    description: str
    applies_for: str
    hints: tuple[PresetHintSpec, ...]
    kf_requests: tuple[PresetKeyFrameEntry, ...]
    source_path: str
    is_builtin: bool
    warnings: tuple[PresetWarning, ...] = ()
