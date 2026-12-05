"""Universe-output virtual filter driven by a patched fixture UUID.

Stores only the fixture UUID and expands into the full universe-output + adapter
chain at serialization time via :func:`controller.show_manipulation.fixture_to_filter.build_fixture_filter_graph`.
Unconnected inputs are either driven by an injected constant (OFL-derived or semantic
default), delegated to the adapter's own fallback, or silently dropped so the downstream
universe filter never advertises a dangling terminal.

Adapter configuration overrides are stored on the v-filter under
``adapter__<relative_id>__<key>`` keys so the universe-output's wiring survives
re-serialisation.
"""

from __future__ import annotations

from logging import getLogger
from typing import TYPE_CHECKING, override

from model.filter import DataType, Filter, FilterTypeEnumeration, VirtualFilter

if TYPE_CHECKING:
    from controller.show_manipulation.fixture_to_filter import FixtureFilterGraph, VirtualInputSpec
    from model import Scene

logger = getLogger(__name__)


_CONSTANT_TYPE_BY_DATA_TYPE: dict[DataType, int] = {
    DataType.DT_8_BIT: FilterTypeEnumeration.FILTER_CONSTANT_8BIT,
    DataType.DT_16_BIT: FilterTypeEnumeration.FILTER_CONSTANT_16_BIT,
    DataType.DT_DOUBLE: FilterTypeEnumeration.FILTER_CONSTANT_FLOAT,
    DataType.DT_COLOR: FilterTypeEnumeration.FILTER_CONSTANT_COLOR,
}

ADAPTER_CONFIG_PREFIX = "adapter__"
"""Shared prefix for per-adapter configuration overrides stored on the v-filter."""


