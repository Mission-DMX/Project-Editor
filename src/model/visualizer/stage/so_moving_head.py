"""Contains MovingHead."""

from __future__ import annotations

from typing import Any, override

from PySide6.QtGui import QVector3D

from model.visualizer.stage.model_entries import ModelEntry
from model.visualizer.stage.paths import DEFAULT_MODEL_PATHS
from model.visualizer.stage.stage_object import LenseLight, StageObject


class MovingHead(StageObject):
    """Moving head with pan/tilt control and colored beam.

    Loaded from a single .glb file whose node hierarchy the renderer
    overrides per frame using the axis-angle pairs from
    ``get_gltf_node_overrides()``.
    """

    # Names of the joint nodes inside the .glb model.
    PAN_NODE_NAME = "Cube.035"
    TILT_NODE_NAME = "Cylinder.018"
    BEAM_ORIGIN_NODE_NAME = "BeamOrigin"

    PAN_AXIS = (0.0, 1.0, 0.0)
    TILT_AXIS = (1.0, 0.0, 0.0)
    # The ``movinghead.glb`` rest pose has the beam pointing at world +Y. A 270° tilt
    # sweep must cover the *upper* arc — the missing 90° is the slice blocked by the
    # fixture's own base. Offsetting by 225° (= -135°) places the midpoint of the
    # 0..270 range (tilt=135°) at straight up, so the extremes (tilt=0, tilt=270)
    # fall 45° below horizontal on either side instead of passing through the base.
    # Rendering compensation only — never applied to ``self.tilt`` or serialized.
    TILT_RENDER_OFFSET_DEG = 225.0

    def __init__(
        self,
        object_id: str,
        channels: int = 16,
        position: tuple[float, float, float] | None = None,
        rotation: tuple[float, float, float] | None = None,
        scale: float = 20.0,  # .glb is small; scale up for visibility
        pan: float = 0.0,
        tilt: float = 0.0,
        beam_on: bool = True,
        beam_color: tuple[int, int, int] | None = None,
        dimmer: float = 1.0,
    ) -> None:
        """Initialize MovingHead stage object."""
        # Must be set before super().__init__ since get_type() reads it.
        self.channels = 8 if int(channels) == 8 else 16
        super().__init__(object_id, position, rotation, float(scale), model_path=None)

        self.pan = float(pan)
        self.tilt = float(tilt)
        self.beam_on = bool(beam_on)

        if beam_color is None:
            beam_color = (0, 255, 0)
        r, g, b = beam_color
        self.beam_color = (int(r), int(g), int(b))
        self.dimmer = max(0.0, min(1.0, float(dimmer)))
        # TODO add from template based on segment count. Use pixel matrix if available;
        #  if more than one, align positions on circle
        self.lense_colors = [
            LenseLight(
                # position offset in beam-local basis (tangent, bitangent, along-beam);
                # z pushes the disc forward past the lens surface.
                QVector3D(0.0, 0.0, 0.25),
                QVector3D(0.0, 0.0, 0.0),  # rotation offset (Euler degrees) applied to beam direction
                2.0,  # size
                (255, 255, 255),  # current color
                "BeamOrigin",  # origin node name
                "Cylinder.018",
            )  # name of movable node
        ]

    @override
    def get_type(self) -> str:
        return "moving_head"

    @override
    def get_display_name(self) -> str:
        return "Moving Head"

    @override
    def get_model_entries(self) -> list[ModelEntry]:
        return [ModelEntry(DEFAULT_MODEL_PATHS["moving_head"])]

    def get_gltf_node_overrides(self) -> dict[str, tuple[float, float, float, float]]:
        """Axis-angle overrides for pan and tilt: ``{node: (ax, ay, az, deg)}``."""
        return {
            MovingHead.PAN_NODE_NAME: (*MovingHead.PAN_AXIS, float(self.pan)),
            MovingHead.TILT_NODE_NAME: (
                *MovingHead.TILT_AXIS,
                float(self.tilt) + MovingHead.TILT_RENDER_OFFSET_DEG,
            ),
        }

    def _has_movement_dimmer(self) -> bool:
        """Whether a dedicated dimmer channel is mapped in the movement config.

        The key literal matches ``MovementRole.DIMMER``; it is spelled out here to avoid
        a circular import with the DMX parser module.
        """
        dc = self.device_config
        if not dc:
            return False
        return dc.get("movement", {}).get("mapping", {}).get("dimmer", -1) >= 0

    def update_beam_state(self) -> None:
        """Recompute ``beam_on`` and the fallback ``dimmer`` from the current DMX state."""
        color = self.beam_color
        any_color = color[0] > 0 or color[1] > 0 or color[2] > 0
        if self._has_movement_dimmer():
            self.beam_on = self.dimmer > 0 and any_color
        else:
            self.beam_on = any_color
            if any_color:
                self.dimmer = 1.0

    @override
    def to_dict(self) -> dict[str, Any]:
        data = super().to_dict()
        data.update(
            {
                "pan": self.pan,
                "tilt": self.tilt,
                "channels": self.channels,
                "beam_on": bool(self.beam_on),
                "beam_color": {
                    "r": int(self.beam_color[0]),
                    "g": int(self.beam_color[1]),
                    "b": int(self.beam_color[2]),
                },
                "dimmer": float(self.dimmer),
            }
        )
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MovingHead:
        """Construct an instance from parsed data."""
        object_id = data.get("id", "")
        pos = data.get("position", {})
        rot = data.get("rotation", {})
        position = (pos.get("x", 0.0), pos.get("y", 0.0), pos.get("z", 0.0))
        rotation = (rot.get("x", 0.0), rot.get("y", 0.0), rot.get("z", 0.0))
        pan = float(data.get("pan", 0.0))
        tilt = float(data.get("tilt", 0.0))
        beam_on = bool(data.get("beam_on", True))

        bc = data.get("beam_color") or {}
        if isinstance(bc, dict):
            beam_color = (int(bc.get("r", 0)), int(bc.get("g", 255)), int(bc.get("b", 0)))
        elif isinstance(bc, (list, tuple)) and len(bc) >= 3:
            beam_color = (int(bc[0]), int(bc[1]), int(bc[2]))
        else:
            beam_color = (0, 255, 0)

        t = (data.get("type") or "moving_head_16ch").lower()
        channels = int(data.get("channels", 8 if t.endswith("8ch") else 16))
        dimmer = float(data.get("dimmer", 1.0))
        scale = float(data.get("scale", 20.0))

        obj = cls(
            object_id,
            channels=channels,
            position=position,
            rotation=rotation,
            scale=scale,
            pan=pan,
            tilt=tilt,
            beam_on=beam_on,
            beam_color=beam_color,
            dimmer=dimmer,
        )
        obj.name = data.get("name", "")

        loaded_device_config = data.get("device")
        obj.device_config = loaded_device_config

        if loaded_device_config and "movement" in loaded_device_config:
            dc = loaded_device_config
            stored_range = dc["movement"].get("pan_tilt_range")
            # Treat as absent and substitute the OFL-aligned default when the stored
            # value is one of:
            #   * None (field never written);
            #   * a 2-tuple (pan_span, tilt_span) legacy span form — assumed 0-centred,
            #     wrong for asymmetric OFL ranges (e.g. Hero Spot 230: pan 0..540,
            #     tilt 0..260);
            #   * the previous 4-tuple symmetric default (-270, 270, -135, 135), saved
            #     by editor versions that used the pre-bugfix convention (DMX midpoint
            #     at angle 0); the new convention is pan 0..540, tilt 0..270 with
            #     DMX 0 = parked.
            # Stages bound to an OFL fixture then pick up the OFL-derived range via
            # the visualizer widget's refresh pass.
            if stored_range is None or (
                isinstance(stored_range, (list, tuple)) and len(stored_range) == 2
            ) or (
                isinstance(stored_range, (list, tuple)) and len(stored_range) == 4
                and tuple(float(v) for v in stored_range) == (-270.0, 270.0, -135.0, 135.0)
            ):
                from model.visualizer.dmx.dmx_parser import default_pan_tilt_range

                dc["movement"]["pan_tilt_range"] = default_pan_tilt_range()

        # Reset DMX-controlled values so they come from live data, not the file.
        # Key literals match MovementRole/ColorRole values; they are spelled out to
        # avoid a circular import with the DMX parser module.
        if obj.device_config:
            dc = obj.device_config
            mv_map = dc.get("movement", {}).get("mapping", {})
            col_map = dc.get("color", {}).get("mapping", {})
            if mv_map.get("pan_coarse", -1) >= 0:
                obj.pan = 0.0
            if mv_map.get("tilt_coarse", -1) >= 0:
                obj.tilt = 0.0
            has_dimmer = mv_map.get("dimmer", -1) >= 0
            # The colour comes from any mapped colour role OR a configured wheel —
            # all three need the beam colour reset to black until the first DMX
            # frame arrives so stale values from the yaml don't leak through.
            from model.visualizer.dmx.dmx_parser import normalise_color_mapping

            # Colour mapping is now ``{role: list[int]}``; normalise legacy int-per-role
            # configs so a non-empty list for any colour role still triggers the reset.
            normalised_col_map = normalise_color_mapping(col_map)
            has_color = any(
                normalised_col_map.get(role) for role in ("red", "green", "blue", "white", "amber", "uv")
            ) or bool((loaded_device_config.get("color") or {}).get("wheel"))
            if has_dimmer:
                # Dimmer channel mapped: open until the first movement frame arrives.
                obj.dimmer = 1.0
            if has_color:
                # Color channels mapped: black until the first color frame arrives.
                obj.beam_color = (0, 0, 0)
            if has_dimmer or has_color:
                obj.update_beam_state()

        return obj
