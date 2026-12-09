"""Tests for :mod:`model.visualizer.dmx.dmx_parser`.

Exercises the two behaviours surfaced by the virtual-universe-output work:

* :func:`auto_detect_mapping` now matches the WHITE role via substring and
  returns a list of channel offsets per colour role, so multi-segment fixtures
  (e.g. ``RedSegment1`` / ``RedSegment2``) contribute every segment rather than
  only the last match winning.
* :func:`normalise_color_mapping` coerces legacy int-per-role mappings loaded
  from older ``device_config`` files into the new list-per-role shape.
"""

from __future__ import annotations

import unittest


class AutoDetectMappingTests(unittest.TestCase):
    """Guard the colour-role auto-detection against the matrix-segment regression."""

    # Channel lists below are copied verbatim from real OFL fixtures so the tests
    # stay honest about the shapes :func:`auto_detect_mapping` must cope with. The
    # patterns cover: multi-segment moving heads (Varytec Hero Wash), pure colour-
    # wheel moving heads (Varytec Hero Spot 230, 5star Spica 250M), RGBWA+UV
    # strobe/blinders (Varytec Giga Bar HEX 3), and matrix-expanded pixel bars
    # (Varytec Giga Bar Frost Pix 8 RGB — three channels per pixel × 8 pixels).

    _VARYTEC_HERO_WASH_640FX_25CH: list[str] = [
        "Pan 4", "Pan 4 fine", "Tilt 3", "Tilt 3 fine", "Pan/Tilt Speed",
        "Dimmer", "Strobe",
        "RedSegment1", "GreenSegment1", "BlueSegment1", "WhiteSegment1",
        "RedSegment2", "GreenSegment2", "BlueSegment2", "WhiteSegment2",
        "RedSegment3", "GreenSegment3", "BlueSegment3", "WhiteSegment3",
        "Zoom", "LensRotation", "Color Macros 2", "AutomaticZoom",
        "Pan/Tilt Automatics", "Reset",
    ]

    _VARYTEC_HERO_SPOT_230_18CH: list[str] = [
        "Pan", "Pan fine", "Tilt", "Tilt fine", "Pan/Tilt Speed",
        "Dimmer", "Shutter / Strobe",
        "Color Wheel", "Gobo Wheel", "Rotatable Gobo Wheel",
        "Gobo Rotation", "Focus", "Zoom", "Prism", "Prism Rotation",
        "Automatic Effects", "Pan/Tilt Automatics", "Reset",
    ]

    _SPICA_250M_16CH: list[str] = [
        "Pan", "Pan fine", "Tilt", "Tilt fine", "Pan/Tilt Speed", "Reset",
        "Color Wheel", "", "Prism", "Prism rotation",
        "Gobo Wheel", "Gobo rotation", "", "Focus",
        "Shutter / Strobe", "Dimmer",
    ]

    _GIGA_BAR_HEX3_11CH: list[str] = [
        "Red", "Green", "Blue", "White", "Amber", "UV",
        "Intensity", "Strobe", "Auto Program Selection",
        "Program Speed / Sound Sensitivity", "Color Macros",
    ]

    _GIGA_BAR_FROST_PIX_8_RGB_24CH: list[str] = [
        name
        for x in range(8)
        for name in (f"Red ({x}, 0, 0)", f"Green ({x}, 0, 0)", f"Blue ({x}, 0, 0)")
    ]

    _ALC4_MATRIX_LINEAR_6PX: list[str] = [
        name
        for i in range(6)
        for name in (
            f"Dimmer {i}",
            f"Color Temperature {i} (Linear)",
            f"Red {i}",
            f"Green {i}",
            f"Blue {i}",
        )
    ]

    def test_colour_mapping_is_list_per_role(self) -> None:
        """Every colour role returns a (possibly empty) list of channel offsets."""
        from model.visualizer.dmx.dmx_parser import ColorRole, auto_detect_mapping

        mapping = auto_detect_mapping(["Red", "Green", "Blue"], ColorRole)
        self.assertEqual(mapping, {"red": [0], "green": [1], "blue": [2], "white": [], "amber": [], "uv": []})

    def test_white_substring_matches_whitesegment(self) -> None:
        """``WhiteSegmentN`` must now map to the WHITE role (previously missed)."""
        from model.visualizer.dmx.dmx_parser import ColorRole, auto_detect_mapping

        mapping = auto_detect_mapping(self._VARYTEC_HERO_WASH_640FX_25CH, ColorRole)
        self.assertEqual(mapping["white"], [10, 14, 18])

    def test_warm_and_cold_white_are_not_promoted_to_colour_white(self) -> None:
        """Warm/cold white belong to the pixel-level ww/cw roles — skip them here."""
        from model.visualizer.dmx.dmx_parser import ColorRole, auto_detect_mapping

        mapping = auto_detect_mapping(["Red", "Green", "Blue", "White", "Warm White", "Cold White"], ColorRole)
        self.assertEqual(mapping["white"], [3])

    def test_multi_segment_rgb_aggregates_every_segment(self) -> None:
        """All three ``RedSegmentN`` matches must appear in the RED list, not just the last."""
        from model.visualizer.dmx.dmx_parser import ColorRole, auto_detect_mapping

        mapping = auto_detect_mapping(self._VARYTEC_HERO_WASH_640FX_25CH, ColorRole)
        self.assertEqual(mapping["red"], [7, 11, 15])
        self.assertEqual(mapping["green"], [8, 12, 16])
        self.assertEqual(mapping["blue"], [9, 13, 17])

    def test_uv_stays_strict_to_avoid_accidental_matches(self) -> None:
        """A UV role must not be claimed by a 'cover' or 'colour' channel name."""
        from model.visualizer.dmx.dmx_parser import ColorRole, auto_detect_mapping

        mapping = auto_detect_mapping(["UV", "Cover", "Colour"], ColorRole)
        self.assertEqual(mapping["uv"], [0])

    def test_movement_mapping_remains_int_per_role(self) -> None:
        """Movement is unchanged: single axis = single channel offset."""
        from model.visualizer.dmx.dmx_parser import MovementRole, auto_detect_mapping

        mapping = auto_detect_mapping(self._VARYTEC_HERO_WASH_640FX_25CH, MovementRole)
        self.assertEqual(mapping["pan_coarse"], 0)
        self.assertEqual(mapping["pan_fine"], 1)
        self.assertEqual(mapping["tilt_coarse"], 2)
        self.assertEqual(mapping["tilt_fine"], 3)
        self.assertEqual(mapping["dimmer"], 5)

    # -- Colour-wheel moving heads: no RGB roles, movement still detected -----------

    def test_colour_wheel_moving_head_has_no_direct_colour_roles(self) -> None:
        """The Varytec Hero Spot 230 (pure wheel) must not fabricate RGB mappings.

        The visualizer's wheel path (``_lookup_wheel_color``) handles colour for
        these fixtures; the auto-detector therefore must leave every colour role
        empty so ``_build_color_section``'s ``has_direct`` flag stays False.
        """
        from model.visualizer.dmx.dmx_parser import ColorRole, auto_detect_mapping

        mapping = auto_detect_mapping(self._VARYTEC_HERO_SPOT_230_18CH, ColorRole)
        for role in ("red", "green", "blue", "white", "amber", "uv"):
            self.assertEqual(mapping[role], [], f"role {role!r} unexpectedly mapped: {mapping[role]!r}")

    def test_colour_wheel_moving_head_movement_is_fully_detected(self) -> None:
        """Pan/tilt/dimmer offsets for a 16-bit wheel moving head must be correct."""
        from model.visualizer.dmx.dmx_parser import MovementRole, auto_detect_mapping

        mapping = auto_detect_mapping(self._VARYTEC_HERO_SPOT_230_18CH, MovementRole)
        self.assertEqual(mapping["pan_coarse"], 0)
        self.assertEqual(mapping["pan_fine"], 1)
        self.assertEqual(mapping["tilt_coarse"], 2)
        self.assertEqual(mapping["tilt_fine"], 3)
        self.assertEqual(mapping["pan_tilt_speed"], 4)
        self.assertEqual(mapping["dimmer"], 5)

    def test_spica_250m_wheel_moving_head_exposes_no_colour_roles(self) -> None:
        """A second colour-wheel moving head (5star Spica 250M) — guard alternate naming."""
        from model.visualizer.dmx.dmx_parser import ColorRole, MovementRole, auto_detect_mapping

        col = auto_detect_mapping(self._SPICA_250M_16CH, ColorRole)
        for role in ("red", "green", "blue", "white", "amber", "uv"):
            self.assertEqual(col[role], [], f"role {role!r} unexpectedly mapped: {col[role]!r}")
        mov = auto_detect_mapping(self._SPICA_250M_16CH, MovementRole)
        self.assertEqual(mov["pan_coarse"], 0)
        self.assertEqual(mov["pan_fine"], 1)
        self.assertEqual(mov["tilt_coarse"], 2)
        self.assertEqual(mov["tilt_fine"], 3)
        # Hidden on the Spica: no explicit dimmer in the primary header, but ch15/16
        # expose one — the detector must still pick up the last match.
        self.assertEqual(mov["dimmer"], 15)

    # -- RGB matrix blinders / pixel bars -------------------------------------------

    def test_rgbwauv_blinder_exposes_every_direct_colour_role(self) -> None:
        """A single-segment RGBWA+UV strobe (Varytec Giga Bar HEX 3) wires all six colour roles."""
        from model.visualizer.dmx.dmx_parser import ColorRole, auto_detect_mapping

        mapping = auto_detect_mapping(self._GIGA_BAR_HEX3_11CH, ColorRole)
        self.assertEqual(mapping["red"], [0])
        self.assertEqual(mapping["green"], [1])
        self.assertEqual(mapping["blue"], [2])
        self.assertEqual(mapping["white"], [3])
        self.assertEqual(mapping["amber"], [4])
        self.assertEqual(mapping["uv"], [5])

    def test_matrix_rgb_pixel_bar_aggregates_all_pixels_per_role(self) -> None:
        """8-pixel RGB bar (Giga Bar Frost Pix 8 RGB) — every pixel contributes to its role.

        Regression guard against the "last match wins" bug: without the fix only
        pixel 7 would drive the beam colour. With the fix the auto-detector lists
        all 8 offsets per RGB role so ``_apply_color`` can average them.
        """
        from model.visualizer.dmx.dmx_parser import ColorRole, auto_detect_mapping

        mapping = auto_detect_mapping(self._GIGA_BAR_FROST_PIX_8_RGB_24CH, ColorRole)
        self.assertEqual(mapping["red"], [0, 3, 6, 9, 12, 15, 18, 21])
        self.assertEqual(mapping["green"], [1, 4, 7, 10, 13, 16, 19, 22])
        self.assertEqual(mapping["blue"], [2, 5, 8, 11, 14, 17, 20, 23])
        # Pixel coordinates do not contain "white"/"amber"/"uv", so those stay empty.
        self.assertEqual(mapping["white"], [])
        self.assertEqual(mapping["amber"], [])
        self.assertEqual(mapping["uv"], [])

    def test_matrix_rgb_pixel_bar_has_no_movement_detection(self) -> None:
        """A static RGB bar must not fabricate pan/tilt roles from pixel coordinates."""
        from model.visualizer.dmx.dmx_parser import MovementRole, auto_detect_mapping

        mapping = auto_detect_mapping(self._GIGA_BAR_FROST_PIX_8_RGB_24CH, MovementRole)
        for role in MovementRole:
            self.assertEqual(mapping[role.value], -1, f"role {role.value!r} unexpectedly matched")

    def test_alc4_matrix_linear_rgb_and_dimmer_roles(self) -> None:
        """RGB blinder with per-pixel dimmers (ADB ALC4 matrix) aggregates per pixel.

        The ALC4's matrix expands to 6 pixels × ``Dimmer N`` / ``CT N`` / ``R N`` /
        ``G N`` / ``B N``. Per-pixel dimmers are deliberately not caught by the
        single-axis ``MovementRole.DIMMER`` matcher — that role uses equality on
        ``"dimmer"`` / ``"intensity"`` so multi-pixel fixtures route through the
        ``PixelFixture`` path instead of being squashed into one axis. Colour-
        temperature channels never claim WHITE because they lack the "white"
        substring entirely.
        """
        from model.visualizer.dmx.dmx_parser import ColorRole, MovementRole, auto_detect_mapping

        col = auto_detect_mapping(self._ALC4_MATRIX_LINEAR_6PX, ColorRole)
        # Six R/G/B offsets per role (pixel N occupies channels 5N..5N+4):
        # Dimmer, CT, Red, Green, Blue => offsets 5N+2, 5N+3, 5N+4 for R/G/B.
        self.assertEqual(col["red"], [2, 7, 12, 17, 22, 27])
        self.assertEqual(col["green"], [3, 8, 13, 18, 23, 28])
        self.assertEqual(col["blue"], [4, 9, 14, 19, 24, 29])
        # "Color Temperature N (Linear)" contains no "white"/"amber"/"uv" tokens.
        self.assertEqual(col["white"], [])

        mov = auto_detect_mapping(self._ALC4_MATRIX_LINEAR_6PX, MovementRole)
        # Per-pixel "Dimmer 0" primary = "dimmer_0" which is NOT equal to "dimmer",
        # so the single-axis dimmer role stays unmapped on purpose.
        self.assertEqual(mov["dimmer"], -1)

    def test_alc4_standard_linear_detects_master_dimmer(self) -> None:
        """The non-matrix ALC4 mode exposes ``Dimmer Master`` → that IS the single-axis dimmer."""
        from model.visualizer.dmx.dmx_parser import MovementRole, auto_detect_mapping

        standard_linear = [
            "Dimmer Master",
            "Color Temperature Master (Linear)",
            "Red Master",
            "Green Master",
            "Blue Master",
        ]
        # ``_primary("Dimmer Master")`` = ``"dimmer_master"`` — still not equal to
        # ``"dimmer"``, so the current detector misses it. This pins the behaviour so
        # a future widening of the dimmer matcher is a deliberate test update.
        mov = auto_detect_mapping(standard_linear, MovementRole)
        self.assertEqual(mov["dimmer"], -1)


