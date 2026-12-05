"""write fixture to file."""

from __future__ import annotations

from dataclasses import dataclass, field
from logging import getLogger
from typing import TYPE_CHECKING, Union

from model.filter import DataType, FilterTypeEnumeration
from model.filters.factory import construct_filter_instance
from model.ofl.ofl_fixture import CapabilityType
from model.patching.fixture_channel import FixtureChannelType
from model.virtual_filters.color_to_colorwheel import ColorToColorWheel
from model.virtual_filters.range_adapters import DimmerGlobalBrightnessMixinVFilter

if TYPE_CHECKING:
    from model import Filter, Scene
    from model.ofl.fixture import ColorSupport, UsedFixture
    from model.patching.fixture_channel import FixtureChannel
    from model.scene import FilterPage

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
class AdapterInfo:
    """Describes one auxiliary adapter attached to the generated graph.

    ``relative_id`` is the adapter's identifier within a given fixture plan, stable across
    different v-filter instance prefixes (e.g. ``"dimmer_0"``, ``"color_0"``). It keys the
    adapter config overrides stored on :class:`UniverseVFilter`.

    ``filter_type`` is the OFL / fish filter type (needed for the config widget lookup).
    ``configurable`` indicates whether the adapter has a user-exposed settings widget; the
    v-filter config dialog adds a Configure/Reset button for adapters where this is True.

    ``dmx_addresses`` is the 1-indexed list of DMX channels the adapter drives.
    """

    relative_id: str
    filter_type: int
    configurable: bool
    dmx_addresses: list[int] = field(default_factory=list)


@dataclass
class VirtualInputSpec:
    """Describes one v-filter input port and how it wires into the generated graph.

    A spec maps a single virtual-filter input port name onto the real filter + port that
    should receive the v-filter's connected source (or an injected default constant).

    ``target_adapter_handles_defaults`` flips the unconnected-input strategy: when True,
    the v-filter leaves the port unconnected instead of injecting a constant, trusting the
    downstream adapter's own fallback (e.g. :class:`DimmerGlobalBrightnessMixinVFilter`
    materialises a :attr:`FILTER_TYPE_MAIN_BRIGHTNESS` filter for its unconnected
    ``input`` port).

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
    adapter_relative_id: str | None = None
    dmx_addresses: list[int] = field(default_factory=list)
    delegate_default_to_adapter: bool = False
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
    adapters: list[AdapterInfo] = field(default_factory=list)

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


def _is_primary_intensity_channel(channel: FixtureChannel | None) -> bool:
    """Return True when the channel's primary purpose is intensity control.

    :meth:`FixtureChannel._get_channel_type_from_template_or_string` ORs every OFL
    capability's type into the channel's type bitfield, so a multi-purpose channel such as
    an OFL ``StrobeEffects`` with a single ``Intensity`` sub-range gets flagged with
    ``FixtureChannelType.INTENSITY`` even though it is really a shutter/effects channel.
    The dimmer-mixin builder here must not emit a mixin for such channels, otherwise two
    independent ``dimmer_N`` virtual input ports collide for a fixture that only has one
    real dimmer. Require every template capability to be ``Intensity`` before treating the
    channel as the fixture's dedicated dimmer.
    """
    if not _has_type(channel, FixtureChannelType.INTENSITY):
        return False
    template = channel.channel_template
    if template is None:
        # Matrix-expanded channels have no template; fall back to the bitfield signal (set
        # by the name-based heuristic in FixtureChannel).
        return True
    try:
        caps = template.get_capabilities()
    except AttributeError:
        return True
    if not caps:
        return True
    return all(cap.type == CapabilityType.INTENSITY for cap in caps)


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

    Returns ``None`` when the template is missing OR when the OFL JSON does not
    explicitly set ``defaultValue`` (the Pydantic model's own ``defaultValue = 0``
    class default would otherwise mask every semantic fallback with a hard-coded
    zero). Callers decide whether to fall back to a semantic default
    (white / open / 100% / 50%) or drop the channel.
    """
    template = channel.channel_template if channel is not None else None
    if template is None:
        return None
    # ``model_fields_set`` only contains fields that appeared in the parsed JSON, so
    # an OFL fixture that omits ``defaultValue`` surfaces here as "unset" rather than
    # falsely claiming a zero default.
    if "defaultValue" not in template.model_fields_set:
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


