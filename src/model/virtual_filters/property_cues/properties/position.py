"""Position property for the property-based cue vfilter."""

from __future__ import annotations

from dataclasses import dataclass

from model.filter import DataType
from model.filter_data.transfer_function import TransferFunction
from model.virtual_filters.property_cues.channel_spec import ChannelSpec
from model.virtual_filters.property_cues.properties.base import Property

_PAN_VALUE = "pan_value"
_PAN_CURVESEL = "pan_curvesel"
_PAN_FACTOR_INNER = "pan_factor_inner"
_PAN_FACTOR_OUTER = "pan_factor_outer"
_PAN_PHASE = "pan_phase"
_PAN_OFFSET = "pan_offset"
_TILT_VALUE = "tilt_value"
_TILT_CURVESEL = "tilt_curvesel"
_TILT_FACTOR_INNER = "tilt_factor_inner"
_TILT_FACTOR_OUTER = "tilt_factor_outer"
_TILT_PHASE = "tilt_phase"
_TILT_OFFSET = "tilt_offset"

CURVE_DIRECT = 0
CURVE_SIN = 1
CURVE_COS = 2

# Defaults for the trig-filter inputs shared by the pan/tilt postprocess chain.
# Fish's TrigonometricSin treats ``(value_in + phase) * factor_inner`` as an
# angle in DEGREES (see ``trigonometics.py`` channel hints and
# ``curve_editor.py``'s ``2 * pi / 360.0 * frequency`` scaling). Picked so
# that with ``curvesel = SIN`` and a linear ramp of ``value`` from 0 to 1,
# the fixture traces one full sine wave spanning the full normalized
# [0, 1] DMX range: ``0.5 * sin((v + 0) * 360 deg) + 0.5``.
_DEFAULT_FACTOR_INNER = 360.0
_DEFAULT_FACTOR_OUTER = 0.5
_DEFAULT_PHASE = 0.0
_DEFAULT_OFFSET = 0.5

_DEFAULT_FACTOR_INNER_STR = str(_DEFAULT_FACTOR_INNER)
_DEFAULT_FACTOR_OUTER_STR = str(_DEFAULT_FACTOR_OUTER)
_DEFAULT_PHASE_STR = str(_DEFAULT_PHASE)
_DEFAULT_OFFSET_STR = str(_DEFAULT_OFFSET)


@dataclass(slots=True)
class PositionProperty(Property):
    """Pan and tilt plus their curve selector + trig-filter parameter channels.

    The curve-selector channels are discrete (:attr:`ChannelSpec.discrete`)
    and the base :meth:`Property.generate_requests` picks
    :attr:`TransferFunction.EDGE` for them automatically so interpolating
    between e.g. ``CURVE_DIRECT`` and ``CURVE_COS`` never passes through
    ``CURVE_SIN`` mid-step.

    ``factor_inner`` / ``factor_outer`` / ``phase`` / ``offset`` feed the
    ``TrigonometricSin`` / ``TrigonometricCos`` filter inputs inside the
    position postprocess chain, so a cue can drive the sine wave's
    frequency, amplitude, phase and DC offset per step. The defaults
    (``factor_inner = 2π``, ``factor_outer = 0.5``, ``offset = 0.5``) make
    a linear ``value`` ramp 0 → 1 trace exactly one full sine cycle spanning
    the normalised [0, 1] DMX range when ``curvesel`` picks the SIN or COS
    branch.
    """

    pan_value: float = 0.0
    pan_curvesel: int = CURVE_DIRECT
    pan_factor_inner: float = _DEFAULT_FACTOR_INNER
    pan_factor_outer: float = _DEFAULT_FACTOR_OUTER
    pan_phase: float = _DEFAULT_PHASE
    pan_offset: float = _DEFAULT_OFFSET
    tilt_value: float = 0.0
    tilt_curvesel: int = CURVE_DIRECT
    tilt_factor_inner: float = _DEFAULT_FACTOR_INNER
    tilt_factor_outer: float = _DEFAULT_FACTOR_OUTER
    tilt_phase: float = _DEFAULT_PHASE
    tilt_offset: float = _DEFAULT_OFFSET
    transition: TransferFunction = TransferFunction.LINEAR

    @property
    def channel_specs(self) -> tuple[ChannelSpec, ...]:
        """Return the pan/tilt value, curve-selector and trig-parameter channel specs.

        ``pan_curvesel`` / ``tilt_curvesel`` are 8-bit to match fish's native
        ``FILTER_SWITCH_FLOAT``'s uint8 ``select`` input (the Python
        ``_SwitchBase`` type declaration lies here — see the regression test
        ``test_8bit_spec_gets_8bit_preview_const`` for the fish-side error).
        """
        return (
            ChannelSpec(name=_PAN_VALUE, data_type=DataType.DT_DOUBLE),
            ChannelSpec(name=_PAN_CURVESEL, data_type=DataType.DT_8_BIT, discrete=True),
            ChannelSpec(name=_PAN_FACTOR_INNER, data_type=DataType.DT_DOUBLE,
                        default_value=_DEFAULT_FACTOR_INNER_STR),
            ChannelSpec(name=_PAN_FACTOR_OUTER, data_type=DataType.DT_DOUBLE,
                        default_value=_DEFAULT_FACTOR_OUTER_STR),
            ChannelSpec(name=_PAN_PHASE, data_type=DataType.DT_DOUBLE,
                        default_value=_DEFAULT_PHASE_STR),
            ChannelSpec(name=_PAN_OFFSET, data_type=DataType.DT_DOUBLE,
                        default_value=_DEFAULT_OFFSET_STR),
            ChannelSpec(name=_TILT_VALUE, data_type=DataType.DT_DOUBLE),
            ChannelSpec(name=_TILT_CURVESEL, data_type=DataType.DT_8_BIT, discrete=True),
            ChannelSpec(name=_TILT_FACTOR_INNER, data_type=DataType.DT_DOUBLE,
                        default_value=_DEFAULT_FACTOR_INNER_STR),
            ChannelSpec(name=_TILT_FACTOR_OUTER, data_type=DataType.DT_DOUBLE,
                        default_value=_DEFAULT_FACTOR_OUTER_STR),
            ChannelSpec(name=_TILT_PHASE, data_type=DataType.DT_DOUBLE,
                        default_value=_DEFAULT_PHASE_STR),
            ChannelSpec(name=_TILT_OFFSET, data_type=DataType.DT_DOUBLE,
                        default_value=_DEFAULT_OFFSET_STR),
        )

    def channel_values(self) -> dict[str, float | int]:
        """Return the authored pan/tilt + curve-selector + trig-parameter values."""
        return {
            _PAN_VALUE: float(self.pan_value),
            _PAN_CURVESEL: int(self.pan_curvesel),
            _PAN_FACTOR_INNER: float(self.pan_factor_inner),
            _PAN_FACTOR_OUTER: float(self.pan_factor_outer),
            _PAN_PHASE: float(self.pan_phase),
            _PAN_OFFSET: float(self.pan_offset),
            _TILT_VALUE: float(self.tilt_value),
            _TILT_CURVESEL: int(self.tilt_curvesel),
            _TILT_FACTOR_INNER: float(self.tilt_factor_inner),
            _TILT_FACTOR_OUTER: float(self.tilt_factor_outer),
            _TILT_PHASE: float(self.tilt_phase),
            _TILT_OFFSET: float(self.tilt_offset),
        }