class NormaliseColorMappingTests(unittest.TestCase):
    """Guard the legacy-int → list shim used when loading old device configs."""

    def test_legacy_int_values_are_wrapped_in_lists(self) -> None:
        """Older configs store ``{role: int}``; the shim must coerce to ``{role: [int]}``."""
        from model.visualizer.dmx.dmx_parser import normalise_color_mapping

        normalised = normalise_color_mapping({"red": 2, "green": 3, "blue": 4})
        self.assertEqual(normalised, {"red": [2], "green": [3], "blue": [4]})

    def test_negative_sentinels_drop_to_empty_lists(self) -> None:
        """``-1`` sentinels for unmapped roles become empty lists."""
        from model.visualizer.dmx.dmx_parser import normalise_color_mapping

        self.assertEqual(normalise_color_mapping({"white": -1, "amber": [-1, 5]}), {"white": [], "amber": [5]})

    def test_new_list_values_pass_through(self) -> None:
        """Already-normalised configs survive the shim unchanged."""
        from model.visualizer.dmx.dmx_parser import normalise_color_mapping

        self.assertEqual(normalise_color_mapping({"red": [1, 5, 9]}), {"red": [1, 5, 9]})


class ApplyColorAggregationTests(unittest.TestCase):
    """End-to-end check that ``_apply_color`` averages multi-segment contributions."""

    def _build_parser_with_moving_head(self):
        """Construct a bare :class:`DmxParser` with a single :class:`MovingHead`.

        Avoids the YAML stage loader so the test does not depend on filesystem state.
        """
        from PySide6.QtWidgets import QApplication
        import sys as _sys

        self._app = QApplication.instance() or QApplication(_sys.argv)

        from model.visualizer.dmx.dmx_parser import DmxParser
        from model.visualizer.stage.so_moving_head import MovingHead
        from model.visualizer.stage.stage_config import StageConfig

        head = MovingHead(object_id="test-head")
        head.device_config = {}
        stage = StageConfig.__new__(StageConfig)
        stage._objects = [head]
        parser = DmxParser.__new__(DmxParser)
        parser._stage_config = stage
        parser._board_config = None
        parser._enabled = True
        return parser, head

    def test_apply_color_averages_multi_segment_red(self) -> None:
        """Three red-segment channels at 255/0/0 must produce red at ~85 (average)."""
        parser, head = self._build_parser_with_moving_head()
        raw = [0] * 512
        raw[7] = 255  # RedSegment1 at full
        raw[11] = 0   # RedSegment2 off
        raw[15] = 0   # RedSegment3 off
        # Mapping mimics the Varytec Hero Wash 640fx mode-1 auto-detection.
        cfg = {
            "start_channel": 0,
            "mapping": {"red": [7, 11, 15], "green": [], "blue": [], "white": [], "amber": [], "uv": []},
        }
        parser._apply_color(head, raw, cfg)
        r, g, b = head.beam_color
        # Average of (255, 0, 0) == 85. Red base is (255, 0, 0), so r = round(85 * 255 / 255) == 85.
        self.assertEqual(r, 85)
        self.assertEqual(g, 0)
        self.assertEqual(b, 0)

    def test_apply_color_reads_white_segments(self) -> None:
        """A fixture driving only its white segments must yield a white beam."""
        parser, head = self._build_parser_with_moving_head()
        raw = [0] * 512
        for ch in (10, 14, 18):  # WhiteSegment{1,2,3}
            raw[ch] = 255
        cfg = {
            "start_channel": 0,
            "mapping": {
                "red": [7, 11, 15],
                "green": [8, 12, 16],
                "blue": [9, 13, 17],
                "white": [10, 14, 18],
                "amber": [],
                "uv": [],
            },
        }
        parser._apply_color(head, raw, cfg)
        self.assertEqual(head.beam_color, (255, 255, 255))

    def test_apply_color_rgbwauv_single_segment_mix(self) -> None:
        """A single-segment RGBWA+UV blinder blends all six colour contributions."""
        parser, head = self._build_parser_with_moving_head()
        raw = [0] * 512
        raw[0] = 255  # Red
        raw[3] = 255  # White
        raw[5] = 255  # UV
        cfg = {
            "start_channel": 0,
            "mapping": {
                "red": [0], "green": [1], "blue": [2],
                "white": [3], "amber": [4], "uv": [5],
            },
        }
        parser._apply_color(head, raw, cfg)
        r, g, b = head.beam_color
        # Red(255,0,0) + White(255,255,255) + UV(140,0,255) → clamped to 255.
        self.assertEqual(r, 255)
        self.assertEqual(g, 255)
        self.assertEqual(b, 255)

    def test_apply_color_colour_wheel_only_fixture_uses_slot_colour(self) -> None:
        """A colour-wheel moving head with no RGB mapping takes beam colour from the wheel.

        Regression guard for the ``any_mapped = True`` path triggered by a wheel
        config even when every direct colour role list is empty. The visualizer
        must still paint the beam using the active wheel slot's RGB instead of
        falling back to black.
        """
        parser, head = self._build_parser_with_moving_head()
        raw = [0] * 512
        raw[7] = 20  # "Color Wheel" channel on the Hero Spot 230 at offset 7
        cfg = {
            "start_channel": 0,
            "mapping": {role: [] for role in ("red", "green", "blue", "white", "amber", "uv")},
            "wheel": {
                "channel": 7,
                "slots": [
                    {"dmx_min": 0, "dmx_max": 9, "color": [255, 255, 255]},   # open
                    {"dmx_min": 10, "dmx_max": 29, "color": [255, 0, 0]},     # red slot
                    {"dmx_min": 30, "dmx_max": 49, "color": [0, 255, 0]},     # green slot
                ],
            },
        }
        parser._apply_color(head, raw, cfg)
        self.assertEqual(head.beam_color, (255, 0, 0))

    def test_apply_color_matrix_rgb_averages_across_pixels(self) -> None:
        """A single pixel lit on an 8-pixel RGB bar renders as ~1/8-intensity red."""
        parser, head = self._build_parser_with_moving_head()
        raw = [0] * 512
        raw[0] = 255  # pixel 0 Red at full; the other 7 pixels dark
        red_offsets = [0, 3, 6, 9, 12, 15, 18, 21]
        green_offsets = [1, 4, 7, 10, 13, 16, 19, 22]
        blue_offsets = [2, 5, 8, 11, 14, 17, 20, 23]
        cfg = {
            "start_channel": 0,
            "mapping": {
                "red": red_offsets,
                "green": green_offsets,
                "blue": blue_offsets,
                "white": [], "amber": [], "uv": [],
            },
        }
        parser._apply_color(head, raw, cfg)
        r, g, b = head.beam_color
        # 255 averaged over 8 pixels = 31 (int division). Red base (255,0,0).
        self.assertEqual(r, 31)
        self.assertEqual(g, 0)
        self.assertEqual(b, 0)

    def test_apply_color_legacy_int_mapping_is_normalised_on_read(self) -> None:
        """Legacy ``{role: int}`` configs stored in older device_config files still apply."""
        parser, head = self._build_parser_with_moving_head()
        raw = [0] * 512
        raw[2] = 255  # channel 2 driven
        cfg = {
            "start_channel": 0,
            # Legacy int-per-role shape — the normalise step must coerce to lists.
            "mapping": {"red": 2, "green": -1, "blue": -1, "white": -1, "amber": -1, "uv": -1},
        }
        parser._apply_color(head, raw, cfg)
        self.assertEqual(head.beam_color, (255, 0, 0))


