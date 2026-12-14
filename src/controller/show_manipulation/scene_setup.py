"""Scene-setup pipeline used by the Theater Scene Wizard.

Produces a scene containing a :class:`PropertyBasedCueFilter` driving one
:class:`UniverseVFilter` per selected fixture, with the correct ``channel_links``
and any needed float-to-N-bit adapters. UI-free so that the wizard and headless
tests both call the same entry point.
"""

from __future__ import annotations

import uuid
from logging import getLogger
from typing import TYPE_CHECKING

from model.filter import DataType, FilterTypeEnumeration
from model.filters._channel_names import sanitize_channel_name
from model.filters.dimmer_director import DimmerGroup
from model.filters.factory import construct_filter_instance
from model.ofl.capability_discovery import discover_capabilities
from model.ofl.ofl_fixture import CapabilityType
from model.patching.fixture_channel import FixtureChannelType
from model.scene import Scene
from model.virtual_filters.property_cues.model.fixture_selection import (
    CustomFixtureDef,
    EnabledCapability,
    FixtureSelection,
    FixtureSelectionEntry,
    SelectionEntryKind,
)
from model.virtual_filters.property_cues.model.property_cue import PropertyCue
from model.virtual_filters.property_cues.model.property_step import (
    ManualPropertyAssignment,
    PropertyAssignments,
    PropertyStep,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from model import BoardConfiguration, Filter
    from model.ofl.fixture import UsedFixture
    from model.patching.fixture_channel import FixtureChannel
    from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter
    from model.virtual_filters.universe_vfilter import UniverseVFilter

logger = getLogger(__name__)


# ``dimmer_0_*`` input ports other than the raw ``input`` are either control
# ports (``input_method``) or alternate sources (``mixin``/``offset``) that the
# property-cue filter has no equivalent for. Leave them unconnected so the
# adapter's own fallback (global brightness, const mixin, const offset) kicks in.
_SKIPPED_DIMMER_SUFFIXES = frozenset({"mixin", "offset", "input_method", "input_method_mixin"})


# Default identifiers for the optional Dimmer-Director routing produced when
# ``build_property_cue_scene`` is called with ``use_dimmer_director=True``.
_DD_MOCK_FIXTURE_NAME = "Director Dimmer"
_DD_FILTER_ID = "DimmerDirector"
_DD_GROUP_NAME = "main"
# Marker on the PCF's ``filter_configurations`` so
# :meth:`PropertyBasedCueFilter._capabilities_or_all_enabled` knows to hide
# ``dimmer`` from real fixtures' capability sets. Flag survives show-file
# round-trips because ``filter_configurations`` is persisted verbatim.
_DD_MODE_CONFIG_KEY = "dimmer-director-mode"


# Per-capability-type map onto the property-cue compiler's local output names.
# Keyed by the first :class:`CapabilityType` carried by a fixture channel's OFL
# template. Entries marked ``None`` mean "the channel is already handled via an
# adapter (dimmer/pan/tilt/colour) earlier in the resolver" and should not be
# wired again as a direct 8-bit channel.
_CAPABILITY_TO_LOCAL: dict[CapabilityType, str | None] = {
    CapabilityType.FOCUS: "focus",
    CapabilityType.ZOOM: "zoom",
    CapabilityType.BEAM_ANGLE: "zoom",
    CapabilityType.IRIS: "iris",
    CapabilityType.IRIS_EFFECT: "iris",
    CapabilityType.PRISM: "prism_selection",
    CapabilityType.PRISM_ROTATION: "prism_rotation",
    CapabilityType.FROST: "frost_intensity",
    CapabilityType.FROST_EFFECT: "frost_intensity",
    # Pan/tilt/colour/intensity are consumed by the adapter chain upstream.
    CapabilityType.INTENSITY: None,
    CapabilityType.COLOR_INTENSITY: None,
    CapabilityType.PAN: None,
    CapabilityType.PAN_CONTINUOUS: None,
    CapabilityType.TILT: None,
    CapabilityType.TILT_CONTINUOUS: None,
}


def build_property_cue_scene(
    show: BoardConfiguration,
    scene_name: str,
    fixtures: Sequence[UsedFixture],
    *,
    cue_names: Sequence[str] = (),
    enabled_capabilities: set[EnabledCapability] | None = None,
    use_dimmer_director: bool = False,
) -> Scene:
    """Create a scene wired for property-based cue control.

    Builds a :class:`PropertyBasedCueFilter` seeded with ``fixtures``, pairs it
    with one :class:`UniverseVFilter` per fixture, wires the per-fixture outputs
    into the universe inputs (inserting float-to-N-bit adapters where the data
    types differ), appends a :attr:`FilterTypeEnumeration.FILTER_TYPE_TIME_INPUT`
    to drive the cue filter's ``time`` port and triggers the filter-page sort.

    Args:
        show: The board configuration the new scene is added to.
        scene_name: Human-readable scene name.
        fixtures: The fixtures that should be controllable from the cue filter
            and that each get their own universe output v-filter.
        cue_names: Names of cues to create on the property-cue filter (each with
            an empty step list — the user authors steps in the property-cue
            editor afterwards).
        enabled_capabilities: Capabilities to expose on the cue filter. Defaults
            to the union discovered from ``fixtures``.
        use_dimmer_director: When ``True``, inserts a
            :class:`DimmerDirectorFilter` between the PCF and the per-fixture
            universe outputs. The PCF gains a single custom "mock" fixture
            whose ``__brightness`` output drives the dimmer-director's group
            input; the director's grid outputs feed each fixture's ``dimmer_0``
            port. Real fixtures lose their PCF ``__brightness`` output so the
            cue editor exposes exactly one brightness slider.

    Returns:
        The newly created and registered scene.

    """
    scene = Scene(len(show.scenes), scene_name, show)
    # Hold off on broadcasting ``scene_created`` until every filter and link is
    # in place. ``ShowEditorWidget._add_scene_tab`` reads the filter graph
    # eagerly when it opens the tab, so firing the signal too early would
    # produce an empty node editor that never catches up with the filters we
    # are about to append.
    _ = scene.pages  # materialises the default page

    time_filter = construct_filter_instance(
        scene=scene,
        filter_id="Time_Input",
        filter_type=FilterTypeEnumeration.FILTER_TYPE_TIME_INPUT,
        pos=(-250.0, 0.0),
    )
    scene.append_filter(time_filter, filter_page_index=0)

    pcf = construct_filter_instance(
        scene=scene,
        filter_id="SceneCueFilter",
        filter_type=FilterTypeEnumeration.VFILTER_PROPERTY_BASED_CUES,
        pos=(0.0, 0.0),
    )

    if enabled_capabilities is None:
        enabled_capabilities = _discover_enabled_capabilities(fixtures)

    pcf.property_model.fixture_selection = FixtureSelection(
        entries=[
            FixtureSelectionEntry(kind=SelectionEntryKind.FIXTURE, id=str(fx.uuid))
            for fx in fixtures
        ],
        enabled_capabilities=set(enabled_capabilities),
    )
    # Dimmer-director routing extends the PCF's fixture selection (adds a
    # custom mock fixture) and flags the filter configuration BEFORE the
    # first ``_rebuild_io`` so the compile pass that follows sees the final
    # fixture set. Returns ``{fixture_uuid: dd_output_ref}`` for the caller
    # to override per-fixture dimmer wiring with.
    dd_refs: dict[str, str] = {}
    if use_dimmer_director and fixtures:
        dd_refs = _attach_dimmer_director(scene, pcf, fixtures)
    for name in cue_names:
        pcf.property_model.cues.append(
            PropertyCue(
                name=name,
                steps=[_seed_step(enabled_capabilities)],
            ),
        )
    pcf._rebuild_io()
    pcf.channel_links["time"] = f"{time_filter.filter_id}:value"
    # Flush the model into ``filter_configurations["cues-prop-data"]`` so the
    # property-cue editor's ``_load_configuration`` (which immediately calls
    # ``deserialize``) sees the fixture selection and cues on first open. Without
    # this, the first configuration round-trip wipes the model back to empty
    # and the editor pops the fixture-selection wizard as if the filter had
    # never been pre-configured.
    pcf.serialize()
    scene.append_filter(pcf, filter_page_index=0)

    name_map = pcf._build_fixture_name_map()
    for idx, fixture in enumerate(fixtures):
        uvf = construct_filter_instance(
            scene=scene,
            filter_id=_universe_vfilter_id(fixture),
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            pos=(400.0 + 50.0 * idx, 50.0 * idx),
            filter_configurations={"fixture-uuid": str(fixture.uuid)},
        )
        _seed_color_wheel_adapter_configs(uvf, fixture)
        scene.append_filter(uvf, filter_page_index=0)
        prefix = _fixture_prefix(fixture, name_map)
        override_ref = dd_refs.get(str(fixture.uuid))
        _wire_universe_vfilter(
            scene, pcf, uvf, fixture, prefix,
            dimmer_source_override=override_ref,
            dimmer_source_dt=DataType.DT_16_BIT if override_ref else None,
        )

    scene.pages[0].sort()
    # Now that every filter and every link is in place, tell the editor to open
    # the new scene. Listeners (ShowEditorWidget, show-browser) read the scene's
    # filter graph eagerly at this point so the tab renders fully populated.
    # :class:`BoardConfiguration._add_scene` is the broadcaster's default
    # subscriber, so a single emit both registers the scene and refreshes the
    # UI.
    show.broadcaster.scene_created.emit(scene)
    return scene


def _seed_color_wheel_adapter_configs(uvf: UniverseVFilter, fixture: UsedFixture) -> None:
    """Persist fixture-bound defaults for every colour-wheel adapter the fixture owns.

    :func:`controller.show_manipulation.fixture_to_filter.build_fixture_filter_graph`
    rebuilds the :class:`ColorToColorWheel` instance on every expansion from a
    transient plan; the fixture UUID / wheel index / output data type it sets
    there never reach the ``UniverseVFilter``'s ``filter_configurations``. The
    settings widget that opens the adapter dialog relies on stored
    ``adapter__<id>__*`` entries to pre-populate its form, so without this
    seed the fixture selector shows "No Fixture Selected" and the colour
    mapping stays empty. Writing the configuration once at scene-build time
    gives the dialog real values to display and keeps subsequent re-expansions
    idempotent (``_apply_adapter_overrides`` is a no-op when the override
    equals the base).
    """
    wheels = getattr(fixture, "colorwheel_mappings", None) or []
    for wheel_idx in range(len(wheels)):
        uvf.set_adapter_configs(
            f"color_wheel_{wheel_idx}",
            {
                "mode": "automatic",
                "fixture-uuid": str(fixture.uuid),
                "colorwheel-id": str(wheel_idx),
                "colorwheel-datatype": "8bit",
            },
        )


def _universe_vfilter_id(fixture: UsedFixture) -> str:
    """Build a human-readable filter id for a per-fixture universe v-filter.

    Mirrors the ``universe-output_{universe}-{address+1}_{fixture.name}`` pattern
    :func:`place_fixture_filters_in_scene` uses for native universe-output
    filters so the editor browser shows comparable labels. The fixture UUID's
    first eight hex chars are appended to guarantee uniqueness when two
    fixtures share a name and address (e.g. two patched copies of the same
    moving head on the same start channel in separate universes).
    """
    label = getattr(fixture, "name_on_stage", None) or fixture.name or "fixture"
    uuid_tail = str(fixture.uuid).replace("-", "")[:8]
    raw = f"universe-output_{fixture.parent_universe}-{fixture.start_index + 1} {label} {uuid_tail}"
    return sanitize_channel_name(raw).rstrip("_")


def _seed_step(enabled_capabilities: set[EnabledCapability]) -> PropertyStep:
    """Create a minimal step that forces the compiler to materialise channels.

    An empty property-cue list yields a native cue filter with no keyframes;
    the compiler then pulls every channel off as a standalone constant, which
    fish rejects as "unable to parse the cuelist" because the native filter
    ends up with empty ``mapping`` and ``cuelist`` entries. Seeding one trivial
    manual assignment per enabled capability keeps every (fixture, capability)
    pair on the cue filter -- the compiler fans a step-level (empty node_path)
    assignment out to every selected child in :func:`_resolve_path_children`.

    The seed lives under the empty ``node_path`` on purpose. The property-cue
    editor's step-level authoring targets the same empty path, so the user's
    values overwrite the seed's entries via plain dict assignment on
    ``step.assignments[""].by_property[pid]``. Placing the seed under
    per-fixture ``fixture:<uuid>`` paths would instead make it beat the user's
    step-level edits through the compiler's depth-based specificity rule.
    """
    by_property = {
        cap.value: ManualPropertyAssignment(values={})
        for cap in enabled_capabilities
    }
    assignments: dict[str, PropertyAssignments] = (
        {"": PropertyAssignments(by_property=by_property)} if by_property else {}
    )
    return PropertyStep(name="_init", duration_40hz=40, assignments=assignments)


def _discover_enabled_capabilities(fixtures: Sequence[UsedFixture]) -> set[EnabledCapability]:
    """Return the ``EnabledCapability`` set derived from the OFL-reported tags."""
    result: set[EnabledCapability] = set()
    for tag in discover_capabilities(fixtures):
        try:
            result.add(EnabledCapability(tag))
        except ValueError:
            logger.debug("Capability tag %r has no EnabledCapability mapping; skipping.", tag)
    return result


def _fixture_prefix(fixture: UsedFixture, name_map: dict[str, str]) -> str:
    """Return the sanitised prefix used by the property-cue compiler for ``fixture``."""
    fid = str(fixture.uuid)
    display = name_map.get(fid, fid)
    return sanitize_channel_name(display).rstrip("_")


def _wire_universe_vfilter(
    scene: Scene,
    pcf: PropertyBasedCueFilter,
    uvf: UniverseVFilter,
    fixture: UsedFixture,
    prefix: str,
    *,
    dimmer_source_override: str | None = None,
    dimmer_source_dt: DataType | None = None,
) -> None:
    """Wire every ``UniverseVFilter`` input that has a matching PCF output.

    When ``dimmer_source_override`` is supplied, the ``dimmer_0`` port is wired
    from that filter output reference (its data type being
    ``dimmer_source_dt``) instead of from the PCF's ``__brightness`` output —
    used by the dimmer-director routing to interpose a ``DimmerDirectorFilter``
    between the PCF and the fixture's dimmer input.
    """
    pcf_outputs = pcf.out_data_types
    pcf_id = pcf.filter_id

    # Index direct 8-bit channels (non-adapter inputs) by their sanitised name
    # so capability-based matching can find the backing fixture channel.
    channel_lookup = _build_channel_lookup(fixture)
    gobo_counter = 0
    gobo_rotation_counter = 0

    for port_name, port_dt in list(uvf.in_data_types.items()):
        if port_name == "dimmer_0" and dimmer_source_override is not None:
            if dimmer_source_dt == port_dt:
                uvf.channel_links[port_name] = dimmer_source_override
            else:
                adapter_ref = _insert_type_adapter(
                    scene,
                    source_dt=dimmer_source_dt,
                    target_dt=port_dt,
                    source_ref=dimmer_source_override,
                    adapter_id=f"{uvf.filter_id}__adapt_dimmer_0",
                )
                if adapter_ref is not None:
                    uvf.channel_links[port_name] = adapter_ref
            continue

        source_local = _match_adapter_port_to_pcf_local(port_name)
        if source_local is None and port_name in channel_lookup:
            source_local, port_offsets = _capability_local_for_channel(
                channel_lookup[port_name], gobo_counter, gobo_rotation_counter,
            )
            gobo_counter += port_offsets[0]
            gobo_rotation_counter += port_offsets[1]
        if source_local is None:
            continue

        pcf_port = f"{prefix}__{source_local}"
        source_dt = pcf_outputs.get(pcf_port)
        if source_dt is None and source_local.startswith("color_"):
            # Single-segment fixtures expose just ``__color``; multi-segment
            # fixtures expose ``__color_0``/``__color_1``/... Fall back to the
            # unindexed name when the indexed one is missing.
            pcf_port = f"{prefix}__color"
            source_dt = pcf_outputs.get(pcf_port)
        if source_dt is None:
            continue
        source_ref = f"{pcf_id}:{pcf_port}"
        if source_dt == port_dt:
            uvf.channel_links[port_name] = source_ref
            continue
        adapter_ref = _insert_type_adapter(
            scene,
            source_dt=source_dt,
            target_dt=port_dt,
            source_ref=source_ref,
            adapter_id=f"{uvf.filter_id}__adapt_{port_name}",
        )
        if adapter_ref is not None:
            uvf.channel_links[port_name] = adapter_ref


def _attach_dimmer_director(
    scene: Scene,
    pcf: PropertyBasedCueFilter,
    fixtures: Sequence[UsedFixture],
) -> dict[str, str]:
    """Attach a DimmerDirector between the PCF mock input and per-fixture dimmer outputs.

    Mutates ``pcf.property_model.fixture_selection`` to append one custom
    mock fixture (whose PCF ``__brightness`` output drives the director), sets
    the ``dimmer-director-mode`` marker on the PCF so the compiler hides
    ``dimmer`` from real fixtures, builds a single-group director sized
    ``x = len(fixtures), y = z = 1`` and wires PCF → director. Returns
    ``{fixture_uuid: dd_output_ref}`` so :func:`_wire_universe_vfilter` can
    override each fixture's ``dimmer_0`` port.
    """
    mock_id = uuid.uuid4().hex
    selection = pcf.property_model.fixture_selection
    selection.custom_fixtures.append(
        CustomFixtureDef(id=mock_id, name=_DD_MOCK_FIXTURE_NAME),
    )
    selection.entries.append(
        FixtureSelectionEntry(kind=SelectionEntryKind.CUSTOM, id=mock_id),
    )
    # The mock fixture only auto-emits dimmer/color via ``BoardFixtureInfo``,
    # but ``default_specs_for_fixtures`` intersects with the globally enabled
    # capability set. Make sure DIMMER stays enabled or the mock's brightness
    # output would never materialise.
    selection.enabled_capabilities.add(EnabledCapability.DIMMER)

    pcf.filter_configurations[_DD_MODE_CONFIG_KEY] = "true"

    dd = construct_filter_instance(
        scene=scene,
        filter_id=_DD_FILTER_ID,
        filter_type=FilterTypeEnumeration.FILTER_DIMMER_DIRECTOR,
        pos=(200.0, -200.0),
    )
    dd.add_group(_DD_GROUP_NAME)
    dd.update_group(
        0,
        DimmerGroup(name=_DD_GROUP_NAME, x=len(fixtures), y=1, z=1),
    )
    group_port = sanitize_channel_name(_DD_GROUP_NAME)

    # PCF's custom-fixture prefix matches the name map (may collide-dedup),
    # not the raw display name — look it up so sanitisation stays consistent.
    name_map = pcf._build_fixture_name_map()
    mock_prefix = sanitize_channel_name(name_map.get(mock_id, _DD_MOCK_FIXTURE_NAME)).rstrip("_")
    pcf_brightness_ref = f"{pcf.filter_id}:{mock_prefix}__brightness"
    adapter_ref = _insert_type_adapter(
        scene,
        source_dt=DataType.DT_DOUBLE,
        target_dt=DataType.DT_16_BIT,
        source_ref=pcf_brightness_ref,
        adapter_id=f"{dd.filter_id}__pcf_in_adapt",
    )
    if adapter_ref is not None:
        dd.channel_links[group_port] = adapter_ref

    dd.serialize_to_configuration()
    scene.append_filter(dd, filter_page_index=0)

    return {
        str(fx.uuid): f"{dd.filter_id}:{group_port}_{i}_0_0"
        for i, fx in enumerate(fixtures)
    }


def _match_adapter_port_to_pcf_local(port_name: str) -> str | None:
    """Return the property-cue local name for one of the adapter-fed input ports.

    Adapter inputs (``dimmer_0``, ``pan_0``, ``tilt_0``, ``color_0``,
    ``color_wheel_0``, …) have adapter-centric names generated by
    :func:`build_fixture_filter_graph` and are not driven by direct fixture
    channels. Returning ``None`` means the port either comes from a direct
    8-bit fixture channel (handled downstream via
    :func:`_capability_local_for_channel`) or is a control port we leave for
    the adapter's own fallback.
    """
    if port_name == "dimmer_0":
        return "brightness"
    if port_name.startswith("dimmer_0_"):
        suffix = port_name[len("dimmer_0_"):]
        if suffix in _SKIPPED_DIMMER_SUFFIXES:
            return None
    if port_name == "pan_0":
        return "pan"
    if port_name == "tilt_0":
        return "tilt"
    if port_name.startswith("color_wheel_"):
        # The ``color_wheel_N`` ports are DT_COLOR inputs on the integrated
        # ColorToColorWheel adapter inside the universe v-filter. Route the
        # cue filter's colour output into them and let the adapter publish
        # the 8-bit DMX slot on the fixture's colour-wheel terminal.
        return "color"
    if port_name.startswith("color_") and port_name.endswith("_brightness"):
        # Property-cue filter has no color_brightness output; the universe
        # vfilter's auto-mixin owns its own fallback via delegate_default_to_adapter.
        return None
    if port_name.startswith("color_"):
        try:
            seg = int(port_name.split("_", 1)[1])
        except (IndexError, ValueError):
            return None
        return f"color_{seg}"
    return None


def _build_channel_lookup(fixture: UsedFixture) -> dict[str, FixtureChannel]:
    """Return ``{sanitised_channel_name: FixtureChannel}`` for the fixture.

    Matches the sanitiser used by :func:`build_fixture_filter_graph` when it
    names direct 8-bit universe inputs so the resolver can look up the
    ``FixtureChannel`` that backs each input port.
    """
    lookup: dict[str, FixtureChannel] = {}
    for channel in fixture.fixture_channels:
        if not channel.name:
            continue
        sanitised = channel.name.replace(" ", "_").replace("/", "_").replace("\\", "_")
        lookup.setdefault(sanitised, channel)
    return lookup


def _capability_local_for_channel(
    channel: FixtureChannel,
    gobo_counter: int,
    gobo_rotation_counter: int,
) -> tuple[str | None, tuple[int, int]]:
    """Pick a property-cue local name for a direct 8-bit fixture channel.

    Returns ``(local_name, (gobo_delta, gobo_rotation_delta))``. Colour-wheel
    channels are handled upstream by
    :func:`controller.show_manipulation.fixture_to_filter.build_fixture_filter_graph`
    — it now owns the colour-wheel adapter inside the universe v-filter, so the
    port shows up as ``color_wheel_N`` and is matched by
    :func:`_match_adapter_port_to_pcf_local`; this function skips such
    channels.
    """
    template = channel.channel_template
    if template is None:
        return None, (0, 0)
    try:
        capabilities = template.get_capabilities()
    except AttributeError:
        return None, (0, 0)
    for capability in capabilities:
        cap_type = capability.type
        if cap_type == CapabilityType.WHEEL_SLOT:
            # Colour wheels are now adapter-driven — skip them so we don't
            # also try to drive the universe's direct colour-wheel terminal
            # (the adapter already owns that wiring).
            if channel.type & FixtureChannelType.COLORWHEEL:
                return None, (0, 0)
            return f"goboslot_{gobo_counter}", (1, 0)
        if cap_type in (CapabilityType.WHEEL_ROTATION, CapabilityType.WHEEL_SLOT_ROTATION):
            return f"goborotation_{gobo_rotation_counter}", (0, 1)
        mapped = _CAPABILITY_TO_LOCAL.get(cap_type)
        if mapped is not None:
            return mapped, (0, 0)
    return None, (0, 0)


def _insert_type_adapter(
    scene: Scene,
    *,
    source_dt: DataType,
    target_dt: DataType,
    source_ref: str,
    adapter_id: str,
) -> str | None:
    """Insert a FLOAT→8/16-bit or 16bit→8bit range adapter and return its output reference.

    Returns ``None`` when the (source, target) pair is not one we know how to
    bridge; the caller leaves the universe input unconnected in that case.
    """
    output_port = "value"
    if source_dt == DataType.DT_DOUBLE and target_dt == DataType.DT_8_BIT:
        adapter_type = FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_8BIT_RANGE
    elif source_dt == DataType.DT_DOUBLE and target_dt == DataType.DT_16_BIT:
        adapter_type = FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_16BIT_RANGE
    elif source_dt == DataType.DT_16_BIT and target_dt == DataType.DT_8_BIT:
        # ``FILTER_ADAPTER_16BIT_TO_DUAL_8BIT`` splits 16bit into MSB/LSB on
        # ``value_coarse`` / ``value_fine``. For an 8-bit dimmer sink the
        # coarse byte is the correct downsample.
        adapter_type = FilterTypeEnumeration.FILTER_ADAPTER_16BIT_TO_DUAL_8BIT
        output_port = "value_coarse"
    else:
        logger.warning("No type adapter configured for %s -> %s", source_dt, target_dt)
        return None
    adapter: Filter = construct_filter_instance(
        scene=scene,
        filter_id=adapter_id,
        filter_type=adapter_type,
        pos=(0.0, 0.0),
    )
    adapter.channel_links["value_in"] = source_ref
    scene.append_filter(adapter, filter_page_index=0)
    return f"{adapter.filter_id}:{output_port}"
