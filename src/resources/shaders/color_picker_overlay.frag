#version 410 core

// Second pass of the chromaticity diagram.  Samples the cached diagram
// texture (produced by color_picker_chromaticity.frag with uDrawCursor=0)
// and overlays the crosshair at uCursorXY.  This keeps mouse-drag updates
// cheap by avoiding the per-pixel point-in-polygon / distance-to-segment
// loops the main shader runs.

in vec2 vXY;
in vec2 vUV;
layout(location = 0) out vec4 outColor;

uniform sampler2D uDiagram;
uniform vec2  uCursorXY;
uniform float uPixelPerXYUnit;
uniform vec2  uDomain;

void main() {
    vec3 srgb = texture(uDiagram, vUV).rgb;

    vec2 xy = vXY * uDomain;
    vec2 dcursor = (xy - uCursorXY) * uPixelPerXYUnit;
    float arm = 10.0;
    float thick_outer = 3.0;
    float thick_inner = 1.0;
    bool on_arm = (abs(dcursor.x) <= arm && abs(dcursor.y) <= thick_outer) ||
                  (abs(dcursor.y) <= arm && abs(dcursor.x) <= thick_outer);
    bool on_inner = (abs(dcursor.x) <= arm - 1.0 && abs(dcursor.y) <= thick_inner) ||
                    (abs(dcursor.y) <= arm - 1.0 && abs(dcursor.x) <= thick_inner);
    if (on_arm) {
        srgb = on_inner ? vec3(1.0) : vec3(0.0);
    }

    outColor = vec4(srgb, 1.0);
}