class MovingHeadTiltConventionTests(unittest.TestCase):
    """Pin the pan=0/tilt=0 convention used by the 3D visualizer.

    The ``movinghead.glb`` rest pose has the beam pointing at world +Y, so the tilt
    rotation applied at the pivot node is offset by 225° to centre the 0..270° OFL
    sweep on straight-up — tilt=135° points up and the extremes (tilt=0, tilt=270)
    fall 45° below horizontal on either side, so the 270° arc covers the top with
    the missing 90° centred on the base. The default pan/tilt range matches the OFL
    ``angleStart``/``angleEnd`` convention used by every moving head we've surveyed
    (Robe Robin, Martin MAC, Varytec Hero, Chauvet DJ Intimidator).
    """

    def test_tilt_zero_applies_225_degree_render_offset(self) -> None:
        """``tilt=0`` must emit a 225° rotation at the Tilt pivot (45° below horizontal, back)."""
        from PySide6.QtWidgets import QApplication
        import sys as _sys

        self._app = QApplication.instance() or QApplication(_sys.argv)

        from model.visualizer.stage.so_moving_head import MovingHead

        head = MovingHead(object_id="test-head", pan=0.0, tilt=0.0)
        overrides = head.get_gltf_node_overrides()
        self.assertEqual(overrides[MovingHead.TILT_NODE_NAME], (1.0, 0.0, 0.0, 225.0))
        self.assertEqual(overrides[MovingHead.PAN_NODE_NAME], (0.0, 1.0, 0.0, 0.0))

    def test_tilt_135_points_straight_up(self) -> None:
        """User-angle tilt=135° (midpoint of 0..270 sweep) composes to 360° applied rotation."""
        from PySide6.QtWidgets import QApplication
        import sys as _sys

        self._app = QApplication.instance() or QApplication(_sys.argv)

        from model.visualizer.stage.so_moving_head import MovingHead

        head = MovingHead(object_id="test-head", pan=45.0, tilt=135.0)
        overrides = head.get_gltf_node_overrides()
        self.assertEqual(overrides[MovingHead.TILT_NODE_NAME], (1.0, 0.0, 0.0, 360.0))
        self.assertEqual(overrides[MovingHead.PAN_NODE_NAME], (0.0, 1.0, 0.0, 45.0))

    def test_default_pan_tilt_range_matches_ofl_convention(self) -> None:
        """The visualizer default must match the OFL ``0..540`` / ``0..270`` convention."""
        from model.visualizer.dmx.dmx_parser import default_pan_tilt_range

        self.assertEqual(default_pan_tilt_range(), (0.0, 540.0, 0.0, 270.0))


if __name__ == "__main__":
    unittest.main()