def _has_shutter_strobe_capability(channel: FixtureChannel) -> bool:
    """Return True when any capability on ``channel`` is a ``ShutterStrobe``.

    Used as a fallback for the default-DMX chain: if OFL doesn't tag any
    capability with ``shutterEffect = "Open"`` (either because the fixture's
    JSON is incomplete or because the vendor models the open position with a
    different ``shutterEffect`` name), we still know this is a shutter channel
    and ``255`` is the near-universal convention for fully open.
    """
    if channel is None or channel.channel_template is None:
        return False
    for capability in channel.channel_template.get_capabilities():
        if capability.type == CapabilityType.SHUTTER_STROBE:
            return True
    return False


def _default_dmx_for_channel(channel: FixtureChannel) -> int | None:
    """Full fallback chain for a single channel's default DMX byte.

    Precedence (per plan + follow-up clarifications):
      1. OFL ``defaultValue`` wins when the JSON explicitly sets it.
      2. Intensity / colour channels fall back to 255 (100% / full white).
      3. Pan / Tilt channels fall back to 128 (~50% — centre of their 8-bit range
         so moving heads stop defaulting to their physical limit).
      4. Shutter channels fall back to the midpoint of their ``Open`` capability.
      5. Everything else returns ``None`` so the universe terminal is dropped when
         the corresponding v-filter input is unconnected.
    """
    explicit = _resolve_channel_default_dmx(channel)
    if explicit is not None:
        return explicit
    if _is_primary_intensity_channel(channel):
        return 255
    if _has_type(channel, _COLOR_MASK):
        return 255
    if _has_type(channel, _PAN_TILT_MASK):
        return 128
    shutter_open = _resolve_shutter_open_dmx(channel)
    if shutter_open is not None:
        return shutter_open
    if _has_shutter_strobe_capability(channel):
        # OFL didn't tag an explicit "Open" effect — default to the end of the
        # 8-bit range where most fixtures keep the fully-open position.
        return 255
    return None


def _apply_adapter_overrides(
    adapter_configs: dict[str, dict[str, str]] | None,
    relative_id: str,
    target_filter: Filter,
) -> None:
    """Merge the caller-supplied overrides for ``relative_id`` into ``target_filter``.

    Called at adapter construction time so that overrides are visible when the adapter's
    own ``_rebuild_io`` / ``deserialize`` runs — e.g. the dimmer mixin's input port data
    types depend on ``input_method`` / ``input_method_mixin``.
    """
    if not adapter_configs:
        return
    overrides = adapter_configs.get(relative_id)
    if not overrides:
        return
    target_filter.filter_configurations.update(overrides)


def _address_for_channel(fixture: UsedFixture, channel: FixtureChannel) -> int | None:
    """Return the 1-indexed DMX address of ``channel`` within its fixture, or None."""
    for i in range(fixture.channel_length):
        if fixture.get_fixture_channel(i) is channel:
            return fixture.start_index + i + 1
    return None


def _fixture_has_colorwheel_mapping(fixture: UsedFixture, wheel_index: int) -> bool:
    """Return True when the fixture exposes a usable colour-wheel mapping at ``wheel_index``.

    :class:`ColorToColorWheel.instantiate_filters` reads the mapping string from
    ``extract_colorwheel_mappings_from_fixture``; an empty string crashes its
    ``split(":")`` while generating Lua. Guard the integration so a colour-wheel
    channel without a valid OFL mapping falls back to a direct 8-bit input
    instead of installing a broken adapter.
    """
    mappings = getattr(fixture, "colorwheel_mappings", None) or []
    if wheel_index >= len(mappings):
        return False
    try:
        _channel, slot_entries = mappings[wheel_index]
    except (TypeError, ValueError):
        return False
    return bool(slot_entries)


