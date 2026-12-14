"""Editor node for :class:`model.virtual_filters.universe_vfilter.UniverseVFilter`."""

from __future__ import annotations

from typing import TYPE_CHECKING, override

from model.filter import DataType, FilterTypeEnumeration
from model.virtual_filters.universe_vfilter import UniverseVFilter
from view.show_mode.editor.nodes.base.filternode import FilterNode

if TYPE_CHECKING:
    from model import Filter, Scene


class UniverseVFilterNode(FilterNode):
    """Filter node that surfaces the fixture-driven virtual universe output."""

    nodeName = "UniverseVFilter"  # noqa: N815 pyqtgraph node library key

    def __init__(self, model: Filter | Scene, name: str) -> None:
        """Construct the node and seed channel hints from the current fixture plan."""
        super().__init__(
            model=model,
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            name=name,
        )
        self._apply_channel_hints()

    @override
    def update_node_after_settings_changed(self) -> None:
        """Re-derive terminals (base class) then re-populate channel hints."""
        super().update_node_after_settings_changed()
        self._apply_channel_hints()

    def _apply_channel_hints(self) -> None:
        """Annotate each input terminal with the expected value range and default."""
        self.channel_hints = {}
        if not isinstance(self.filter, UniverseVFilter):
            return
        plan = self.filter._build_plan()
        if plan is None:
            return
        for spec in plan.virtual_inputs:
            hint = _range_hint(spec.data_type)
            if spec.has_default and spec.default_payload is not None:
                hint = f"{hint} [default: {spec.default_payload}]"
            else:
                hint = f"{hint} [required]"
            self.channel_hints[spec.name] = hint


def _range_hint(data_type: DataType) -> str:
    """Short, user-facing value-range string for a given data type."""
    if data_type == DataType.DT_8_BIT:
        return " [0-255]"
    if data_type == DataType.DT_16_BIT:
        return " [0-65535]"
    if data_type == DataType.DT_DOUBLE:
        return " [0.0-1.0]"
    if data_type == DataType.DT_COLOR:
        return " [HSI]"
    return ""
