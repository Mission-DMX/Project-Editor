"""write fixture to file."""

from __future__ import annotations

from dataclasses import dataclass, field
from logging import getLogger
from typing import TYPE_CHECKING, Union

from model import Filter
from model.filter import DataType, FilterTypeEnumeration
from model.filters.factory import construct_filter_instance
from model.ofl.fixture import ColorSupport, UsedFixture
from model.ofl.ofl_fixture import CapabilityType
from model.patching.fixture_channel import FixtureChannel, FixtureChannelType
from model.scene import FilterPage
from model.virtual_filters.range_adapters import DimmerGlobalBrightnessMixinVFilter

if TYPE_CHECKING:
    from model import Scene

logger = getLogger(__name__)

_additional_filter_depth = 100.0
_filter_channel_height = 35.0

_PAN_TILT_MASK = FixtureChannelType.PAN | FixtureChannelType.TILT
_COLOR_MASK = (
    FixtureChannelType.RED
    | FixtureChannelType.GREEN
    | FixtureChannelType.BLUE
    | FixtureChannelType.WHITE
    | FixtureChannelType.AMBER
    | FixtureChannelType.UV
)


@dataclass
class VirtualInputSpec:
    """Describes one v-filter input port and how it wires into the generated graph.

    A spec maps a single virtual-filter input port name onto the real filter + port that
    should receive the v-filter's connected source (or an injected default constant).

    ``universe_channels_if_dropped`` and ``aux_filters_if_dropped`` are the ids that must
    be cleaned out of the generated graph if the input is both unconnected and has no
    default, so the universe filter never carries a dangling terminal.
    """

    name: str
    data_type: DataType
    has_default: bool
    default_payload: str | None
    target_filter_id: str
    target_port: str
    universe_channels_if_dropped: list[str] = field(default_factory=list)
    aux_filters_if_dropped: list[str] = field(default_factory=list)


@dataclass
class FixtureFilterGraph:
    """Result of :func:`build_fixture_filter_graph`.

    ``universe_filter`` is the top-level :attr:`FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT`
    filter whose configuration holds all DMX channel indices for the fixture.
    ``auxiliary_filters`` are the colour / pan-tilt / dimmer adapters already wired to
    the universe filter via ``universe_filter.channel_links``. ``virtual_inputs``
    describes the port signature that a :class:`UniverseVFilter` should expose, in the
    order they appear in the fixture.
    """

    universe_filter: Filter
    auxiliary_filters: list[Filter]
    virtual_inputs: list[VirtualInputSpec]

    def all_filters(self) -> list[Filter]:
        """Return every generated filter in creation order."""
        return [*self.auxiliary_filters, self.universe_filter]


def _has_type(channel: FixtureChannel | None, type_mask: FixtureChannelType) -> bool:
    """Return True if ``channel`` is set and advertises at least one of the given channel types."""
    if channel is None:
        return False
    return bool(channel.type & type_mask)


def _is_fine(channel: FixtureChannel | None) -> bool:
    """Return True if ``channel`` is the fine-resolution companion of a coarse channel.

    Prefers the structural signal carried by ``FixtureChannel.is_fine`` (derived from the OFL
    ``fineChannelAliases`` lookup). When the channel has no template — e.g. matrix-expanded
    channels that are not individually listed in ``availableChannels`` — we fall back to the
    "fine" substring heuristic on the channel name.
    """
    if channel is None:
        return False
    if channel.channel_template is not None:
        return channel.is_fine
    return "fine" in (channel.name or "").lower()


def _channel_at(fixture: UsedFixture, index: int) -> FixtureChannel | None:
    """Return the channel at ``index`` or None if the index is out of range."""
    if index < 0 or index >= fixture.channel_length:
        return None
    return fixture.get_fixture_channel(index)


def _sanitize_name(input_: str | dict | None) -> str:
    """Convert the given channel name into a key that is safe to use in filter names and links.

    Args:
        input_: the channel name to sanitize; channel macros in their dict form are unpacked

    Returns:
        the sanitized channel name or a placeholder if no channel name could be extracted

    """
    original_input = input_
    if isinstance(input_, dict):
        input_ = input_.get("insert")
    if input_ is None:
        logger.error("Did not extract a channel name while creating fixture filters. Got: %r", original_input)
        return "_unknown_channel"
    if input_ == "universe":
        return "_universe_channel"
    return input_.replace(" ", "_").replace("/", "_").replace("\\", "_")


