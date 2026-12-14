"""Post processing helper."""

import xml.etree.ElementTree as ET
from logging import getLogger

from model import Filter
from model.filter import DataType, FilterTypeEnumeration

logger = getLogger(__name__)

# Matches the id ``filter_serialization`` uses for its ``str(DT_8_BIT) + "val0"``
# default constant, so a scene that needs this filter for a universe-output
# fallback and for a normal filter default re-uses the same instance.
_ZERO_8BIT_CONSTANT_ID = "const8bitval0"

# (float->Nbit range adapter, Nbit->float adapter, native-int max) triples used
# by the roundtrip elimination pass to pattern-match the two canonical chains
# the dimmer / colour brightness mixins emit around a float source.
_FLOAT_ROUNDTRIP_PAIRS: tuple[tuple[int, int, str], ...] = (
    (
        FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_8BIT_RANGE,
        FilterTypeEnumeration.FILTER_TYPE_ADAPTER_8BIT_TO_FLOAT,
        "255",
    ),
    (
        FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_16BIT_RANGE,
        FilterTypeEnumeration.FILTER_TYPE_ADAPTER_16BIT_TO_FLOAT,
        "65535",
    ),
)


class SceneOptimizerModule:
    """Post-processing helper for a single scene.

    This class collects information during scene construction and
    applies optimizations such as filter substitution or aggregation
    of universe filters.
    """

    def __init__(self, replacing_enabled: bool) -> None:
        """Initialize the scene optimizer.

        Args:
            replacing_enabled: Whether substitution of filters is allowed.

        """
        self._replacing_enabled = replacing_enabled
        self.channel_override_dict: dict[str, str] = {}
        self.channel_link_list: list[tuple[Filter, ET.SubElement]] = []
        self._global_time_input_filter: Filter | None = None
        self._main_brightness_input_filter: Filter | None = None
        self._universe_filter_dict: dict[str, list[tuple[str, str, str]]] = {}
        self._first_universe_filter_id: dict[str, str] = {}
        # Default constants ``_emplace_universe_filters`` needs filter_serialization
        # to materialise so the aggregator's unwired fallbacks resolve. Keyed by
        # DataType so the normal defaults pass can merge them with its own
        # ``default_nodes`` and emit the shared constant filter exactly once.
        self.extra_default_values: dict[DataType, list[str]] = {}

    def _substitute_universe_filter(self, f: Filter) -> None:
        """Register a universe filter for later aggregation.

        Updates the internal dictionary of universe filters with the given filters configuration.
        Each entry is a tuple of ``(input_channel_name, universe_channel, foreign_output_channel)``.

        Args:
            f: The universe filter to register.

        """
        universe_id = f.filter_configurations["universe"]
        fde = self._universe_filter_dict.get(universe_id)
        if not fde:
            fde = []
            self._universe_filter_dict[universe_id] = fde
        for k, v in f.filter_configurations.items():
            if k == "universe":
                continue
            fde.append((f"{f.filter_id}__{k}", v, str(f.channel_links.get(k))))
        self._first_universe_filter_id[universe_id] = f.filter_id

    def filter_was_substituted(self, f: Filter) -> bool:
        """Check whether a filter can be substituted.

        If the filter can be replaced by an equivalent filter already present in the scene, the substitution dictionary
        is updated and ``True`` is returned. Otherwise, the filter is kept.

        Args:
            f: The filter to check.

        Returns:
            True if the filter was substituted and should not be placed again. False otherwise.

        """
        match f.filter_type:
            # TODO expand this by also reduce constants with the same value
            case FilterTypeEnumeration.FILTER_TYPE_TIME_INPUT:
                if len(f.out_data_types) == 0:
                    f.out_data_types["value"] = DataType.DT_DOUBLE
                if self._global_time_input_filter is not None:
                    self._fill_ch_sub_dict(f, self._global_time_input_filter)
                    return True

                self._global_time_input_filter = f
                return False
            case FilterTypeEnumeration.FILTER_TYPE_MAIN_BRIGHTNESS:
                if len(f.out_data_types) == 0:
                    f.out_data_types["brightness"] = DataType.DT_16_BIT
                if self._main_brightness_input_filter is not None:
                    self._fill_ch_sub_dict(f, self._main_brightness_input_filter)
                    return True

                self._main_brightness_input_filter = f
                return False
            case FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT:
                self._substitute_universe_filter(f)
                return True
            case _:
                return False

    def _fill_ch_sub_dict(self, f: Filter, substitution_filter: Filter) -> None:
        """Populate the substitution dictionary with channel mappings.

        Args:
            f: The filter to be substituted.
            substitution_filter: The filter that replaces ``f``.

        Raises:
            ValueError: If the filters are of different type, virtual, or belong to different scenes.

        """
        if f.filter_type != substitution_filter.filter_type:
            raise ValueError("Cannot substitute two filters of different type.")
        if f.is_virtual_filter:
            raise ValueError("Cannot substitute virtual filters.")
        if f.scene != substitution_filter.scene:
            raise ValueError("Cannot substitute a filter with one from another scene.")
        logger.debug(
            "Substituted filter %s with %s in scene %s.", f.filter_id, substitution_filter.filter_id, f.scene.scene_id
        )
        for output_channel_name in f.out_data_types:
            self.channel_override_dict[f"{f.filter_id}:{output_channel_name}"] = (
                f"{substitution_filter.filter_id}:{output_channel_name}"
            )

    def _emplace_universe_filters(self, scene_element: ET.Element) -> None:
        """Insert aggregated universe filters into the scene XML.

        Universe-output channels the user left unwired get bound to a
        zero 8-bit constant so fish can still schedule the aggregated
        filter. Without this fallback, every unlinked DMX slot shows up
        as an unresolved dependency and the whole scene fails to load.
        The actual constant filter is materialised by the defaults pass
        in ``filter_serialization``; here we just track that the pass
        has to emit it.

        Args:
            scene_element: The XML element representing the scene.

        """
        for universe, channel_list in self._universe_filter_dict.items():
            filter_config_parameters = {"universe": universe}
            channel_mappings = {}
            for channel_mapping in channel_list:
                filter_input_channel, universe_channel, foreign_filter_output_channel = channel_mapping
                filter_config_parameters[filter_input_channel] = str(int(universe_channel) - 1)
                if foreign_filter_output_channel in self.channel_override_dict:
                    foreign_filter_output_channel = self.channel_override_dict.get(foreign_filter_output_channel)
                if foreign_filter_output_channel in (None, "None", ""):
                    foreign_filter_output_channel = f"{_ZERO_8BIT_CONSTANT_ID}:value"
                    bucket = self.extra_default_values.setdefault(DataType.DT_8_BIT, [])
                    if "0" not in bucket:
                        bucket.append("0")
                channel_mappings[filter_input_channel] = foreign_filter_output_channel
            filter_element = ET.SubElement(
                scene_element,
                "filter",
                attrib={
                    "id": str(self._first_universe_filter_id[universe]),
                    "type": str(FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT),
                    "pos": "0,0",
                },
            )
            for param_k, param_v in filter_config_parameters.items():
                ET.SubElement(
                    filter_element,
                    "filterConfiguration",
                    {
                        "name": str(param_k),
                        "value": str(param_v),
                    },
                )
            for input_ch, output_ch in channel_mappings.items():
                ET.SubElement(
                    filter_element,
                    "channellink",
                    attrib={
                        "input_channel_id": str(input_ch),
                        "output_channel_id": str(output_ch),
                    },
                )

    def _resolve_source(self, source: str | None) -> str | None:
        """Chase ``channel_override_dict`` so cascaded substitutions compose.

        Previously-registered substitutions (time input, main brightness) must be
        honoured when we look at an adapter's input, otherwise the rewrite for an
        eliminated triplet would point downstream consumers at a filter that is
        itself about to be replaced.

        Args:
            source: A ``"filter_id:port"`` reference or ``None``.

        Returns:
            The transitively-resolved reference, or ``None`` if ``source`` was
            falsy.

        """
        if not source:
            return source
        seen: set[str] = set()
        while source in self.channel_override_dict and source not in seen:
            seen.add(source)
            source = self.channel_override_dict[source]
        return source

    @staticmethod
    def _param(filter_: Filter, key: str, default: str) -> str:
        """Return an initial parameter as a string, falling back to ``default``."""
        return filter_.initial_parameters.get(key, default)

    def _eliminate_redundant_float_roundtrips(self, scene_element: ET.Element) -> None:
        """Collapse float→Nbit→float adapter chains that compose to identity.

        When a float-valued filter (e.g. a property-cue ``brightness`` output) is
        wired to a filter whose input is 8-bit / 16-bit, ``_insert_type_adapter``
        in ``scene_setup`` drops in a ``FLOAT_TO_NBIT_RANGE`` (A). If the 8-/16-bit
        consumer is a brightness mixin, its own virtual-filter expansion emits a
        ``NBIT_TO_FLOAT`` (B) followed by a ``FLOAT_TO_FLOAT_RANGE`` (C) that
        normalises the raw int back to [0, 1]. A → B → C is an identity (modulo
        quantisation) and costs fish three per-tick evaluations per DMX slot.

        This pass rewires the first downstream consumer of C to A's input source,
        drops B and C, and drops A as well when every consumer it had was
        eliminated in the same way.

        Args:
            scene_element: The scene XML element; eliminated ``<filter>`` nodes
                are removed from it in place.

        """
        if not self._replacing_enabled or not self.channel_link_list:
            return

        by_id: dict[str, tuple[Filter, ET.SubElement]] = {
            entry[0].filter_id: entry for entry in self.channel_link_list
        }

        # Map each "src_filter:port" to the set of (consumer_filter_id, input_port)
        # pairs that read from it. Built once up front; dropping a filter is tracked
        # separately in ``to_remove`` so the map stays correct while we iterate.
        consumers: dict[str, list[tuple[str, str]]] = {}
        for filter_, _ in self.channel_link_list:
            for input_port, source in filter_.channel_links.items():
                if not source:
                    continue
                consumers.setdefault(source, []).append((filter_.filter_id, input_port))

        a_to_pair: dict[int, int] = {a_type: b_type for a_type, b_type, _ in _FLOAT_ROUNDTRIP_PAIRS}
        pair_max_out: dict[int, str] = {a_type: max_val for a_type, _, max_val in _FLOAT_ROUNDTRIP_PAIRS}

        to_remove: set[str] = set()
        # Track per-A how many of its consumers we eliminated so we can drop A
        # itself at the end iff every consumer went away.
        a_consumers_eliminated: dict[str, int] = {}

        for b_entry in list(self.channel_link_list):
            b_filter, _ = b_entry
            if b_filter.filter_id in to_remove:
                continue
            if b_filter.filter_type not in a_to_pair.values():
                continue

            b_input = self._resolve_source(b_filter.channel_links.get("value_in", ""))
            if not b_input or ":" not in b_input:
                continue
            a_id = b_input.split(":", 1)[0]
            a_entry = by_id.get(a_id)
            if a_entry is None:
                continue
            a_filter = a_entry[0]
            if a_to_pair.get(a_filter.filter_type) != b_filter.filter_type:
                continue

            # A's input bounds default to [0, 1] and output bounds default to
            # [0, 255] / [0, 65535]. Non-default input bounds would mean the
            # float source is not in [0, 1] and the roundtrip would legitimately
            # clip/scale -- so bail out.
            max_out = pair_max_out[a_filter.filter_type]
            a_lo_in = self._param(a_filter, "lower_bound_in", "0")
            a_hi_in = self._param(a_filter, "upper_bound_in", "1")
            a_lo_out = self._param(a_filter, "lower_bound_out", "0")
            a_hi_out = self._param(a_filter, "upper_bound_out", max_out)
            a_limit = self._param(a_filter, "limit_range", "0")
            if a_limit != "0":
                continue

            source_ref = self._resolve_source(a_filter.channel_links.get("value_in"))
            if not source_ref:
                continue

            b_consumers = [
                (cid, port) for cid, port in consumers.get(f"{b_filter.filter_id}:value", [])
                if cid not in to_remove
            ]

            # Triplet: single downstream FLOAT_TO_FLOAT_RANGE whose bounds invert A's.
            triplet_ok = False
            c_filter_id: str | None = None
            if len(b_consumers) == 1:
                c_id, c_port = b_consumers[0]
                c_entry = by_id.get(c_id)
                if (
                    c_entry is not None
                    and c_entry[0].filter_type == FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_FLOAT_RANGE
                    and c_port == "value_in"
                ):
                    c_filter = c_entry[0]
                    c_lo_in = self._param(c_filter, "lower_bound_in", "0")
                    c_hi_in = self._param(c_filter, "upper_bound_in", "1")
                    c_lo_out = self._param(c_filter, "lower_bound_out", "0")
                    c_hi_out = self._param(c_filter, "upper_bound_out", "1")
                    c_limit = self._param(c_filter, "limit_range", "0")
                    if (
                        c_limit == "0"
                        and _num_eq(c_lo_in, a_lo_out)
                        and _num_eq(c_hi_in, a_hi_out)
                        and _num_eq(c_lo_out, a_lo_in)
                        and _num_eq(c_hi_out, a_hi_in)
                    ):
                        triplet_ok = True
                        c_filter_id = c_filter.filter_id

            if triplet_ok and c_filter_id is not None:
                self.channel_override_dict[f"{c_filter_id}:value"] = source_ref
                to_remove.add(b_filter.filter_id)
                to_remove.add(c_filter_id)
                a_consumers_eliminated[a_id] = a_consumers_eliminated.get(a_id, 0) + 1
                continue

            # Pair-only: A must use the class defaults (its float output range
            # equals the native int range the NBIT_TO_FLOAT reads) and every
            # downstream consumer of B must be able to accept ``source_ref``
            # directly without a change in semantics. The only case we can
            # certify here is "all consumers of B are also triplets whose Cs we
            # just eliminated", which never happens in the same iteration, so
            # fall back to requiring A's defaults + at least one consumer that
            # reads a raw float (we can't know for sure, so stay conservative
            # and only strip when A uses exactly the class defaults AND B has
            # consumers that are themselves range adapters fed only by B -- too
            # restrictive to be useful today, so skip).
            if not b_consumers:
                # B is dead code already -- drop it (and let A drop if orphaned).
                to_remove.add(b_filter.filter_id)
                a_consumers_eliminated[a_id] = a_consumers_eliminated.get(a_id, 0) + 1

        # Drop A whenever every consumer it originally had got eliminated.
        for a_id, eliminated_count in a_consumers_eliminated.items():
            original_consumers = consumers.get(f"{a_id}:value", [])
            if len(original_consumers) == eliminated_count:
                to_remove.add(a_id)

        if not to_remove:
            return

        kept: list[tuple[Filter, ET.SubElement]] = []
        for filter_, element in self.channel_link_list:
            if filter_.filter_id in to_remove:
                scene_element.remove(element)
                logger.debug(
                    "Removed redundant float-roundtrip adapter %s (type %d) in scene %s.",
                    filter_.filter_id,
                    filter_.filter_type,
                    filter_.scene.scene_id if filter_.scene is not None else "<unknown>",
                )
            else:
                kept.append((filter_, element))
        self.channel_link_list = kept

    def wrap_up(self, scene_element: ET.Element) -> None:
        """Finalize and apply staged optimizations.

        This method must be called once all filters have been processed
        in order to write the aggregated results into the scene.

        Args:
            scene_element: The XML element representing the scene.

        """
        self._eliminate_redundant_float_roundtrips(scene_element)
        self._emplace_universe_filters(scene_element)


def _num_eq(a: str, b: str) -> bool:
    """Compare two numeric strings by value so ``"0"`` matches ``"0.0"``."""
    try:
        return float(a) == float(b)
    except (TypeError, ValueError):
        return a == b
