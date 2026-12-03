"""Scene-setup pipeline used by the Theater Scene Wizard.

Produces a scene containing a :class:`PropertyBasedCueFilter` driving one
:class:`UniverseVFilter` per selected fixture, with the correct ``channel_links``
and any needed float-to-N-bit adapters. UI-free so that the wizard and headless
tests both call the same entry point.
"""

from __future__ import annotations

from logging import getLogger
from typing import TYPE_CHECKING

from model.filter import DataType, FilterTypeEnumeration
from model.filters._channel_names import sanitize_channel_name
from model.filters.factory import construct_filter_instance
from model.ofl.capability_discovery import discover_capabilities
from model.scene import Scene
from model.virtual_filters.property_cues.model.fixture_selection import (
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
    from model.virtual_filters.property_cues.vfilter import PropertyBasedCueFilter
    from model.virtual_filters.universe_vfilter import UniverseVFilter

logger = getLogger(__name__)


# ``dimmer_0_*`` input ports other than the raw ``input`` are either control
# ports (``input_method``) or alternate sources (``mixin``/``offset``) that the
# property-cue filter has no equivalent for. Leave them unconnected so the
# adapter's own fallback (global brightness, const mixin, const offset) kicks in.
_SKIPPED_DIMMER_SUFFIXES = frozenset({"mixin", "offset", "input_method", "input_method_mixin"})


def build_property_cue_scene(
    show: BoardConfiguration,
    scene_name: str,
    fixtures: Sequence[UsedFixture],
    *,
    cue_names: Sequence[str] = (),
    enabled_capabilities: set[EnabledCapability] | None = None,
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

    Returns:
        The newly created and registered scene.
    """
    scene = Scene(len(show.scenes), scene_name, show)
    show._add_scene(scene)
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
    for name in cue_names:
        pcf.property_model.cues.append(
            PropertyCue(
                name=name,
                steps=[_seed_step(fixtures, enabled_capabilities)],
            ),
        )
    pcf._rebuild_io()
    pcf.channel_links["time"] = f"{time_filter.filter_id}:value"
    scene.append_filter(pcf, filter_page_index=0)

    name_map = pcf._build_fixture_name_map()
    for idx, fixture in enumerate(fixtures):
        uvf = construct_filter_instance(
            scene=scene,
            filter_id=f"universe_{str(fixture.uuid).replace('-', '')[:12]}",
            filter_type=FilterTypeEnumeration.VFILTER_UNIVERSE,
            pos=(400.0 + 50.0 * idx, 50.0 * idx),
            filter_configurations={"fixture-uuid": str(fixture.uuid)},
        )
        scene.append_filter(uvf, filter_page_index=0)
        prefix = _fixture_prefix(fixture, name_map)
        _wire_universe_vfilter(scene, pcf, uvf, prefix)

    scene.pages[0].sort()
    return scene


def _seed_step(
    fixtures: Sequence[UsedFixture],
    enabled_capabilities: set[EnabledCapability],
) -> PropertyStep:
    """Create a minimal step that forces the compiler to materialise channels.

    An empty property-cue list yields a native cue filter with no keyframes;
    the compiler then pulls every channel off as a standalone constant, which
    fish rejects as "unable to parse the cuelist" because the native filter
    ends up with empty ``mapping`` and ``cuelist`` entries. Seeding one step
    per cue with trivial manual assignments (uses each property's own default
    values) keeps every enabled (fixture, capability) pair on the cue filter.
    """
    assignments: dict[str, PropertyAssignments] = {}
    for fixture in fixtures:
        by_property = {
            cap.value: ManualPropertyAssignment(values={})
            for cap in enabled_capabilities
        }
        if not by_property:
            continue
        node_path = f"fixture:{fixture.uuid}"
        assignments[node_path] = PropertyAssignments(by_property=by_property)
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
    prefix: str,
) -> None:
    """Wire every ``UniverseVFilter`` input that has a matching PCF output."""
    pcf_outputs = pcf.out_data_types
    pcf_id = pcf.filter_id
    for port_name, port_dt in list(uvf.in_data_types.items()):
        source_local = _match_universe_input_to_pcf_local(port_name)
        if source_local is None:
            continue
        pcf_port = f"{prefix}__{source_local}"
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


def _match_universe_input_to_pcf_local(port_name: str) -> str | None:
    """Return the property-cue local channel name that drives ``port_name``, or None.

    Returning ``None`` means "leave this port unconnected" — either because the
    port is a control/mixin port the cue filter has no source for, or because it
    is a direct 8-bit fixture channel whose semantic the resolver cannot map.
    The universe v-filter's default-constant / adapter-fallback machinery then
    decides what the port carries.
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
    if port_name == "color_0":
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


def _insert_type_adapter(
    scene: Scene,
    *,
    source_dt: DataType,
    target_dt: DataType,
    source_ref: str,
    adapter_id: str,
) -> str | None:
    """Insert a FLOAT→8/16-bit range adapter and return its output reference.

    Returns ``None`` when the (source, target) pair is not one we know how to
    bridge; the caller leaves the universe input unconnected in that case.
    """
    if source_dt == DataType.DT_DOUBLE and target_dt == DataType.DT_8_BIT:
        adapter_type = FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_8BIT_RANGE
    elif source_dt == DataType.DT_DOUBLE and target_dt == DataType.DT_16_BIT:
        adapter_type = FilterTypeEnumeration.FILTER_ADAPTER_FLOAT_TO_16BIT_RANGE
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
    return f"{adapter.filter_id}:value"
