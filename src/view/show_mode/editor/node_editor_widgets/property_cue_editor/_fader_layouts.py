"""Per-property column factories for the property-cue XTouch bank set.

Each property type ("dimmer", "position", ...) maps to a concrete sequence
of :class:`RawDeskColumn` / :class:`ColorDeskColumn` instances that the
XTouch bridge drops into a GUI-controlled :class:`BankSet` whenever the
operator's selection in the property-cue editor changes.

Layouts follow the plan in ``plans/please-improve-the-xtouch-...``: compact
("Dim" + "Strobe/duty" for the dimmer; two columns for pan/tilt; one
colour column per segment; etc.). Discrete sub-channels (position curve
selectors, prism selection) are intentionally not exposed on the XTouch
since changing them from hardware buttons/encoders that are already
labelled for other duties would confuse operators -- those settings
remain in the on-screen property pane.

The callback the bridge installs via ``data_changed_cb`` is invoked by
:class:`DeskColumn.update_from_message` whenever Fish echoes a fader /
encoder change back; the bridge resolves ``(column, binding)`` to the
right ``ManualPropertyAssignment`` field and updates the model.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import proto.Console_pb2
from model.color_hsi import ColorHSI
from model.control_desk import ColorDeskColumn, DeskColumn, RawDeskColumn
from model.ofl.capability_discovery import color_segment_count_of, gobo_wheels_of
from model.virtual_filters.property_cues.model.property_step import (
    ManualPropertyAssignment,
)
from model.virtual_filters.property_cues.properties.color import color_channel_name

if TYPE_CHECKING:
    from collections.abc import Callable

    from model.ofl.fixture import UsedFixture
    from model.virtual_filters.property_cues.model.property_step import (
        PropertyAssignment,
        PropertyStep,
    )


# LCD colour per property so the operator can tell at a glance which
# property the active bank set is editing without reading labels.
_PROPERTY_LCD_COLOR: dict[str, int] = {
    "dimmer": proto.Console_pb2.lcd_color.white,
    "position": proto.Console_pb2.lcd_color.yellow,
    "color": proto.Console_pb2.lcd_color.magenta,
    "gobo": proto.Console_pb2.lcd_color.green,
    "beam": proto.Console_pb2.lcd_color.cyan,
    "focus": proto.Console_pb2.lcd_color.blue,
    "frost": proto.Console_pb2.lcd_color.red,
}


class ColumnBinding:
    """Resolved address of what a column's fader/encoder writes into the model.

    Lives on the column via its ``data_changed_callback`` closure. ``kind``
    is a free-form marker (``"scalar"``, ``"color"``, ``"gobo_slot"``, ...)
    used by :func:`write_back` to route the live value into the right
    :class:`ManualPropertyAssignment` slot.
    """

    __slots__ = ("channel", "kind", "property_id", "scale")

    def __init__(
        self,
        property_id: str,
        channel: str,
        kind: str = "scalar",
        scale: float = 1.0,
    ) -> None:
        """Store the routing tuple for one column."""
        self.property_id = property_id
        self.channel = channel
        self.kind = kind
        self.scale = scale


def lcd_color_for(property_id: str) -> int:
    """Return the ``proto.Console_pb2.lcd_color`` enum value for ``property_id``."""
    return _PROPERTY_LCD_COLOR.get(property_id, proto.Console_pb2.lcd_color.white)


def current_values(step: PropertyStep, node_path: str, property_id: str) -> dict:
    """Return the manual ``values`` dict for ``(step, node_path, property_id)``.

    Returns ``{}`` when the assignment doesn't exist or isn't a manual
    assignment. Preset assignments return ``{}`` so callers can
    distinguish "no values to seed" from a real manual assignment.
    """
    bucket = step.assignments.get(node_path)
    if bucket is None:
        return {}
    assignment = bucket.by_property.get(property_id)
    if isinstance(assignment, ManualPropertyAssignment):
        return assignment.values
    return {}


def is_preset_assignment(
    step: PropertyStep, node_path: str, property_id: str,
) -> bool:
    """Return True when the step's assignment for ``property_id`` is a preset.

    Faders on columns whose target is a preset are ignored: the operator
    must switch the on-screen property pane to manual before hardware
    edits apply (read-only policy).
    """
    bucket = step.assignments.get(node_path)
    if bucket is None:
        return False
    from model.virtual_filters.property_cues.model.property_step import (
        PresetPropertyAssignment,
    )
    return isinstance(bucket.by_property.get(property_id), PresetPropertyAssignment)


def build_columns_for_property(
    property_id: str,
    step: PropertyStep,
    node_paths: list[str],
    fixtures: list[UsedFixture],
    data_changed_cb: Callable[[DeskColumn, ColumnBinding], None],
) -> list[DeskColumn]:
    """Return a list of columns that represent ``property_id`` on the XTouch."""
    primary = node_paths[0] if node_paths else ""
    values = current_values(step, primary, property_id)
    builder = _BUILDERS.get(property_id)
    if builder is None:
        return []
    return builder(values, fixtures, primary, data_changed_cb)


def _wire(column: DeskColumn, binding: ColumnBinding,
          cb: Callable[[DeskColumn, ColumnBinding], None]) -> None:
    """Install the ``data_changed_callback`` closure that forwards to ``cb``."""
    column.data_changed_callback = lambda: cb(column, binding)
    column.display_color = lcd_color_for(binding.property_id)


def _label_secondary(node_path: str) -> str:
    """Compose the lower LCD line for a column based on the selected node_path."""
    if not node_path:
        return "step"
    kind, _, _ident = node_path.partition(":")
    return kind or node_path[:6]


def _float_to_fader(value: float, scale: float) -> int:
    """Map a float (clamped to ``0..scale``) to a 16-bit fader position."""
    if scale <= 0:
        return 0
    f = max(0.0, min(value / scale, 1.0))
    return round(f * 65535)


def _fader_to_float(fader: int, scale: float) -> float:
    """Inverse of :func:`_float_to_fader`."""
    if scale <= 0:
        return 0.0
    return (max(0, min(fader, 65535)) / 65535.0) * scale


def _int_to_8bit_fader(value: int) -> int:
    """Map an 8-bit value (0..255) to a 16-bit fader position."""
    v = max(0, min(int(value), 255))
    return round(v * (65535 / 255))


def _fader_to_8bit(fader: int) -> int:
    """Inverse of :func:`_int_to_8bit_fader`."""
    return round(max(0, min(fader, 65535)) * (255 / 65535))


def _int_to_encoder(value: int) -> int:
    """Pass through an 8-bit value as the encoder position (Fish reports 0..255)."""
    return max(0, min(int(value), 255))


def _build_dimmer(
    values: dict,
    _fixtures: list[UsedFixture],
    node_path: str,
    cb: Callable[[DeskColumn, ColumnBinding], None],
) -> list[DeskColumn]:
    """Two columns: Dim on its own, Strobe (fader=freq, encoder=duty)."""
    secondary = _label_secondary(node_path)
    columns: list[DeskColumn] = []

    dim_col = RawDeskColumn()
    dim_col._upper_text = "Dim"
    dim_col._secondary_text_line = secondary
    dim_col._fader_position = _float_to_fader(float(values.get("brightness", 0.0)), 1.0)
    _wire(dim_col, ColumnBinding("dimmer", "brightness", kind="brightness", scale=1.0), cb)
    columns.append(dim_col)

    strobe_col = RawDeskColumn()
    strobe_col._upper_text = "Strobe"
    strobe_col._secondary_text_line = f"duty {int(values.get('duty_cycle', 128.0))}"
    strobe_col._fader_position = _float_to_fader(float(values.get("strobefreq", 0.0)), 255.0)
    strobe_col._encoder_position = _int_to_encoder(int(values.get("duty_cycle", 128.0)))
    _wire(strobe_col, ColumnBinding("dimmer", "strobefreq", kind="strobe_combined", scale=255.0), cb)
    columns.append(strobe_col)

    return columns


def _build_position(
    values: dict,
    _fixtures: list[UsedFixture],
    node_path: str,
    cb: Callable[[DeskColumn, ColumnBinding], None],
) -> list[DeskColumn]:
    """Two columns: Pan and Tilt. Curve selection stays on the on-screen editor."""
    secondary = _label_secondary(node_path)
    columns: list[DeskColumn] = []
    for axis, label in (("pan_value", "Pan"), ("tilt_value", "Tilt")):
        col = RawDeskColumn()
        col._upper_text = label
        col._secondary_text_line = secondary
        raw = float(values.get(axis, 0.0))
        norm = max(-1.0, min(raw / 10_000.0, 1.0))
        col._fader_position = round((norm + 1.0) * 32767.5)
        _wire(col, ColumnBinding("position", axis, kind="position_axis", scale=10_000.0), cb)
        columns.append(col)
    return columns


def _build_color(
    values: dict,
    fixtures: list[UsedFixture],
    node_path: str,
    cb: Callable[[DeskColumn, ColumnBinding], None],
) -> list[DeskColumn]:
    """One ColorDeskColumn per colour segment."""
    secondary = _label_secondary(node_path)
    authored = values.get("colors") if isinstance(values, dict) else None
    authored_dict: dict[int, ColorHSI] = {}
    if isinstance(authored, dict):
        for raw_key, raw_val in authored.items():
            try:
                authored_dict[int(raw_key)] = (
                    raw_val if isinstance(raw_val, ColorHSI) else ColorHSI(0.0, 0.0, 0.0)
                )
            except (TypeError, ValueError):
                continue

    counts = [color_segment_count_of(f) for f in fixtures] if fixtures else []
    count = max([c for c in counts if c > 0], default=1)

    columns: list[DeskColumn] = []
    for i in range(count):
        col = ColorDeskColumn()
        col.display_color = lcd_color_for("color")
        col._upper_text = f"C{i}" if count > 1 else "Color"
        col._lower_text = secondary
        col._color = authored_dict.get(i, ColorHSI(0.0, 0.0, 0.0)).copy()
        channel_name = color_channel_name(i, count)
        binding = ColumnBinding("color", channel_name, kind="color")
        col.data_changed_callback = lambda c=col, b=binding: cb(c, b)
        columns.append(col)
    return columns


def _build_gobo(
    values: dict,
    fixtures: list[UsedFixture],
    node_path: str,
    cb: Callable[[DeskColumn, ColumnBinding], None],
) -> list[DeskColumn]:
    """Per wheel: one 'GSlot' column (fader snaps to slot), one 'GRot' column."""
    secondary = _label_secondary(node_path)
    raw_slots = values.get("slots", {}) if isinstance(values, dict) else {}
    raw_rotations = values.get("rotations", {}) if isinstance(values, dict) else {}

    def _norm(d: dict) -> dict[int, float]:
        out: dict[int, float] = {}
        if not isinstance(d, dict):
            return out
        for k, v in d.items():
            try:
                out[int(k)] = v
            except (TypeError, ValueError):
                continue
        return out
    slots = _norm(raw_slots)
    rotations = _norm(raw_rotations)

    wheel_count = int(values.get("wheel_count", 0)) if isinstance(values, dict) else 0
    if wheel_count <= 0:
        for fixture in fixtures:
            wheels = gobo_wheels_of(fixture)
            if wheels:
                wheel_count = len(wheels)
                break
    wheel_count = max(1, wheel_count)

    columns: list[DeskColumn] = []
    for i in range(wheel_count):
        slot_col = RawDeskColumn()
        slot_col._upper_text = f"GSlot{i}"
        slot_col._secondary_text_line = secondary
        slot_col._fader_position = _int_to_8bit_fader(int(slots.get(i, 0)))
        _wire(slot_col, ColumnBinding("gobo", f"slot_{i}", kind="gobo_slot", scale=255.0), cb)
        columns.append(slot_col)

        rot_col = RawDeskColumn()
        rot_col._upper_text = f"GRot{i}"
        rot_col._secondary_text_line = secondary
        rot_col._fader_position = _float_to_fader(float(rotations.get(i, 0.0)) + 100.0, 200.0)
        _wire(rot_col, ColumnBinding("gobo", f"rotation_{i}", kind="gobo_rotation", scale=200.0), cb)
        columns.append(rot_col)
    return columns


def _build_beam(
    values: dict,
    _fixtures: list[UsedFixture],
    node_path: str,
    cb: Callable[[DeskColumn, ColumnBinding], None],
) -> list[DeskColumn]:
    """Columns per enabled beam sub-channel. 8-bit on faders, rotation float."""
    secondary = _label_secondary(node_path)
    columns: list[DeskColumn] = []

    def _8bit_col(label: str, channel: str, default: int = 0) -> None:
        col = RawDeskColumn()
        col._upper_text = label
        col._secondary_text_line = secondary
        col._fader_position = _int_to_8bit_fader(int(values.get(channel, default)))
        _wire(col, ColumnBinding("beam", channel, kind="beam_8bit", scale=255.0), cb)
        columns.append(col)

    _8bit_col("Zoom", "zoom")
    _8bit_col("PrismSel", "prism_selection")
    rot_col = RawDeskColumn()
    rot_col._upper_text = "PrismRot"
    rot_col._secondary_text_line = secondary
    rot_col._fader_position = _float_to_fader(
        float(values.get("prism_rotation", 0.0)) + 100.0, 200.0,
    )
    _wire(rot_col, ColumnBinding("beam", "prism_rotation", kind="beam_rotation", scale=200.0), cb)
    columns.append(rot_col)
    _8bit_col("Iris", "iris")
    return columns


def _build_focus(
    values: dict,
    _fixtures: list[UsedFixture],
    node_path: str,
    cb: Callable[[DeskColumn, ColumnBinding], None],
) -> list[DeskColumn]:
    col = RawDeskColumn()
    col._upper_text = "Focus"
    col._secondary_text_line = _label_secondary(node_path)
    col._fader_position = _int_to_8bit_fader(int(values.get("focus", 0)))
    _wire(col, ColumnBinding("focus", "focus", kind="focus_8bit", scale=255.0), cb)
    return [col]


def _build_frost(
    values: dict,
    _fixtures: list[UsedFixture],
    node_path: str,
    cb: Callable[[DeskColumn, ColumnBinding], None],
) -> list[DeskColumn]:
    col = RawDeskColumn()
    col._upper_text = "Frost"
    col._secondary_text_line = _label_secondary(node_path)
    col._fader_position = _int_to_8bit_fader(int(values.get("frost_intensity", 0)))
    _wire(col, ColumnBinding("frost", "frost_intensity", kind="frost_8bit", scale=255.0), cb)
    return [col]


_BUILDERS: dict[
    str,
    Callable[
        [dict, list[UsedFixture], str, Callable[[DeskColumn, ColumnBinding], None]],
        list[DeskColumn],
    ],
] = {
    "dimmer": _build_dimmer,
    "position": _build_position,
    "color": _build_color,
    "gobo": _build_gobo,
    "beam": _build_beam,
    "focus": _build_focus,
    "frost": _build_frost,
}


def write_back(
    binding: ColumnBinding,
    column: DeskColumn,
    assignment: PropertyAssignment | None,
) -> bool:
    """Apply the column's current fader/encoder/color to ``assignment.values``.

    Returns True on mutation. Preset or missing assignments return False
    and leave values untouched -- the caller must ensure a
    :class:`ManualPropertyAssignment` exists first when write-through is
    desired.
    """
    if not isinstance(assignment, ManualPropertyAssignment):
        return False
    values = assignment.values
    kind = binding.kind
    if kind == "brightness":
        if isinstance(column, RawDeskColumn):
            values[binding.channel] = _fader_to_float(column._fader_position, binding.scale)
            return True
    elif kind == "strobe_combined":
        if isinstance(column, RawDeskColumn):
            values["strobefreq"] = _fader_to_float(column._fader_position, binding.scale)
            values["duty_cycle"] = float(column._encoder_position)
            return True
    elif kind == "position_axis":
        if isinstance(column, RawDeskColumn):
            norm = (column._fader_position / 32767.5) - 1.0
            values[binding.channel] = norm * binding.scale
            return True
    elif kind == "color":
        if isinstance(column, ColorDeskColumn):
            colors = values.setdefault("colors", {})
            if not isinstance(colors, dict):
                colors = {}
                values["colors"] = colors
            idx = 0
            if binding.channel.startswith("color_"):
                try:
                    idx = int(binding.channel.split("_", 1)[1])
                except (TypeError, ValueError):
                    idx = 0
            colors[idx] = column._color.copy()
            return True
    elif kind == "gobo_slot":
        if isinstance(column, RawDeskColumn):
            slots = values.setdefault("slots", {})
            if not isinstance(slots, dict):
                slots = {}
                values["slots"] = slots
            try:
                wheel_idx = int(binding.channel.split("_", 1)[1])
            except (TypeError, ValueError):
                wheel_idx = 0
            slots[wheel_idx] = _fader_to_8bit(column._fader_position)
            return True
    elif kind == "gobo_rotation":
        if isinstance(column, RawDeskColumn):
            rotations = values.setdefault("rotations", {})
            if not isinstance(rotations, dict):
                rotations = {}
                values["rotations"] = rotations
            try:
                wheel_idx = int(binding.channel.split("_", 1)[1])
            except (TypeError, ValueError):
                wheel_idx = 0
            rotations[wheel_idx] = _fader_to_float(column._fader_position, binding.scale) - 100.0
            return True
    elif kind == "beam_8bit":
        if isinstance(column, RawDeskColumn):
            values[binding.channel] = _fader_to_8bit(column._fader_position)
            return True
    elif kind == "beam_rotation":
        if isinstance(column, RawDeskColumn):
            values[binding.channel] = _fader_to_float(column._fader_position, binding.scale) - 100.0
            return True
    elif kind == "focus_8bit":
        if isinstance(column, RawDeskColumn):
            values["focus"] = _fader_to_8bit(column._fader_position)
            return True
    elif kind == "frost_8bit" and isinstance(column, RawDeskColumn):
        values["frost_intensity"] = _fader_to_8bit(column._fader_position)
        return True
    return False