def _emit_color_wheel_adapter(
    *,
    scene: Scene,
    fixture: UsedFixture,
    channel: FixtureChannel,
    filter_id_prefix: str,
    wheel_index: int,
    adapter_configs: dict[str, dict[str, str]] | None,
    universe_filter: Filter,
    auxiliary_filters: list[Filter],
    adapters: list[AdapterInfo],
    virtual_inputs: list[VirtualInputSpec],
    direct_universe_channels: set[str],
) -> None:
    """Insert a :class:`ColorToColorWheel` v-filter adapter for one colour-wheel channel.

    The v-filter owns the colour → DMX-slot mapping (read from the fixture's
    OFL wheel definition at serialization time) so the downstream universe
    terminal receives the correct 8-bit DMX value for an authored HSI colour.
    Exposing the adapter's ``input`` colour port as a :class:`VirtualInputSpec`
    lets the universe v-filter publish a ``color_wheel_N`` input that the cue
    author (or any other upstream filter) can drive directly.
    """
    relative_id = f"color_wheel_{wheel_index}"
    adapter_id = _sanitize_name(f"{filter_id_prefix}{relative_id}")
    adapter_filter = ColorToColorWheel(scene=scene, filter_id=adapter_id, pos=(0, 0))
    adapter_filter.filter_configurations["mode"] = "automatic"
    adapter_filter.filter_configurations["fixture-uuid"] = str(fixture.uuid)
    adapter_filter.filter_configurations["colorwheel-id"] = str(wheel_index)
    adapter_filter.filter_configurations["colorwheel-datatype"] = "8bit"
    _apply_adapter_overrides(adapter_configs, relative_id, adapter_filter)
    adapter_filter._rebuild_io()
    auxiliary_filters.append(adapter_filter)

    sanitized = _sanitize_name(channel.name)
    universe_filter.channel_links[sanitized] = f"{adapter_id}:colorwheel"
    direct_universe_channels.discard(sanitized)

    dmx_addrs: list[int] = []
    addr = _address_for_channel(fixture, channel)
    if addr is not None:
        dmx_addrs.append(addr)
    adapters.append(AdapterInfo(
        relative_id=relative_id,
        filter_type=int(FilterTypeEnumeration.VFILTER_COLOR_TO_COLORWHEEL),
        configurable=True,
        dmx_addresses=dmx_addrs,
    ))
    virtual_inputs.append(VirtualInputSpec(
        name=relative_id,
        data_type=DataType.DT_COLOR,
        has_default=True,
        default_payload="0.0,0.0,1.0",
        target_filter_id=adapter_id,
        target_port="input",
        adapter_relative_id=relative_id,
        dmx_addresses=dmx_addrs,
        universe_channels_if_dropped=[sanitized],
        aux_filters_if_dropped=[adapter_id],
    ))