def _resolve_channel_default_dmx(channel: FixtureChannel) -> int | None:
    """Resolve a channel's default DMX byte from its OFL template.

    Returns ``None`` when the template is missing or the ``defaultValue`` cannot be parsed
    into an 8-bit value. Callers decide whether to fall back to a semantic default
    (white / open / 100%) or drop the channel.
    """
    template = channel.channel_template if channel is not None else None
    if template is None:
        return None
    raw = template.defaultValue
    if isinstance(raw, int):
        return max(0, min(255, raw))
    if isinstance(raw, str):
        text = raw.strip()
        if text.endswith("%"):
            try:
                pct = float(text[:-1])
            except ValueError:
                return None
            return max(0, min(255, round(pct * 255 / 100)))
        try:
            return max(0, min(255, int(text)))
        except ValueError:
            return None
    return None


def _resolve_shutter_open_dmx(channel: FixtureChannel) -> int | None:
    """Return the DMX midpoint of a ``ShutterStrobe`` "Open" capability, else None."""
    if channel is None or channel.channel_template is None:
        return None
    for capability in channel.channel_template.get_capabilities():
        if capability.type != CapabilityType.SHUTTER_STROBE:
            continue
        if capability.capabilityProperties.get("shutterEffect") == "Open":
            lo, hi = capability.dmxRange
            return max(0, min(255, (lo + hi) // 2))
    return None


def _default_dmx_for_channel(channel: FixtureChannel) -> int | None:
    """Full fallback chain for a single channel's default DMX byte.

    Precedence (per plan): OFL ``defaultValue`` wins. When that is unset or unparsable,
    colour / shutter / intensity channels fall back to white / open / 100% respectively.
    Everything else returns ``None`` so the universe terminal is dropped when the
    corresponding v-filter input is unconnected.
    """
    explicit = _resolve_channel_default_dmx(channel)
    if explicit is not None:
        return explicit
    if _has_type(channel, FixtureChannelType.INTENSITY):
        return 255
    if _has_type(channel, _COLOR_MASK):
        return 255
    shutter_open = _resolve_shutter_open_dmx(channel)
    if shutter_open is not None:
        return shutter_open
    return None


def build_fixture_filter_graph(
    fixture: UsedFixture,
    scene: Scene,
    filter_id_prefix: str,
) -> FixtureFilterGraph:
    """Build the universe-output + adapter graph for a single fixture.

    Pure in the sense that it does not mutate ``scene``'s filter list; all generated
    filters are returned in :class:`FixtureFilterGraph`. The same adapter heuristics as
    :func:`place_fixture_filters_in_scene` are applied (pan/tilt-fine detection, RGB(W)
    detection, dimmer detection with optional 16-bit split, colour-brightness mixin
    insertion when no dimmer is present).

    ``filter_id_prefix`` scopes every generated filter id so multiple graphs for the
    same fixture coexist in one scene without colliding. Positions are left at
    ``(0, 0)`` — callers that need editor layout apply positions afterwards.
    """
    universe_configs: dict[str, str] = {"universe": str(fixture.parent_universe)}
    for index in range(fixture.channel_length):
        base_name = _sanitize_name(fixture.get_fixture_channel(index).name or str(index))
        selected_name = base_name
        suffix = 1
        while selected_name in universe_configs:
            selected_name = f"{base_name}_{suffix}"
            suffix += 1
        universe_configs[selected_name] = str(fixture.start_index + index + 1)

    universe_filter = construct_filter_instance(
        scene=scene,
        filter_type=FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT,
        filter_id=f"{filter_id_prefix}universe-output",
        pos=(0, 0),
        filter_configurations=universe_configs,
    )

    auxiliary_filters: list[Filter] = []
    virtual_inputs: list[VirtualInputSpec] = []
    color_adapter_filters: list[Filter] = []
    color_adapter_universe_channels: list[list[str]] = []
    global_dimmer_found = False
    adapter_counter = 0
    pan_counter = 0
    tilt_counter = 0
    color_counter = 0
    dimmer_counter = 0
    direct_counter = 0

    direct_universe_channels: set[str] = {
        key for key in universe_configs if key != "universe"
    }

    fine_intensity_channels: list[FixtureChannel] = [
        fc for fc in fixture.fixture_channels if _has_type(fc, FixtureChannelType.INTENSITY) and _is_fine(fc)
    ]
    double_channel_dimmer_required = bool(fine_intensity_channels)

    for index, channel in enumerate(fixture.fixture_channels):
        try:
            if not channel.name:
                continue
            prev_channel = _channel_at(fixture, index - 1)
            next1 = _channel_at(fixture, index + 1)
            next2 = _channel_at(fixture, index + 2)
            next3 = _channel_at(fixture, index + 3)

            is_pan_tilt_fine = (
                _is_fine(channel)
                and _has_type(channel, _PAN_TILT_MASK)
                and prev_channel is not None
                and not _is_fine(prev_channel)
                and bool(prev_channel.type & channel.type & _PAN_TILT_MASK)
            )
            is_rgb_start = (
                _has_type(channel, FixtureChannelType.RED)
                and not _is_fine(channel)
                and _has_type(next1, FixtureChannelType.GREEN)
                and not _is_fine(next1)
                and _has_type(next2, FixtureChannelType.BLUE)
                and not _is_fine(next2)
            )
            has_adjacent_white = (
                is_rgb_start
                and _has_type(next3, FixtureChannelType.WHITE)
                and not _is_fine(next3)
            )
            is_dimmer = _has_type(channel, FixtureChannelType.INTENSITY) and not _is_fine(channel)

            if is_pan_tilt_fine:
                adapter_id = _sanitize_name(f"{filter_id_prefix}pos2channel_{adapter_counter}")
                split_filter = construct_filter_instance(
                    scene=scene,
                    filter_id=adapter_id,
                    filter_type=FilterTypeEnumeration.FILTER_ADAPTER_16BIT_TO_DUAL_8BIT,
                    pos=(0, 0),
                )
                auxiliary_filters.append(split_filter)
                prev_sanitized = _sanitize_name(prev_channel.name)
                this_sanitized = _sanitize_name(channel.name)
                universe_filter.channel_links[prev_sanitized] = f"{adapter_id}:value_upper"
                universe_filter.channel_links[this_sanitized] = f"{adapter_id}:value_lower"
                direct_universe_channels.discard(prev_sanitized)
                direct_universe_channels.discard(this_sanitized)

                is_pan = bool(prev_channel.type & FixtureChannelType.PAN)
                axis_label = "pan" if is_pan else "tilt"
                if is_pan:
                    axis_index = pan_counter
                    pan_counter += 1
                else:
                    axis_index = tilt_counter
                    tilt_counter += 1

                upper_default = _default_dmx_for_channel(prev_channel)
                lower_default = _default_dmx_for_channel(channel)
                has_default = upper_default is not None and lower_default is not None
                combined = (upper_default << 8) | lower_default if has_default else None
                virtual_inputs.append(VirtualInputSpec(
                    name=f"{axis_label}_{axis_index}",
                    data_type=DataType.DT_16_BIT,
                    has_default=has_default,
                    default_payload=str(combined) if combined is not None else None,
                    target_filter_id=adapter_id,
                    target_port="value",
                    universe_channels_if_dropped=[prev_sanitized, this_sanitized],
                    aux_filters_if_dropped=[adapter_id],
                ))
                adapter_counter += 1
            elif is_rgb_start:
                if has_adjacent_white:
                    adapter_id = _sanitize_name(f"{filter_id_prefix}color2rgbw_{adapter_counter}")
                    adapter_filter = construct_filter_instance(
                        scene=scene,
                        filter_id=adapter_id,
                        filter_type=FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGBW,
                        pos=(0, 0),
                    )
                    channel_ports = [("r", channel), ("g", next1), ("b", next2), ("w", next3)]
                else:
                    adapter_id = _sanitize_name(f"{filter_id_prefix}color2rgb_{adapter_counter}")
                    adapter_filter = construct_filter_instance(
                        scene=scene,
                        filter_id=adapter_id,
                        filter_type=FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGB,
                        pos=(0, 0),
                    )
                    channel_ports = [("r", channel), ("g", next1), ("b", next2)]

                auxiliary_filters.append(adapter_filter)
                color_adapter_filters.append(adapter_filter)
                affected_universe_channels: list[str] = []
                for port, ch in channel_ports:
                    sanitized = _sanitize_name(ch.name)
                    universe_filter.channel_links[sanitized] = f"{adapter_id}:{port}"
                    direct_universe_channels.discard(sanitized)
                    affected_universe_channels.append(sanitized)
                color_adapter_universe_channels.append(affected_universe_channels)

                virtual_inputs.append(VirtualInputSpec(
                    name=f"color_{color_counter}",
                    data_type=DataType.DT_COLOR,
                    has_default=True,
                    default_payload="0.0,0.0,1.0",
                    target_filter_id=adapter_id,
                    target_port="value",
                    universe_channels_if_dropped=affected_universe_channels,
                    aux_filters_if_dropped=[adapter_id],
                ))
                color_counter += 1
                adapter_counter += 1
            elif is_dimmer:
                dimmer_id = _sanitize_name(f"{filter_id_prefix}dimmer_{dimmer_counter}")
                dimmer_mixin = DimmerGlobalBrightnessMixinVFilter(
                    scene=scene,
                    filter_id=dimmer_id,
                    pos=(0, 0),
                )
                if double_channel_dimmer_required:
                    dimmer_mixin.filter_configurations["has_16bit_output"] = "true"
                    dimmer_mixin.filter_configurations["has_8bit_output"] = "false"
                else:
                    dimmer_mixin.filter_configurations["has_16bit_output"] = "false"
                    dimmer_mixin.filter_configurations["has_8bit_output"] = "true"
                dimmer_mixin.deserialize()
                auxiliary_filters.append(dimmer_mixin)
                global_dimmer_found = True

                this_sanitized = _sanitize_name(channel.name)
                aux_drops: list[str] = [dimmer_id]
                univ_drops: list[str] = [this_sanitized]
                if double_channel_dimmer_required:
                    splitter_id = _sanitize_name(f"{filter_id_prefix}dimmer2byte_{dimmer_counter}")
                    splitter = construct_filter_instance(
                        scene=scene,
                        filter_id=splitter_id,
                        filter_type=FilterTypeEnumeration.FILTER_ADAPTER_16BIT_TO_DUAL_8BIT,
                        pos=(0, 0),
                    )
                    splitter.channel_links["value"] = f"{dimmer_id}:dimmer_out16b"
                    auxiliary_filters.append(splitter)
                    universe_filter.channel_links[this_sanitized] = f"{splitter_id}:value_upper"
                    direct_universe_channels.discard(this_sanitized)
                    aux_drops.append(splitter_id)
                    for fc in fine_intensity_channels:
                        fc_sanitized = _sanitize_name(fc.name)
                        universe_filter.channel_links[fc_sanitized] = f"{splitter_id}:value_lower"
                        direct_universe_channels.discard(fc_sanitized)
                        univ_drops.append(fc_sanitized)
                else:
                    universe_filter.channel_links[this_sanitized] = f"{dimmer_id}:dimmer_out8b"
                    direct_universe_channels.discard(this_sanitized)

                virtual_inputs.append(VirtualInputSpec(
                    name=f"dimmer_{dimmer_counter}",
                    data_type=DataType.DT_8_BIT,
                    has_default=True,
                    default_payload=str(_default_dmx_for_channel(channel) or 255),
                    target_filter_id=dimmer_id,
                    target_port="input",
                    universe_channels_if_dropped=univ_drops,
                    aux_filters_if_dropped=aux_drops,
                ))
                dimmer_counter += 1
        except IndexError:
            continue

    if (
        not global_dimmer_found
        and str(scene.board_configuration.ui_hints.get("color-mixin-auto-add-disabled")).lower() != "true"
    ):
        for color_input_filter, affected_channels in zip(color_adapter_filters, color_adapter_universe_channels):
            brightness_mixin_filter = construct_filter_instance(
                scene=scene,
                filter_type=FilterTypeEnumeration.VFILTER_COLOR_GLOBAL_BRIGHTNESS_MIXIN,
                filter_id=color_input_filter.filter_id + "__brightness_mixin",
                pos=(0, 0),
            )
            auxiliary_filters.append(brightness_mixin_filter)
            color_input_filter.channel_links["value"] = brightness_mixin_filter.filter_id + ":out"
            # Redirect the matching virtual input to the mixin's ``color_in`` and widen
            # the drop set to include the mixin so the cleanup pass can remove it too.
            for vi in virtual_inputs:
                if vi.target_filter_id == color_input_filter.filter_id and vi.target_port == "value":
                    vi.target_filter_id = brightness_mixin_filter.filter_id
                    vi.target_port = "color_in"
                    vi.aux_filters_if_dropped.append(brightness_mixin_filter.filter_id)
                    break

    # Direct 8-bit channels — anything the adapter pass did not consume. The universe
    # filter already carries the DMX index in its ``filter_configurations``; the v-filter
    # input simply drives the matching terminal via ``channel_links``.
    for channel in fixture.fixture_channels:
        if not channel.name:
            continue
        sanitized = _sanitize_name(channel.name)
        if sanitized not in direct_universe_channels:
            continue
        default_dmx = _default_dmx_for_channel(channel)
        virtual_inputs.append(VirtualInputSpec(
            name=sanitized,
            data_type=DataType.DT_8_BIT,
            has_default=default_dmx is not None,
            default_payload=str(default_dmx) if default_dmx is not None else None,
            target_filter_id=universe_filter.filter_id,
            target_port=sanitized,
            universe_channels_if_dropped=[sanitized],
            aux_filters_if_dropped=[],
        ))
        direct_counter += 1
        direct_universe_channels.discard(sanitized)

    return FixtureFilterGraph(
        universe_filter=universe_filter,
        auxiliary_filters=auxiliary_filters,
        virtual_inputs=virtual_inputs,
    )


def place_fixture_filters_in_scene(
    fixture: UsedFixture | tuple[UsedFixture, ColorSupport],
    filter_page: FilterPage,
    output_map: dict[Union[ColorSupport, str], str] | None = None,
) -> bool:
    """Generate fixture control filters from a given fixture.

    Thin wrapper over :func:`build_fixture_filter_graph` that also places filters into
    ``filter_page.parent_scene`` / ``filter_page.filters`` and applies rough positions
    so the resulting nodes do not overlap each other in the editor. The surfaced
    behaviour (universe filter id, channel link shape, adapter type selection) is
    identical to the pre-refactor implementation.

    Args:
        fixture: The fixture to generate filters from.
        filter_page: The page to place the new filters in.
        output_map: A map that should receive the mapped fixture features (currently unused).

    Returns:
        True if the operation was successful.

    """
    # TODO output_map do nothing
    if isinstance(fixture, tuple):
        fixture = fixture[0]

    scene = filter_page.parent_scene
    name = f"{fixture.parent_universe}-{fixture.start_index + 1} {fixture.name}"
    avg_x = 0.0
    avg_count = 0
    max_y = 0.0
    for filter_ in filter_page.filters:
        filter_position_x = filter_.pos[0] or 0
        if filter_.filter_type not in [
            FilterTypeEnumeration.FILTER_UNIVERSE_OUTPUT,
            FilterTypeEnumeration.VFILTER_UNIVERSE,
        ]:
            avg_x = filter_position_x
            avg_count += 1
        max_y = max(max_y, filter_.pos[1] or 0)
    avg_x /= max(avg_count, 1)

    graph = build_fixture_filter_graph(
        fixture=fixture,
        scene=scene,
        filter_id_prefix=f"{_sanitize_name(name)}__",
    )

    graph.universe_filter.filter_id = f"universe-output_{_sanitize_name(name)}"
    graph.universe_filter.pos = (
        avg_x,
        max_y + (_filter_channel_height * fixture.channel_length) / 2,
    )

    # Rewrite auxiliary channel_link references so the universe filter and inter-adapter
    # wiring still match now that the universe filter id changed.
    original_universe_id = f"{_sanitize_name(name)}__universe-output"
    _rewrite_source_ids(graph, original_universe_id, graph.universe_filter.filter_id)

    for filter_ in graph.all_filters():
        scene.append_filter(filter_)
        filter_page.filters.append(filter_)

    _apply_editor_layout(graph, fixture, avg_x, max_y, name)
    return True


def _rewrite_source_ids(graph: FixtureFilterGraph, old_id: str, new_id: str) -> None:
    """Replace ``old_id:`` source references with ``new_id:`` across the whole graph.

    Only invoked by :func:`place_fixture_filters_in_scene` which renames the universe
    filter after :func:`build_fixture_filter_graph` has already wired cross-references.
    """
    for filter_ in graph.all_filters():
        for key, value in list(filter_.channel_links.items()):
            if value.startswith(f"{old_id}:"):
                filter_.channel_links[key] = value.replace(f"{old_id}:", f"{new_id}:", 1)


def _apply_editor_layout(
    graph: FixtureFilterGraph,
    fixture: UsedFixture,
    base_x: float,
    base_y: float,
    display_name: str,
) -> None:
    """Spread the generated filters vertically so the editor node graph is readable.

    Matches the layout pass the pre-refactor implementation performed inline. Positions
    are irrelevant to fish execution and to v-filter instantiation; they only exist so
    the show browser's double-click path does not stack every node at ``(0, 0)``.
    """
    channel_count = fixture.channel_length
    y_shift = base_y
    added_depth = 0.0

    for i, filter_ in enumerate(graph.auxiliary_filters):
        depth_from_base = _additional_filter_depth
        if filter_.filter_type == FilterTypeEnumeration.VFILTER_DIMMER_BRIGHTNESS_MIXIN:
            depth_from_base = 2 * _additional_filter_depth
        y = float(10 * channel_count + i * 45 + y_shift)
        filter_.pos = (base_x - depth_from_base, y)
        y_shift += _filter_channel_height
        added_depth = max(added_depth, depth_from_base)

    graph.universe_filter.pos = (
        graph.universe_filter.pos[0] + added_depth,
        graph.universe_filter.pos[1],
    )