class UniverseVFilter(VirtualFilter):
    """Virtual universe output filter bound to a single patched fixture."""

    def __init__(
        self,
        scene: Scene,
        filter_id: str,
        pos: tuple[int, int] | tuple[float, float] | None = None,
    ) -> None:
        """Instantiate the v-filter. ``fixture-uuid`` is set via filter_configurations."""
        super().__init__(scene, filter_id, FilterTypeEnumeration.VFILTER_UNIVERSE, pos=pos)

    @override
    def _rebuild_io(self) -> None:
        """Derive the per-fixture input signature from the current UUID.

        Resets I/O to empty first so a UUID change (e.g. after the fixture is re-patched)
        cleanly reshapes the terminals. When no fixture is bound, the v-filter is left
        inert: no terminals, no outputs, and :meth:`instantiate_filters` emits nothing.
        """
        self._in_data_types = {}
        self._out_data_types = {}
        self._default_values = {}
        self._gui_update_keys = {}
        self._filter_configurations.setdefault("fixture-uuid", "")
        plan = self._build_plan()
        if plan is None:
            return
        for spec in plan.virtual_inputs:
            self._in_data_types[spec.name] = spec.data_type
            if spec.has_default and spec.default_payload is not None:
                self._default_values[spec.name] = spec.default_payload

    @override
    def resolve_output_port_id(self, virtual_port_id: str) -> str | None:
        """Universe output exposes no output ports."""
        return None

    @override
    def instantiate_filters(self, filter_list: list[Filter]) -> None:
        """Expand into the universe-output + adapter chain and wire inputs.

        For each virtual input: connected → forward the channel link into the adapter /
        universe-filter terminal. Unconnected + delegated-to-adapter → leave it, the
        downstream v-filter adapter materialises its own fallback. Unconnected + has
        default → emit a constant filter carrying the default and wire it in.
        Unconnected + no default + no delegation → prune the adapter and strip the
        matching universe-filter terminal so the serialized output stays clean.
        """
        plan = self._build_plan()
        if plan is None:
            return

        for spec in plan.virtual_inputs:
            source = self.channel_links.get(spec.name) or ""
            if source:
                self._wire_spec(plan, spec, source)
                continue
            if spec.delegate_default_to_adapter:
                # Downstream adapter handles its own default; leave the port unconnected
                # so the adapter's instantiate_filters picks up its fallback path.
                continue
            if spec.has_default and spec.default_payload is not None:
                constant = self._build_default_constant(spec)
                filter_list.append(constant)
                self._wire_spec(plan, spec, f"{constant.filter_id}:value")
                continue
            self._drop_spec(plan, spec)

        filter_list.extend(plan.auxiliary_filters)
        filter_list.append(plan.universe_filter)

    def get_adapter_configs(self, adapter_relative_id: str) -> dict[str, str]:
        """Return the stored config overrides for the given adapter, prefix-stripped."""
        prefix = f"{ADAPTER_CONFIG_PREFIX}{adapter_relative_id}__"
        return {
            key[len(prefix):]: value
            for key, value in self._filter_configurations.items()
            if key.startswith(prefix)
        }

    def set_adapter_configs(self, adapter_relative_id: str, configs: dict[str, str]) -> None:
        """Replace this adapter's config block. Also strips any stale keys first."""
        self.reset_adapter_configs(adapter_relative_id)
        prefix = f"{ADAPTER_CONFIG_PREFIX}{adapter_relative_id}__"
        for key, value in configs.items():
            self._filter_configurations[f"{prefix}{key}"] = value
        self._rebuild_io()

    def reset_adapter_configs(self, adapter_relative_id: str) -> None:
        """Drop every stored override for this adapter. Builder defaults re-apply."""
        prefix = f"{ADAPTER_CONFIG_PREFIX}{adapter_relative_id}__"
        for key in [k for k in self._filter_configurations if k.startswith(prefix)]:
            del self._filter_configurations[key]
        self._rebuild_io()

    def _collect_adapter_configs(self) -> dict[str, dict[str, str]]:
        """Group ``adapter__<id>__<key>`` configs into ``{id: {key: value, ...}}``."""
        result: dict[str, dict[str, str]] = {}
        for key, value in self._filter_configurations.items():
            if not key.startswith(ADAPTER_CONFIG_PREFIX):
                continue
            rest = key[len(ADAPTER_CONFIG_PREFIX):]
            if "__" not in rest:
                continue
            relative_id, config_key = rest.split("__", 1)
            result.setdefault(relative_id, {})[config_key] = value
        return result

    def _build_plan(self) -> FixtureFilterGraph | None:
        """Resolve the bound fixture and build its filter graph; None if unbound."""
        # Deferred import avoids a module-import cycle between the controller layer
        # (fixture_to_filter imports Filter via model) and this model-layer v-filter.
        from controller.show_manipulation.fixture_to_filter import build_fixture_filter_graph

        fixture_id = self._filter_configurations.get("fixture-uuid", "")
        if not fixture_id or self._scene is None:
            return None
        fixture = self._scene.board_configuration.get_fixture(fixture_id)
        if fixture is None:
            return None
        return build_fixture_filter_graph(
            fixture=fixture,
            scene=self._scene,
            filter_id_prefix=f"{self._filter_id}__",
            adapter_configs=self._collect_adapter_configs(),
        )

    def _wire_spec(self, plan: FixtureFilterGraph, spec: VirtualInputSpec, source: str) -> None:
        """Set ``target_filter_id.channel_links[target_port] = source`` in the plan."""
        target_filter = self._find_filter_by_id(plan, spec.target_filter_id)
        if target_filter is None:
            logger.warning(
                "UniverseVFilter %s: wiring spec %s skipped — target filter %s not in plan",
                self._filter_id,
                spec.name,
                spec.target_filter_id,
            )
            return
        target_filter.channel_links[spec.target_port] = source

    def _drop_spec(self, plan: FixtureFilterGraph, spec: VirtualInputSpec) -> None:
        """Remove the adapter chain and universe terminals that back this spec.

        Protects shared adapters (e.g. a 16-bit splitter feeding both halves of a
        pan/tilt pair) by only pruning aux filters whose id is not referenced by any
        remaining spec.
        """
        remaining_aux_refs: set[str] = set()
        for other in plan.virtual_inputs:
            if other is spec:
                continue
            for aux_id in other.aux_filters_if_dropped:
                remaining_aux_refs.add(aux_id)

        aux_to_remove: set[str] = set()
        for aux_id in spec.aux_filters_if_dropped:
            if aux_id in remaining_aux_refs:
                continue
            aux_to_remove.add(aux_id)

        if aux_to_remove:
            plan.auxiliary_filters[:] = [
                f for f in plan.auxiliary_filters if f.filter_id not in aux_to_remove
            ]

        for channel_name in spec.universe_channels_if_dropped:
            # Drop the ``channel_links`` entry first so :class:`UniverseOutput._rebuild_io`
            # does not leave behind a dangling link after we strip the configuration key.
            plan.universe_filter.channel_links.pop(channel_name, None)
            plan.universe_filter.filter_configurations.pop(channel_name, None)
            # UniverseOutput._rebuild_io only ever adds terminals, never removes them, so
            # the stale in_data_types / default_values entry survives unless we prune it
            # by hand here.
            plan.universe_filter._in_data_types.pop(channel_name, None)
            plan.universe_filter._default_values.pop(channel_name, None)

    def _build_default_constant(self, spec: VirtualInputSpec) -> Filter:
        """Build a ``FILTER_CONSTANT_*`` carrying ``spec.default_payload`` as ``value``."""
        from model.filters.factory import construct_filter_instance

        filter_type = _CONSTANT_TYPE_BY_DATA_TYPE.get(spec.data_type, FilterTypeEnumeration.FILTER_CONSTANT_8BIT)
        return construct_filter_instance(
            scene=self._scene,
            filter_id=f"{self._filter_id}__default_{spec.name}",
            filter_type=filter_type,
            initial_parameters={"value": spec.default_payload or "0"},
        )

    @staticmethod
    def _find_filter_by_id(plan: FixtureFilterGraph, filter_id: str) -> Filter | None:
        if plan.universe_filter.filter_id == filter_id:
            return plan.universe_filter
        for f in plan.auxiliary_filters:
            if f.filter_id == filter_id:
                return f
        return None
