"""Deterministic ordering of output channel names.

Channels sort first by fixture prefix (alphabetical), then by property group
following :data:`_PROPERTY_GROUPS`, then by a stable within-property order so
humans can scan the output terminals of the filter node left to right without
hunting for related channels.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from model.virtual_filters.property_cues.capability_wiring import (
    INTERNAL_LOCAL_NAMES,
    SYNTHESIZED_OUTPUTS,
)

if TYPE_CHECKING:
    from model.filter import DataType

__all__ = ["INTERNAL_LOCAL_NAMES", "channel_sort_key", "synthesized_output"]


def synthesized_output(local: str) -> tuple[str, DataType] | None:
    """If ``local`` triggers a post-processed output, return ``(name, data_type)``."""
    hit = SYNTHESIZED_OUTPUTS.get(local)
    if hit is None:
        return None
    return hit.name, hit.data_type()


_PROPERTY_GROUPS = (
    "dimmer",
    "position",
    "color",
    "gobo",
    "beam",
    "focus",
    "frost",
)
_PROPERTY_INDEX = {p: i for i, p in enumerate(_PROPERTY_GROUPS)}
_UNKNOWN_INDEX = len(_PROPERTY_GROUPS)

_LOCAL_NAME_TO_PROPERTY: dict[str, str] = {
    "brightness": "dimmer",
    "brightness_raw": "dimmer",
    "strobefreq": "dimmer",
    "duty_cycle": "dimmer",
    "pan": "position",
    "pan_value": "position",
    "pan_curvesel": "position",
    "pan_factor_inner": "position",
    "pan_factor_outer": "position",
    "pan_phase": "position",
    "pan_offset": "position",
    "tilt": "position",
    "tilt_value": "position",
    "tilt_curvesel": "position",
    "tilt_factor_inner": "position",
    "tilt_factor_outer": "position",
    "tilt_phase": "position",
    "tilt_offset": "position",
    "color": "color",
    "zoom": "beam",
    "prism_selection": "beam",
    "prism_rotation": "beam",
    "iris": "beam",
    "focus": "focus",
    "frost_intensity": "frost",
}

_WITHIN_PROPERTY_ORDER: dict[str, tuple[str, ...]] = {
    "dimmer": ("brightness", "brightness_raw", "strobefreq", "duty_cycle"),
    "position": (
        "pan", "pan_value", "pan_curvesel",
        "pan_factor_inner", "pan_factor_outer", "pan_phase", "pan_offset",
        "tilt", "tilt_value", "tilt_curvesel",
        "tilt_factor_inner", "tilt_factor_outer", "tilt_phase", "tilt_offset",
    ),
    "color": ("color",),
    "beam": ("zoom", "prism_selection", "prism_rotation", "iris"),
    "focus": ("focus",),
    "frost": ("frost_intensity",),
}


def _local_sort_tuple(local: str) -> tuple[int, int, int, str]:
    """Return ``(property_index, within_prop_order_a, within_prop_order_b, local)``.

    Gobo channels are keyed off their wheel index so ``goboslot_0`` precedes
    ``goborotation_0`` which precedes ``goboslot_1``, etc. Colour segment
    channels (``color_0``, ``color_1``, …) sort by their segment index.
    """
    if local.startswith("goboslot_"):
        wheel = local[len("goboslot_"):]
        return (_PROPERTY_INDEX["gobo"], int(wheel) if wheel.isdigit() else 9999, 0, local)
    if local.startswith("goborotation_"):
        wheel = local[len("goborotation_"):]
        return (_PROPERTY_INDEX["gobo"], int(wheel) if wheel.isdigit() else 9999, 1, local)
    if local.startswith("color_"):
        seg = local[len("color_"):]
        return (_PROPERTY_INDEX["color"], int(seg) if seg.isdigit() else 9999, 0, local)
    prop = _LOCAL_NAME_TO_PROPERTY.get(local)
    if prop is None:
        return (_UNKNOWN_INDEX, 0, 0, local)
    order = _WITHIN_PROPERTY_ORDER.get(prop, ())
    try:
        sub = order.index(local)
    except ValueError:
        sub = len(order)
    return (_PROPERTY_INDEX[prop], sub, 0, local)


def channel_sort_key(name: str) -> tuple:
    """Return a sort key for a prefixed channel name (``"<fixture>__<local>"``)."""
    prefix, sep, local = name.partition("__")
    if not sep:
        return (name, _UNKNOWN_INDEX, 0, 0, "")
    return (prefix, *_local_sort_tuple(local))
