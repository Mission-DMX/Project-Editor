"""Unit tests for the effect-preset format, loader, and evaluator (WP5)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from model.color_hsi import ColorHSI
from model.virtual_filters.property_cues.presets import (
    EffectPreset,
    PresetHintSpec,
    PresetHintType,
    PresetKeyFrameEntry,
    PresetWarning,
    evaluate_preset,
    evaluate_warnings,
    load_preset_library,
)
from model.virtual_filters.property_cues.presets.schema import validate


_CIRCLE_USER_BLOB = {
    "name": "Circle",
    "description": "User override of circle.",
    "applies_for": "position",
    "hints": [
        {"id": "speed", "type": "float", "default": 42},
        {"id": "size", "type": "float", "default": 1},
    ],
    "kf_requests": [
        {"duration": "{{ speed }}", "channels": {"pan_value": "0.0"}},
    ],
}


class PresetLoaderTest(unittest.TestCase):
    """Loading and precedence of built-in and user presets."""

    def test_builtin_presets_load(self) -> None:
        """Verify the built-in presets (Circle, sweeps, Color Change) are available in the library.

        An empty user_dir is passed so this test is deterministic regardless of
        what the developer has locally saved under ``~/.local/share/missionDMX``
        — the preset editor's import/save flow can legitimately shadow a
        built-in with a same-named user copy.
        """
        with tempfile.TemporaryDirectory() as empty_user_dir:
            library = load_preset_library(user_dir=empty_user_dir)
        self.assertIn("Circle", library)
        self.assertTrue(library["Circle"].is_builtin)
        self.assertEqual("position", library["Circle"].applies_for)
        # Circle, Figure 8 and Lissajous use the native sin/cos trig filters
        # in the pan/tilt postprocess chain, so one preset keyframe emits the
        # value ramp's start / the end — fish fills in the shape.
        self.assertEqual(2, len(library["Circle"].kf_requests))
        # Sweep + colour-change presets ship alongside Circle.
        for name in ("Pan Sweep", "Tilt Sweep", "Color Change"):
            self.assertIn(name, library, f"built-in preset {name!r} not loaded")
            self.assertTrue(library[name].is_builtin)
        self.assertEqual("position", library["Pan Sweep"].applies_for)
        self.assertEqual("position", library["Tilt Sweep"].applies_for)
        self.assertEqual("color", library["Color Change"].applies_for)
        self.assertIn("Star", library)
        self.assertTrue(library["Star"].is_builtin)
        self.assertEqual("position", library["Star"].applies_for)
        self.assertEqual(10, len(library["Star"].kf_requests))
        for name, expected_kfs in (
            ("Figure 8", 2),
            ("Diamond", 4),
            ("Square", 4),
            ("Lissajous", 2),
            ("Circle Wall", 2),
        ):
            self.assertIn(name, library, f"built-in preset {name!r} not loaded")
            self.assertTrue(library[name].is_builtin)
            self.assertEqual("position", library[name].applies_for)
            self.assertEqual(expected_kfs, len(library[name].kf_requests))

    def test_user_shadows_builtin(self) -> None:
        """Verify a user preset with the same name shadows its built-in counterpart."""
        with tempfile.TemporaryDirectory() as tmp:
            user_dir = Path(tmp)
            (user_dir / "circle.json").write_text(json.dumps(_CIRCLE_USER_BLOB), encoding="utf-8")
            library = load_preset_library(user_dir=str(user_dir))
            self.assertIn("Circle", library)
            self.assertFalse(library["Circle"].is_builtin)
            self.assertEqual("User override of circle.", library["Circle"].description)

    def test_malformed_file_skipped(self) -> None:
        """Verify a malformed preset file is skipped without blocking valid presets from loading."""
        with tempfile.TemporaryDirectory() as tmp:
            builtin_dir = Path(tmp)
            valid_blob = {
                "name": "Pulse",
                "description": "",
                "applies_for": "dimmer",
                "hints": [],
                "kf_requests": [
                    {"duration": "0.5", "channels": {"brightness": "255"}},
                ],
            }
            (builtin_dir / "pulse.json").write_text(json.dumps(valid_blob), encoding="utf-8")
            (builtin_dir / "broken.json").write_text("{{{", encoding="utf-8")
            with tempfile.TemporaryDirectory() as empty_user_dir:
                library = load_preset_library(
                    builtin_dir=str(builtin_dir), user_dir=empty_user_dir
                )
            self.assertEqual({"Pulse"}, set(library.keys()))


class PresetEvaluatorTest(unittest.TestCase):
    """Evaluating preset kf-requests into keyframe request streams."""

    def _circle_preset(self) -> EffectPreset:
        library = load_preset_library()
        return library["Circle"]

    def _star_preset(self) -> EffectPreset:
        library = load_preset_library()
        return library["Star"]

    # The Circle preset uses the gimbal-correct floor-projection math:
    # tilt is HELD CONSTANT at ``tilt_center + atan(size/distance)`` (the
    # cone half-angle that makes the beam hit the surface at radius ``size``)
    # while pan ramps linearly through a full 360° over ``seconds``. Both
    # pan_value and tilt_value drive the direct branch (``curvesel = 0``);
    # the postprocess sin/cos filters are not used. The alternative
    # cos/sin-in-angle-space approach lives in the ``Circle Wall`` preset
    # (``NewShapePresetsEvaluateTest.test_evaluate_circle_wall_...``).
    _CIRCLE_HINTS = {
        "seconds": 12.8,
        "size": 1,
        "distance": 10,
        "pan_range_deg": 540,
        "tilt_range_deg": 270,
    }
    # One tick at 40 Hz matches the 0.025 s drop in the preset JSON.
    _RESET_TICKS = 1

    def test_evaluate_circle(self) -> None:
        """Verify evaluating Circle emits a 2-keyframe pan ramp + constant-tilt hold."""
        import math
        preset = self._circle_preset()
        requests = evaluate_preset(
            preset=preset,
            hint_values=self._CIRCLE_HINTS,
            step_start_40hz=0,
            step_duration_40hz=512,  # exactly one cycle at seconds=12.8
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        tilt_value = requests["tilt_value"]
        self.assertEqual(2, len(pan_value))
        self.assertEqual(2, len(tilt_value))

        # Pan ramps from pan_center - 180/pan_range to pan_center + 180/pan_range
        # over the cycle: with pan_center=0.5 and pan_range=540 that's
        # [0.5 - 1/3, 0.5 + 1/3] = [1/6, 5/6], a full 360° rotation.
        self.assertEqual(0, pan_value[0].timestep_40hz)
        self.assertAlmostEqual(0.5 - 180.0 / 540.0, float(pan_value[0].requested_value), places=6)
        self.assertEqual(512 - self._RESET_TICKS, pan_value[1].timestep_40hz)
        self.assertAlmostEqual(0.5 + 180.0 / 540.0, float(pan_value[1].requested_value), places=6)

        # Tilt is CONSTANT at tilt_center + atan(size/distance) * 180/π / tilt_range.
        # size=1, distance=10, tilt_range=270 → atan(0.1) * 180/π / 270
        # ≈ 5.71° / 270 ≈ 0.02114.
        expected_tilt = 0.5 + math.degrees(math.atan(1.0 / 10.0)) / 270.0
        self.assertAlmostEqual(expected_tilt, float(tilt_value[0].requested_value), places=6)
        self.assertAlmostEqual(expected_tilt, float(tilt_value[1].requested_value), places=6)

        # Curve selectors: direct branch — the postprocess sin/cos is not used.
        self.assertEqual(0, requests["pan_curvesel"][0].requested_value)
        self.assertEqual(0, requests["tilt_curvesel"][0].requested_value)

    def test_evaluate_truncates(self) -> None:
        """Verify evaluating truncates the keyframe stream when the step duration ends mid-pattern."""
        preset = self._circle_preset()
        # Step is 2 s < preset's 12.8 s; the first keyframe (ramp start) fits,
        # the ramp-end keyframe at 12.775 s would land past the step boundary
        # so the loop stops after the first emission.
        requests = evaluate_preset(
            preset=preset,
            hint_values=self._CIRCLE_HINTS,
            step_start_40hz=0,
            step_duration_40hz=80,
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        self.assertEqual(1, len(pan_value))
        self.assertEqual(0, pan_value[0].timestep_40hz)

    def test_evaluate_repeats(self) -> None:
        """Verify evaluating repeats the preset keyframe stream across multiple rotations."""
        preset = self._circle_preset()
        # 1024 ticks = 25.6 s = two full rotations → four keyframes
        # (ramp start / end per cycle).
        requests = evaluate_preset(
            preset=preset,
            hint_values=self._CIRCLE_HINTS,
            step_start_40hz=0,
            step_duration_40hz=1024,
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        self.assertEqual(4, len(pan_value))
        self.assertEqual(
            [0, 512 - self._RESET_TICKS, 512, 1024 - self._RESET_TICKS],
            [req.timestep_40hz for req in pan_value],
        )

    def test_evaluate_circle_with_offset_center(self) -> None:
        """Verify pan_center / tilt_center hints shift the DMX ramp and the tilt hold.

        With pan_center = 0.3 the pan ramp now runs from ``0.3 - 180/540`` to
        ``0.3 + 180/540``; with tilt_center = 0.7 the tilt hold moves up by
        0.2 relative to the default centre.
        """
        import math
        preset = self._circle_preset()
        hints = dict(self._CIRCLE_HINTS)
        hints["pan_center"] = 0.3
        hints["tilt_center"] = 0.7
        requests = evaluate_preset(
            preset=preset,
            hint_values=hints,
            step_start_40hz=0,
            step_duration_40hz=512,
            per_child_delay_seconds=0.0,
        )
        self.assertAlmostEqual(0.3 - 180.0 / 540.0,
                               float(requests["pan_value"][0].requested_value), places=6)
        self.assertAlmostEqual(0.3 + 180.0 / 540.0,
                               float(requests["pan_value"][1].requested_value), places=6)
        expected_tilt = 0.7 + math.degrees(math.atan(1.0 / 10.0)) / 270.0
        self.assertAlmostEqual(expected_tilt,
                               float(requests["tilt_value"][0].requested_value), places=6)

    # The Star preset ships with 10 keyframes (5 outer tips alternating with
    # 5 inner valleys). Reuse the Circle timing trick: ``seconds=10`` with a
    # 400-tick step gives one keyframe per 40 ticks.
    _STAR_HINTS = {
        "seconds": 10,
        "size": 1,
        "distance": 10,
        "pan_range_deg": 540,
        "tilt_range_deg": 270,
        "inner_ratio": 0.381966,
    }

    def test_evaluate_star(self) -> None:
        """Verify evaluating the Star preset yields the expected alternating-vertex keyframe stream."""
        preset = self._star_preset()
        requests = evaluate_preset(
            preset=preset,
            hint_values=self._STAR_HINTS,
            step_start_40hz=0,
            step_duration_40hz=400,  # one full star trace
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        tilt_value = requests["tilt_value"]
        self.assertEqual(10, len(pan_value))
        self.assertEqual(
            [i * 40 for i in range(10)],
            [req.timestep_40hz for req in pan_value],
        )
        amp_pan = 1 * 57.2958 / (10 * 540)
        amp_tilt = 1 * 57.2958 / (10 * 270)
        inner_ratio = 0.381966
        # Vertex 0 (outer, top): pan centre, tilt centre + full amp.
        self.assertAlmostEqual(0.5, float(pan_value[0].requested_value), places=4)
        self.assertAlmostEqual(0.5 + amp_tilt, float(tilt_value[0].requested_value), places=4)
        # Vertex 1 (inner): amplitude scaled by inner_ratio.
        self.assertAlmostEqual(
            0.5 + amp_pan * inner_ratio * -0.587785,
            float(pan_value[1].requested_value), places=5,
        )
        self.assertAlmostEqual(
            0.5 + amp_tilt * inner_ratio * 0.809017,
            float(tilt_value[1].requested_value), places=5,
        )
        # Vertex 5 (inner, bottom): pan centre, tilt centre - amp * inner_ratio.
        self.assertAlmostEqual(0.5, float(pan_value[5].requested_value), places=4)
        self.assertAlmostEqual(
            0.5 - amp_tilt * inner_ratio,
            float(tilt_value[5].requested_value), places=4,
        )

    def test_evaluate_star_with_offset_center(self) -> None:
        """Verify pan_center / tilt_center shift the star's centre identically to the Circle."""
        preset = self._star_preset()
        hints = dict(self._STAR_HINTS)
        hints["pan_center"] = 0.25
        hints["tilt_center"] = 0.9
        requests = evaluate_preset(
            preset=preset,
            hint_values=hints,
            step_start_40hz=0,
            step_duration_40hz=400,
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        tilt_value = requests["tilt_value"]
        amp_tilt = 1 * 57.2958 / (10 * 270)
        # Vertex 0 (outer, top): pan = pan_center, tilt = tilt_center + amp_tilt.
        self.assertAlmostEqual(0.25, float(pan_value[0].requested_value), places=4)
        self.assertAlmostEqual(0.9 + amp_tilt, float(tilt_value[0].requested_value), places=4)

    def test_color_hint_rendering(self) -> None:
        """Verify rendering a colour hint produces a ColorHSI keyframe value."""
        preset = EffectPreset(
            name="ColorBlink",
            description="",
            applies_for="color",
            hints=(
                PresetHintSpec(
                    id="start_color",
                    type=PresetHintType.COLOR,
                    default="120.0,1.0,0.5",
                ),
            ),
            kf_requests=(
                PresetKeyFrameEntry(duration_expr="1.0", channel_exprs={"color": "{{ start_color }}"}),
            ),
            source_path="",
            is_builtin=False,
        )
        requests = evaluate_preset(
            preset=preset,
            hint_values={},
            step_start_40hz=5,
            step_duration_40hz=40,
            per_child_delay_seconds=0.0,
        )
        color_requests = requests["color"]
        self.assertEqual(1, len(color_requests))
        value = color_requests[0].requested_value
        self.assertIsInstance(value, ColorHSI)
        self.assertAlmostEqual(120.0, value.hue)
        self.assertAlmostEqual(1.0, value.saturation)
        self.assertAlmostEqual(0.5, value.intensity)
        self.assertEqual(5, color_requests[0].timestep_40hz)


class NewShapePresetsEvaluateTest(unittest.TestCase):
    """Smoke-evaluate the figure-8/diamond/square/lissajous presets at their defaults."""

    _SHAPE_HINTS = {
        "seconds": 10,
        "size": 1,
        "distance": 10,
        "pan_range_deg": 540,
        "tilt_range_deg": 270,
    }

    def _preset(self, name: str) -> EffectPreset:
        library = load_preset_library()
        return library[name]

    def test_evaluate_figure_8_produces_expected_keyframes(self) -> None:
        """Verify Figure 8 emits the time-ramp pair with double-frequency tilt and sin curvesel.

        The native ``TrigonometricSin`` filter traces ``sin(360·v deg)`` on
        pan and ``sin(720·v deg)`` on tilt — that's the Gerono lemniscate /
        ∞ — so the preset only has to send the value ramp and the two
        frequencies (in degrees, matching fish's trig-filter convention).
        """
        preset = self._preset("Figure 8")
        requests = evaluate_preset(
            preset=preset,
            hint_values=self._SHAPE_HINTS,
            step_start_40hz=0,
            step_duration_40hz=400,
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        tilt_value = requests["tilt_value"]
        self.assertEqual(2, len(pan_value))
        self.assertEqual(2, len(tilt_value))
        self.assertAlmostEqual(0.0, float(pan_value[0].requested_value), places=6)
        self.assertAlmostEqual(1.0, float(pan_value[1].requested_value), places=6)
        # Both axes trace sin — pan at base frequency, tilt at double.
        self.assertEqual(1, requests["pan_curvesel"][0].requested_value)
        self.assertEqual(1, requests["tilt_curvesel"][0].requested_value)
        self.assertAlmostEqual(360.0, float(requests["pan_factor_inner"][0].requested_value), places=6)
        self.assertAlmostEqual(720.0, float(requests["tilt_factor_inner"][0].requested_value), places=6)

    def test_evaluate_diamond_produces_four_vertices(self) -> None:
        """Verify the Diamond preset lands on top/right/bottom/left vertices in order."""
        preset = self._preset("Diamond")
        requests = evaluate_preset(
            preset=preset,
            hint_values=self._SHAPE_HINTS,
            step_start_40hz=0,
            step_duration_40hz=400,
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        tilt_value = requests["tilt_value"]
        self.assertEqual(4, len(pan_value))
        self.assertEqual(4, len(tilt_value))
        amp_pan = 1 * 57.2958 / (10 * 540)
        amp_tilt = 1 * 57.2958 / (10 * 270)
        # Top: pan centre, tilt centre + amp.
        self.assertAlmostEqual(0.5, float(pan_value[0].requested_value), places=4)
        self.assertAlmostEqual(0.5 + amp_tilt, float(tilt_value[0].requested_value), places=4)
        # Right: pan centre + amp, tilt centre.
        self.assertAlmostEqual(0.5 + amp_pan, float(pan_value[1].requested_value), places=4)
        self.assertAlmostEqual(0.5, float(tilt_value[1].requested_value), places=4)
        # Bottom: pan centre, tilt centre - amp.
        self.assertAlmostEqual(0.5, float(pan_value[2].requested_value), places=4)
        self.assertAlmostEqual(0.5 - amp_tilt, float(tilt_value[2].requested_value), places=4)
        # Left: pan centre - amp, tilt centre.
        self.assertAlmostEqual(0.5 - amp_pan, float(pan_value[3].requested_value), places=4)
        self.assertAlmostEqual(0.5, float(tilt_value[3].requested_value), places=4)

    def test_evaluate_square_produces_four_corners(self) -> None:
        """Verify the Square preset lands on all four corners of the axis-aligned bbox."""
        preset = self._preset("Square")
        requests = evaluate_preset(
            preset=preset,
            hint_values=self._SHAPE_HINTS,
            step_start_40hz=0,
            step_duration_40hz=400,
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        tilt_value = requests["tilt_value"]
        self.assertEqual(4, len(pan_value))
        self.assertEqual(4, len(tilt_value))
        amp_pan = 1 * 57.2958 / (10 * 540)
        amp_tilt = 1 * 57.2958 / (10 * 270)
        corners = [
            (0.5 - amp_pan, 0.5 + amp_tilt),  # top-left
            (0.5 + amp_pan, 0.5 + amp_tilt),  # top-right
            (0.5 + amp_pan, 0.5 - amp_tilt),  # bottom-right
            (0.5 - amp_pan, 0.5 - amp_tilt),  # bottom-left
        ]
        for i, (expected_pan, expected_tilt) in enumerate(corners):
            self.assertAlmostEqual(expected_pan, float(pan_value[i].requested_value), places=4)
            self.assertAlmostEqual(expected_tilt, float(tilt_value[i].requested_value), places=4)

    def test_evaluate_lissajous_drives_trig_filter_params(self) -> None:
        """Verify Lissajous emits the time-ramp pair with freq_x / freq_y / phase on the trig channels.

        Fish's ``TrigonometricSin`` interprets ``(v + phase) · factor_inner``
        as an angle in degrees, so the preset splits the user's freq_x /
        freq_y / phase_deg hints across ``pan_factor_inner`` (= 360·freq_x),
        ``tilt_factor_inner`` (= 360·freq_y) and ``pan_phase`` (=
        phase_deg / (360·freq_x)). The trig filter then evaluates
        ``sin(360·freq_x·v + phase_deg)`` on pan.
        """
        preset = self._preset("Lissajous")
        hints = {
            **self._SHAPE_HINTS,
            "freq_x": 3,
            "freq_y": 2,
            "phase_deg": 90,
        }
        requests = evaluate_preset(
            preset=preset,
            hint_values=hints,
            step_start_40hz=0,
            step_duration_40hz=400,
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        tilt_value = requests["tilt_value"]
        self.assertEqual(2, len(pan_value))
        self.assertEqual(2, len(tilt_value))
        self.assertAlmostEqual(0.0, float(pan_value[0].requested_value), places=6)
        self.assertAlmostEqual(1.0, float(pan_value[1].requested_value), places=6)
        self.assertEqual(1, requests["pan_curvesel"][0].requested_value)
        self.assertEqual(1, requests["tilt_curvesel"][0].requested_value)
        self.assertAlmostEqual(360.0 * 3, float(requests["pan_factor_inner"][0].requested_value), places=6)
        self.assertAlmostEqual(360.0 * 2, float(requests["tilt_factor_inner"][0].requested_value), places=6)
        # The trig filter applies factor_inner to (v + phase), so the phase
        # hint shrinks by 1/(360·freq_x) to express a pure degree offset on
        # the sine itself. phase_deg=90, freq_x=3 → 90/(360·3) = 1/12.
        self.assertAlmostEqual(1.0 / 12.0, float(requests["pan_phase"][0].requested_value), places=6)
        self.assertAlmostEqual(0.0, float(requests["tilt_phase"][0].requested_value), places=6)

    def test_evaluate_circle_wall_drives_trig_filter_params(self) -> None:
        """Verify Circle Wall emits a 2-keyframe ramp + cos/sin trig config.

        Circle Wall uses the postprocess trig filters to produce a cos/sin
        pair in angle space, which projects to a circle on a surface
        perpendicular to the beam's rest direction. pan uses COS
        (``curvesel = 2``), tilt uses SIN (``curvesel = 1``), both on a
        ``value`` ramp from 0 → 1 over ``seconds``. factor_inner = 360 deg
        makes the ramp cover one full sine period; factor_outer is the
        clamped angular amplitude / axis range; offset is the center hint.
        """
        preset = self._preset("Circle Wall")
        requests = evaluate_preset(
            preset=preset,
            hint_values=self._SHAPE_HINTS,
            step_start_40hz=0,
            step_duration_40hz=400,
            per_child_delay_seconds=0.0,
        )
        pan_value = requests["pan_value"]
        tilt_value = requests["tilt_value"]
        self.assertEqual(2, len(pan_value))
        self.assertEqual(2, len(tilt_value))
        self.assertAlmostEqual(0.0, float(pan_value[0].requested_value), places=6)
        self.assertAlmostEqual(1.0, float(pan_value[1].requested_value), places=6)
        self.assertAlmostEqual(0.0, float(tilt_value[0].requested_value), places=6)
        self.assertAlmostEqual(1.0, float(tilt_value[1].requested_value), places=6)
        # Pan on COS, tilt on SIN.
        self.assertEqual(2, requests["pan_curvesel"][0].requested_value)
        self.assertEqual(1, requests["tilt_curvesel"][0].requested_value)
        # Trig amplitudes: size=1, distance=10, pan_range=540, tilt_range=270 →
        # amp_pan = 1·57.2958/(10·540), amp_tilt = 1·57.2958/(10·270).
        amp_pan = 1 * 57.2958 / (10 * 540)
        amp_tilt = 1 * 57.2958 / (10 * 270)
        self.assertAlmostEqual(amp_pan, float(requests["pan_factor_outer"][0].requested_value), places=6)
        self.assertAlmostEqual(amp_tilt, float(requests["tilt_factor_outer"][0].requested_value), places=6)
        self.assertAlmostEqual(360.0, float(requests["pan_factor_inner"][0].requested_value), places=6)
        self.assertAlmostEqual(360.0, float(requests["tilt_factor_inner"][0].requested_value), places=6)
        self.assertAlmostEqual(0.5, float(requests["pan_offset"][0].requested_value), places=6)
        self.assertAlmostEqual(0.5, float(requests["tilt_offset"][0].requested_value), places=6)


class JinjaMathExtendedFiltersTest(unittest.TestCase):
    """The shared Jinja env must expose ``sin`` / ``cos`` / ``atan`` filters and the ``pi`` global."""

    def test_sin_cos_filters_and_pi_global(self) -> None:
        """Verify ``(pi / 2) | sin`` renders to 1.0 and ``pi | cos`` renders to -1.0."""
        from controller.utils.jinja_math import get_math_enabled_jinja_env

        env = get_math_enabled_jinja_env()
        self.assertAlmostEqual(1.0, float(env.from_string("{{ (pi / 2) | sin }}").render()), places=6)
        self.assertAlmostEqual(-1.0, float(env.from_string("{{ pi | cos }}").render()), places=6)
        self.assertAlmostEqual(0.0, float(env.from_string("{{ 0 | sin }}").render()), places=6)
        self.assertAlmostEqual(1.0, float(env.from_string("{{ 0 | cos }}").render()), places=6)

    def test_atan_filter(self) -> None:
        """Verify ``1 | atan`` renders to π/4 so the Floor Circle preset's cone-angle math works."""
        import math
        from controller.utils.jinja_math import get_math_enabled_jinja_env

        env = get_math_enabled_jinja_env()
        self.assertAlmostEqual(math.pi / 4.0, float(env.from_string("{{ 1 | atan }}").render()), places=6)
        self.assertAlmostEqual(0.0, float(env.from_string("{{ 0 | atan }}").render()), places=6)


class PresetLibraryCacheTest(unittest.TestCase):
    """the module-level preset cache must be returned on subsequent calls."""

    def test_default_invocation_is_cached(self) -> None:
        """Verify ``load_preset_library()`` returns the same object on repeat calls."""
        from model.virtual_filters.property_cues.presets import (
            load_preset_library,
            reload_preset_library,
        )
        reload_preset_library()
        first = load_preset_library()
        second = load_preset_library()
        self.assertIs(first, second)
        reload_preset_library()
        third = load_preset_library()
        self.assertIsNot(first, third,
                         "reload_preset_library must drop the cache so the next call rebuilds")

    def test_custom_dir_bypasses_cache(self) -> None:
        """Verify passing a custom dir does not return the cached default library."""
        from model.virtual_filters.property_cues.presets import load_preset_library
        with tempfile.TemporaryDirectory() as tmp:
            empty = load_preset_library(builtin_dir=tmp, user_dir=tmp)
            self.assertEqual({}, empty)


class PresetTemplateCacheTest(unittest.TestCase):
    """Jinja template compilations must be cached across evaluations."""

    def test_template_cache_reuses_compiled_templates(self) -> None:
        """Verify evaluating the same expression twice returns the same compiled template."""
        from model.virtual_filters.property_cues.presets.evaluator import (
            _TEMPLATE_CACHE,
            _compile_template,
            clear_template_cache,
        )
        from controller.utils.jinja_math import get_math_enabled_jinja_env

        clear_template_cache()
        env = get_math_enabled_jinja_env()
        a = _compile_template(env, "{{ x }}")
        b = _compile_template(env, "{{ x }}")
        self.assertIs(a, b)
        self.assertIn("{{ x }}", _TEMPLATE_CACHE)
        clear_template_cache()
        self.assertNotIn("{{ x }}", _TEMPLATE_CACHE)


class PresetHintValidationTest(unittest.TestCase):
    """unknown hints must be tolerated; min/max must be enforced."""

    def _dimmer_preset(self, hints: tuple[PresetHintSpec, ...]) -> EffectPreset:
        return EffectPreset(
            name="P", description="", applies_for="dimmer", hints=hints,
            kf_requests=(
                PresetKeyFrameEntry(
                    duration_expr="1.0",
                    channel_exprs={"brightness_raw": "{{ speed }}"},
                ),
            ),
            source_path="",
            is_builtin=False,
        )

    def test_unknown_hint_is_warning_not_error(self) -> None:
        """Regression: unknown hint ids are dropped with a warning (not raised)."""
        preset = self._dimmer_preset(
            hints=(PresetHintSpec(id="speed", type=PresetHintType.FLOAT, default=0.5),),
        )
        # Provided hints include a renamed/removed id -- evaluation should
        # still succeed using the known hint's default.
        result = evaluate_preset(
            preset, {"speed": 0.3, "legacy_removed": 1.0},
            step_start_40hz=0, step_duration_40hz=40, per_child_delay_seconds=0.0,
        )
        self.assertIn("brightness_raw", result)
        self.assertEqual(0.3, float(result["brightness_raw"][0].requested_value))

    def test_min_max_clamp_numeric_hint(self) -> None:
        """Regression: numeric hint values outside [min, max] are clamped."""
        preset = self._dimmer_preset(
            hints=(PresetHintSpec(
                id="speed", type=PresetHintType.FLOAT,
                default=0.5, minimum=0.0, maximum=1.0,
            ),),
        )
        result = evaluate_preset(
            preset, {"speed": 999.0},
            step_start_40hz=0, step_duration_40hz=40, per_child_delay_seconds=0.0,
        )
        # Clamped to maximum=1.0.
        self.assertEqual(1.0, float(result["brightness_raw"][0].requested_value))

        result_neg = evaluate_preset(
            preset, {"speed": -2.0},
            step_start_40hz=0, step_duration_40hz=40, per_child_delay_seconds=0.0,
        )
        self.assertEqual(0.0, float(result_neg["brightness_raw"][0].requested_value))

    def test_int_hint_clamped_and_rounded(self) -> None:
        """Regression: int hints respect min/max and are coerced to int."""
        preset = EffectPreset(
            name="P", description="", applies_for="gobo",
            hints=(PresetHintSpec(
                id="wheel", type=PresetHintType.INT, default=0,
                minimum=0, maximum=5,
            ),),
            kf_requests=(
                PresetKeyFrameEntry(
                    duration_expr="1.0",
                    channel_exprs={"goboslot_0": "{{ wheel }}"},
                ),
            ),
            source_path="",
            is_builtin=False,
        )
        result = evaluate_preset(
            preset, {"wheel": 42.7},
            step_start_40hz=0, step_duration_40hz=40, per_child_delay_seconds=0.0,
        )
        # Clamped to max=5, coerced to int.
        self.assertEqual(5.0, float(result["goboslot_0"][0].requested_value))


class PresetSchemaTest(unittest.TestCase):
    """Hand-written validator for the preset JSON schema."""

    def test_schema_validate_pass_fail(self) -> None:
        """Verify the schema validator accepts well-formed presets and reports missing fields."""
        good = {
            "name": "Pulse",
            "description": "",
            "applies_for": "dimmer",
            "hints": [{"id": "x", "type": "float", "default": 1}],
            "kf_requests": [
                {"duration": "1.0", "channels": {"brightness": "255"}},
            ],
        }
        self.assertEqual([], validate(good))
        bad = {
            "name": "Pulse",
            "kf_requests": [
                {"duration": "1.0", "channels": {"brightness": "255"}},
            ],
        }
        errors = validate(bad)
        self.assertTrue(any("applies_for" in message for message in errors))


class PresetChannelTransitionTest(unittest.TestCase):
    """Schema, loader, and evaluator handling of per-channel transition overrides."""

    def test_schema_accepts_channel_transitions(self) -> None:
        """Verify a valid ``channel_transitions`` map passes schema validation."""
        blob = {
            "name": "Pulse",
            "applies_for": "dimmer",
            "kf_requests": [
                {
                    "duration": "1.0",
                    "channels": {"brightness": "255"},
                    "channel_transitions": {"brightness": "sig"},
                },
            ],
        }
        self.assertEqual([], validate(blob))

    def test_schema_rejects_unknown_transition(self) -> None:
        """Verify the validator flags a transition code not in TransferFunction.values()."""
        blob = {
            "name": "Pulse",
            "applies_for": "dimmer",
            "kf_requests": [
                {
                    "duration": "1.0",
                    "channels": {"brightness": "255"},
                    "channel_transitions": {"brightness": "wiggle"},
                },
            ],
        }
        errors = validate(blob)
        self.assertTrue(any("channel_transitions" in msg for msg in errors))

    def test_loader_reads_channel_transitions(self) -> None:
        """Verify the loader surfaces ``channel_transitions`` on PresetKeyFrameEntry."""
        blob = {
            "name": "Pulse",
            "applies_for": "dimmer",
            "hints": [],
            "kf_requests": [
                {
                    "duration": "1.0",
                    "channels": {"brightness": "255"},
                    "channel_transitions": {"brightness": "e_i"},
                },
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            builtin = Path(tmp) / "builtin"
            builtin.mkdir()
            (builtin / "pulse.json").write_text(json.dumps(blob), encoding="utf-8")
            with tempfile.TemporaryDirectory() as empty_user:
                library = load_preset_library(builtin_dir=str(builtin), user_dir=empty_user)
        self.assertIn("Pulse", library)
        entry = library["Pulse"].kf_requests[0]
        self.assertEqual({"brightness": "e_i"}, dict(entry.channel_transitions))

    def test_evaluator_honours_per_channel_transition(self) -> None:
        """Verify ``evaluate_preset`` uses per-channel transitions over the default."""
        from model.filter_data.transfer_function import TransferFunction

        preset = EffectPreset(
            name="Mixed",
            description="",
            applies_for="dimmer",
            hints=(),
            kf_requests=(
                PresetKeyFrameEntry(
                    duration_expr="1.0",
                    channel_exprs={"brightness": "128", "white": "64"},
                    channel_transitions={"brightness": "sig"},
                ),
            ),
            source_path="",
            is_builtin=False,
        )
        requests = evaluate_preset(
            preset=preset,
            hint_values={},
            step_start_40hz=0,
            step_duration_40hz=40,
            per_child_delay_seconds=0.0,
            default_transition=TransferFunction.EDGE,
        )
        self.assertEqual(TransferFunction.SIGMOIDAL, requests["brightness"][0].transition)
        # No override on "white" so the default_transition argument wins.
        self.assertEqual(TransferFunction.EDGE, requests["white"][0].transition)

    def test_compiler_passes_assignment_transition_to_evaluator(self) -> None:
        """Verify ``compiler._emit_requests`` converts the assignment transition and forwards it.

        Tests the thin wire layer between ``PresetPropertyAssignment.transition``
        (a string code like ``"sig"``) and ``evaluate_preset(default_transition=…)``.
        """
        from model.filter_data.transfer_function import TransferFunction
        from model.virtual_filters.property_cues.compiler import _emit_requests
        from model.virtual_filters.property_cues.model import PresetPropertyAssignment

        library = {
            "SigPreset": EffectPreset(
                name="SigPreset",
                description="",
                applies_for="dimmer",
                hints=(),
                kf_requests=(
                    PresetKeyFrameEntry(
                        duration_expr="1.0",
                        channel_exprs={"brightness": "100"},
                    ),
                ),
                source_path="",
                is_builtin=False,
            ),
        }
        assignment = PresetPropertyAssignment(preset_id="SigPreset", transition="sig")
        result = _emit_requests(
            assignment=assignment,
            property_id="dimmer",
            step_start=0,
            step_duration=40,
            child_index=0,
            library=library,
            fixture_kwargs={},
        )
        self.assertIn("brightness", result)
        self.assertEqual(TransferFunction.SIGMOIDAL, result["brightness"][0].transition)

    def test_evaluator_missing_transition_uses_default(self) -> None:
        """Verify absent channel_transitions fall back to the default_transition argument."""
        from model.filter_data.transfer_function import TransferFunction

        preset = EffectPreset(
            name="Plain",
            description="",
            applies_for="dimmer",
            hints=(),
            kf_requests=(
                PresetKeyFrameEntry(
                    duration_expr="1.0",
                    channel_exprs={"brightness": "128"},
                ),
            ),
            source_path="",
            is_builtin=False,
        )
        requests = evaluate_preset(
            preset=preset,
            hint_values={},
            step_start_40hz=0,
            step_duration_40hz=40,
            per_child_delay_seconds=0.0,
            default_transition=TransferFunction.EASE_OUT,
        )
        self.assertEqual(TransferFunction.EASE_OUT, requests["brightness"][0].transition)


class PresetWarningTest(unittest.TestCase):
    """Validation, loading and evaluation of the new ``warnings[]`` block."""

    def _preset_with_warnings(
        self, warnings: tuple[PresetWarning, ...],
    ) -> EffectPreset:
        return EffectPreset(
            name="Sparkle",
            description="",
            applies_for="dimmer",
            hints=(
                PresetHintSpec(id="speed", type=PresetHintType.FLOAT, default=1.0),
            ),
            kf_requests=(
                PresetKeyFrameEntry(
                    duration_expr="1.0",
                    channel_exprs={"brightness": "255"},
                ),
            ),
            source_path="",
            is_builtin=False,
            warnings=warnings,
        )

    def test_schema_accepts_warnings_block(self) -> None:
        """A preset JSON with a well-formed warnings array validates cleanly."""
        blob = {
            "name": "P", "applies_for": "dimmer", "kf_requests": [],
            "warnings": [
                {"when": "step_duration_seconds < 1", "message": "Step too short."},
            ],
        }
        self.assertEqual([], validate(blob))

    def test_schema_rejects_warnings_missing_fields(self) -> None:
        """Warning entries missing ``when`` or ``message`` are called out."""
        blob = {
            "name": "P", "applies_for": "dimmer", "kf_requests": [],
            "warnings": [
                {"when": "True"},
                {"message": "Oops"},
                "not-an-object",
            ],
        }
        errors = validate(blob)
        self.assertTrue(any("warnings[0] missing required field 'message'" in e for e in errors))
        self.assertTrue(any("warnings[1] missing required field 'when'" in e for e in errors))
        self.assertTrue(any("warnings[2] must be an object" in e for e in errors))

    def test_loader_builds_warning_tuple(self) -> None:
        """The loader populates ``EffectPreset.warnings`` from the JSON blob."""
        blob = {
            "name": "Flash", "applies_for": "dimmer", "kf_requests": [],
            "warnings": [
                {"when": "speed > 10", "message": "Fast strobe {{ speed }} Hz"},
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            builtin_dir = Path(tmp)
            (builtin_dir / "flash.json").write_text(json.dumps(blob), encoding="utf-8")
            with tempfile.TemporaryDirectory() as empty_user_dir:
                library = load_preset_library(
                    builtin_dir=str(builtin_dir), user_dir=empty_user_dir,
                )
        preset = library["Flash"]
        self.assertEqual(1, len(preset.warnings))
        self.assertEqual("speed > 10", preset.warnings[0].when)

    def test_evaluate_warnings_renders_when_active(self) -> None:
        """A truthy ``when`` renders the message template with hint values."""
        preset = self._preset_with_warnings((
            PresetWarning(
                when="step_duration_seconds < speed * child_count",
                message="Step ({{ step_duration_seconds }}s) shorter than span.",
            ),
        ))
        messages = evaluate_warnings(
            preset, hint_values={"speed": 2.0},
            step_duration_seconds=1.0, child_count=4,
        )
        self.assertEqual(["Step (1.0s) shorter than span."], messages)

    def test_evaluate_warnings_skips_falsy(self) -> None:
        """A falsy ``when`` suppresses the warning without rendering the message."""
        preset = self._preset_with_warnings((
            PresetWarning(when="False", message="never shown"),
            PresetWarning(when="0", message="also never shown"),
            PresetWarning(when="speed > 999", message="above the hint cap"),
        ))
        self.assertEqual([], evaluate_warnings(
            preset, hint_values={}, step_duration_seconds=5.0, child_count=2,
        ))

    def test_evaluate_warnings_when_is_expression_not_template(self) -> None:
        """Verify ``when`` is parsed as a Jinja expression, not a template.

        A literal template string like ``"5 > 10"`` renders to the non-empty
        string ``"5 > 10"`` and would be truthy if treated as text; parsed as
        an expression it evaluates to ``False``. This is the key semantic the
        shipped presets rely on when they author bare comparisons.
        """
        preset = self._preset_with_warnings((
            PresetWarning(when="5 > 10", message="never shown"),
            PresetWarning(when="step_duration_seconds < speed", message="step too short"),
        ))
        messages = evaluate_warnings(
            preset, hint_values={"speed": 10.0},
            step_duration_seconds=1.0, child_count=2,
        )
        self.assertEqual(["step too short"], messages)

    def test_evaluate_warnings_tolerates_broken_expressions(self) -> None:
        """A malformed Jinja expression is logged and skipped, not raised."""
        preset = self._preset_with_warnings((
            PresetWarning(when="nope +)(", message="unused"),
            PresetWarning(when="True", message="valid"),
        ))
        self.assertEqual(["valid"], evaluate_warnings(
            preset, hint_values={}, step_duration_seconds=5.0, child_count=2,
        ))

    def test_evaluate_warnings_no_warnings_returns_empty(self) -> None:
        """A preset without a ``warnings`` block returns an empty list cheaply."""
        preset = self._preset_with_warnings(())
        self.assertEqual([], evaluate_warnings(
            preset, hint_values={}, step_duration_seconds=5.0, child_count=2,
        ))


if __name__ == "__main__":
    unittest.main()