def build_fixture_filter_graph(
    fixture: UsedFixture,
    scene: Scene,
    filter_id_prefix: str,
    adapter_configs: dict[str, dict[str, str]] | None = None,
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

    ``adapter_configs`` is keyed by the per-adapter relative id (e.g. ``"dimmer_0"``,
    ``"color_0__mixin"``); each inner dict is merged into the generated adapter's
    ``filter_configurations`` before the adapter's ``_rebuild_io`` fires, so any config
    the adapter would otherwise get from its default ``setdefault`` chain is pre-empted.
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
    adapters: list[AdapterInfo] = []
    color_adapter_filters: list[tuple[Filter, str, list[int]]] = []  # (filter, relative_id, dmx_addrs)
    global_dimmer_found = False
    pan_counter = 0
    tilt_counter = 0
    color_counter = 0
    color_wheel_counter = 0
    dimmer_counter = 0

    direct_universe_channels: set[str] = {
        key for key in universe_configs if key != "universe"
    }

    fine_intensity_channels: list[FixtureChannel] = [
        fc for fc in fixture.fixture_channels if _is_primary_intensity_channel(fc) and _is_fine(fc)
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
            is_dimmer = _is_primary_intensity_channel(channel) and not _is_fine(channel)
            is_color_wheel = (
                _has_type(channel, FixtureChannelType.COLORWHEEL)
                and not _is_fine(channel)
                and _fixture_has_colorwheel_mapping(fixture, color_wheel_counter)
            )

            if is_color_wheel:
                _emit_color_wheel_adapter(
                    scene=scene,
                    fixture=fixture,
                    channel=channel,
                    filter_id_prefix=filter_id_prefix,
                    wheel_index=color_wheel_counter,
                    adapter_configs=adapter_configs,
                    universe_filter=universe_filter,
                    auxiliary_filters=auxiliary_filters,
                    adapters=adapters,
                    virtual_inputs=virtual_inputs,
                    direct_universe_channels=direct_universe_channels,
                )
                color_wheel_counter += 1
                continue

            if is_pan_tilt_fine:
                is_pan = bool(prev_channel.type & FixtureChannelType.PAN)
                axis_label = "pan" if is_pan else "tilt"
                if is_pan:
                    axis_index = pan_counter
                    pan_counter += 1
                else:
                    axis_index = tilt_counter
                    tilt_counter += 1
                relative_id = f"{axis_label}_{axis_index}"
                adapter_id = _sanitize_name(f"{filter_id_prefix}{relative_id}")
                split_filter = construct_filter_instance(
                    scene=scene,
                    filter_id=adapter_id,
                    filter_type=FilterTypeEnumeration.FILTER_ADAPTER_16BIT_TO_DUAL_8BIT,
                    pos=(0, 0),
                )
                _apply_adapter_overrides(adapter_configs, relative_id, split_filter)
                auxiliary_filters.append(split_filter)
                prev_sanitized = _sanitize_name(prev_channel.name)
                this_sanitized = _sanitize_name(channel.name)
                universe_filter.channel_links[prev_sanitized] = f"{adapter_id}:value_upper"
                universe_filter.channel_links[this_sanitized] = f"{adapter_id}:value_lower"
                direct_universe_channels.discard(prev_sanitized)
                direct_universe_channels.discard(this_sanitized)

                upper_default = _default_dmx_for_channel(prev_channel)
                lower_default = _default_dmx_for_channel(channel)
                has_default = upper_default is not None and lower_default is not None
                if has_default:
                    upper_explicit = _resolve_channel_default_dmx(prev_channel)
                    lower_explicit = _resolve_channel_default_dmx(channel)
                    if upper_explicit is not None and lower_explicit is not None:
                        # OFL supplied both halves — honour the per-byte combination.
                        combined = (upper_default << 8) | lower_default
                    else:
                        # At least one half fell back to the 128 semantic default; prefer
                        # an exact 50% 16-bit midpoint (32768) over ``(128<<8)|128`` which
                        # is 0.2% off centre.
                        combined = 32768
                else:
                    combined = None
                dmx_addrs = [
                    addr
                    for addr in (_address_for_channel(fixture, prev_channel), _address_for_channel(fixture, channel))
                    if addr is not None
                ]
                adapters.append(AdapterInfo(
                    relative_id=relative_id,
                    filter_type=int(FilterTypeEnumeration.FILTER_ADAPTER_16BIT_TO_DUAL_8BIT),
                    configurable=False,
                    dmx_addresses=dmx_addrs,
                ))
                virtual_inputs.append(VirtualInputSpec(
                    name=relative_id,
                    data_type=DataType.DT_16_BIT,
                    has_default=has_default,
                    default_payload=str(combined) if combined is not None else None,
                    target_filter_id=adapter_id,
                    target_port="value",
                    adapter_relative_id=relative_id,
                    dmx_addresses=dmx_addrs,
                    universe_channels_if_dropped=[prev_sanitized, this_sanitized],
                    aux_filters_if_dropped=[adapter_id],
                ))
            elif is_rgb_start:
                relative_id = f"color_{color_counter}"
                if has_adjacent_white:
                    adapter_id = _sanitize_name(f"{filter_id_prefix}{relative_id}__rgbw")
                    adapter_filter = construct_filter_instance(
                        scene=scene,
                        filter_id=adapter_id,
                        filter_type=FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGBW,
                        pos=(0, 0),
                    )
                    channel_ports = [("r", channel), ("g", next1), ("b", next2), ("w", next3)]
                    adapter_type = int(FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGBW)
                else:
                    adapter_id = _sanitize_name(f"{filter_id_prefix}{relative_id}__rgb")
                    adapter_filter = construct_filter_instance(
                        scene=scene,
                        filter_id=adapter_id,
                        filter_type=FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGB,
                        pos=(0, 0),
                    )
                    channel_ports = [("r", channel), ("g", next1), ("b", next2)]
                    adapter_type = int(FilterTypeEnumeration.FILTER_ADAPTER_COLOR_TO_RGB)

                _apply_adapter_overrides(adapter_configs, relative_id, adapter_filter)
                auxiliary_filters.append(adapter_filter)
                affected_universe_channels: list[str] = []
                dmx_addrs = []
                for port, ch in channel_ports:
                    sanitized = _sanitize_name(ch.name)
                    universe_filter.channel_links[sanitized] = f"{adapter_id}:{port}"
                    direct_universe_channels.discard(sanitized)
                    affected_universe_channels.append(sanitized)
                    addr = _address_for_channel(fixture, ch)
                    if addr is not None:
                        dmx_addrs.append(addr)
                color_adapter_filters.append((adapter_filter, relative_id, dmx_addrs))
                adapters.append(AdapterInfo(
                    relative_id=relative_id,
                    filter_type=adapter_type,
                    configurable=False,
                    dmx_addresses=dmx_addrs,
                ))
                virtual_inputs.append(VirtualInputSpec(
                    name=relative_id,
                    data_type=DataType.DT_COLOR,
                    has_default=True,
                    default_payload="0.0,0.0,1.0",
                    target_filter_id=adapter_id,
                    target_port="value",
                    adapter_relative_id=relative_id,
                    dmx_addresses=dmx_addrs,
                    universe_channels_if_dropped=affected_universe_channels,
                    aux_filters_if_dropped=[adapter_id],
                ))
                color_counter += 1
            elif is_dimmer:
                relative_id = f"dimmer_{dimmer_counter}"
                dimmer_id = _sanitize_name(f"{filter_id_prefix}{relative_id}")
                dimmer_mixin = DimmerGlobalBrightnessMixinVFilter(
                    scene=scene,
                    filter_id=dimmer_id,
                    pos=(0, 0),
                )
                # Fixture-structural output flags: whether to expose an 8-bit or 16-bit output
                # is determined by the presence of a fine-intensity channel, not by user
                # preference. Apply these before any overrides so the user-visible dialog
                # cannot accidentally break the splitter wiring below.
                if double_channel_dimmer_required:
                    dimmer_mixin.filter_configurations["has_16bit_output"] = "true"
                    dimmer_mixin.filter_configurations["has_8bit_output"] = "false"
                else:
                    dimmer_mixin.filter_configurations["has_16bit_output"] = "false"
                    dimmer_mixin.filter_configurations["has_8bit_output"] = "true"
                _apply_adapter_overrides(adapter_configs, relative_id, dimmer_mixin)
                # Re-pin the output flags so an unexpected override cannot land us in a
                # state where the resolver cannot find the output port we wired to the
                # universe filter below.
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
                dmx_addrs = []
                addr = _address_for_channel(fixture, channel)
                if addr is not None:
                    dmx_addrs.append(addr)
                if double_channel_dimmer_required:
                    splitter_id = _sanitize_name(f"{filter_id_prefix}{relative_id}__splitter")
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
                        fine_addr = _address_for_channel(fixture, fc)
                        if fine_addr is not None:
                            dmx_addrs.append(fine_addr)
                else:
                    universe_filter.channel_links[this_sanitized] = f"{dimmer_id}:dimmer_out8b"
                    direct_universe_channels.discard(this_sanitized)

                adapters.append(AdapterInfo(
                    relative_id=relative_id,
                    filter_type=int(FilterTypeEnumeration.VFILTER_DIMMER_BRIGHTNESS_MIXIN),
                    configurable=True,
                    dmx_addresses=dmx_addrs,
                ))
                # Expose every dimmer-mixin input individually. Data types come from the
                # mixin's rebuilt I/O, which already reflects any ``adapter_configs``
                # overrides (``input_method`` / ``input_method_mixin``).
                for port_name, port_dt in dimmer_mixin.in_data_types.items():
                    spec_name = relative_id if port_name == "input" else f"{relative_id}_{port_name}"
                    virtual_inputs.append(VirtualInputSpec(
                        name=spec_name,
                        data_type=port_dt,
                        has_default=False,
                        default_payload=None,
                        target_filter_id=dimmer_id,
                        target_port=port_name,
                        adapter_relative_id=relative_id,
                        dmx_addresses=dmx_addrs,
                        delegate_default_to_adapter=True,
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
        for color_input_filter, color_relative_id, color_dmx_addrs in color_adapter_filters:
            mixin_relative_id = f"{color_relative_id}__brightness"
            brightness_mixin_filter = construct_filter_instance(
                scene=scene,
                filter_type=FilterTypeEnumeration.VFILTER_COLOR_GLOBAL_BRIGHTNESS_MIXIN,
                filter_id=color_input_filter.filter_id + "__brightness_mixin",
                pos=(0, 0),
            )
            _apply_adapter_overrides(adapter_configs, mixin_relative_id, brightness_mixin_filter)
            auxiliary_filters.append(brightness_mixin_filter)
            color_input_filter.channel_links["value"] = brightness_mixin_filter.filter_id + ":out"
            adapters.append(AdapterInfo(
                relative_id=mixin_relative_id,
                filter_type=int(FilterTypeEnumeration.VFILTER_COLOR_GLOBAL_BRIGHTNESS_MIXIN),
                configurable=False,
                dmx_addresses=color_dmx_addrs,
            ))
            # Redirect the existing colour spec from ``adapter:value`` to ``mixin:color_in``
            # (keeps the white-on-unconnected injection per the colour-conflict resolution)
            # and add a sibling spec for the mixin's brightness port (adapter-handled).
            for vi in virtual_inputs:
                if vi.target_filter_id == color_input_filter.filter_id and vi.target_port == "value":
                    vi.target_filter_id = brightness_mixin_filter.filter_id
                    vi.target_port = "color_in"
                    vi.aux_filters_if_dropped.append(brightness_mixin_filter.filter_id)
                    virtual_inputs.append(VirtualInputSpec(
                        name=f"{vi.name}_brightness",
                        data_type=DataType.DT_8_BIT,
                        has_default=False,
                        default_payload=None,
                        target_filter_id=brightness_mixin_filter.filter_id,
                        target_port="brightness",
                        adapter_relative_id=mixin_relative_id,
                        dmx_addresses=list(color_dmx_addrs),
                        delegate_default_to_adapter=True,
                        universe_channels_if_dropped=list(vi.universe_channels_if_dropped),
                        aux_filters_if_dropped=list(vi.aux_filters_if_dropped),
                    ))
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
        addr = _address_for_channel(fixture, channel)
        virtual_inputs.append(VirtualInputSpec(
            name=sanitized,
            data_type=DataType.DT_8_BIT,
            has_default=default_dmx is not None,
            default_payload=str(default_dmx) if default_dmx is not None else None,
            target_filter_id=universe_filter.filter_id,
            target_port=sanitized,
            dmx_addresses=[addr] if addr is not None else [],
            universe_channels_if_dropped=[sanitized],
            aux_filters_if_dropped=[],
        ))
        direct_universe_channels.discard(sanitized)

    return FixtureFilterGraph(
        universe_filter=universe_filter,
        auxiliary_filters=auxiliary_filters,
        virtual_inputs=virtual_inputs,
        adapters=adapters,
    )


def place_fixture_filters_in_scene(
    fixture: UsedFixture | tuple[UsedFixture, ColorSupport],
    filter_page: FilterPage,
    output_map: dict[Union[ColorSupport, str], str] | None = None,  # noqa: ARG001 preserved for backward compatibility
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

    _apply_editor_layout(graph, fixture, avg_x, max_y)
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
