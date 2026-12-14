#version 440
// Ultron orb: samples the plasma texture in polar space so the swirl can turn,
// the rim can ripple while speaking, and the core can flare with the voice.

layout(location = 0) in vec2 qt_TexCoord0;
layout(location = 0) out vec4 fragColor;

layout(std140, binding = 0) uniform buf {
    mat4 qt_Matrix;
    float qt_Opacity;
    float time;     // seconds, constant clock
    float energy;   // 0..1 how hard the rim ripples (speaking)
    float level;    // 0..1 instantaneous loudness, makes the core flare
    float spin;     // radians, overall swirl rotation
    float breath;   // -1..1 slow idle breathing
};

layout(binding = 1) uniform sampler2D source;

const float PI = 3.14159265;

void main() {
    // The item is larger than the orb so ripples and glow have room.
    // Map item space so the orb texture fills the middle `inner` fraction.
    const float inner = 0.78;
    vec2 p = (qt_TexCoord0 - 0.5) / inner;
    float r = length(p);
    float a = atan(p.y, p.x);

    // Rim ripple: a few travelling waves whose strength follows the voice.
    float wave = sin(a * 5.0 + time * 5.3) * 0.55
               + sin(a * 3.0 - time * 3.7) * 0.35
               + sin(a * 8.0 + time * 9.1) * 0.10;
    float wobble = energy * 0.055 * wave + breath * 0.012 - level * 0.035;
    // Ripple mostly at the rim, barely in the core.
    float rs = r / (1.0 + wobble * smoothstep(0.05, 0.5, r));

    // Swirl: everything turns, the inside a little faster than the rim.
    float twist = spin + (0.5 - rs) * energy * 0.8 * sin(time * 0.35);
    float as = a - twist;

    vec2 uv = 0.5 + vec2(cos(as), sin(as)) * rs;
    vec3 col = vec3(0.0);
    if (uv.x >= 0.0 && uv.x <= 1.0 && uv.y >= 0.0 && uv.y <= 1.0)
        col = texture(source, uv).rgb;

    // Core flare with loudness, rim fades softly into the halo.
    float core = 1.0 - smoothstep(0.0, 0.32, rs);
    col *= 1.0 + core * (0.35 * energy + 1.1 * level);
    col += vec3(1.0, 0.55, 0.35) * core * core * level * 0.35;

    // Outer halo, breathing and growing while speaking.
    float halo = exp(-pow(max(r - 0.40, 0.0) * 7.0, 2.0)) * smoothstep(0.30, 0.42, r);
    col += vec3(0.9, 0.06, 0.03) * halo * (0.22 + 0.08 * breath + 0.45 * energy);

    // Black is transparency: output premultiplied colour with alpha = brightness.
    col = clamp(col, 0.0, 1.0);
    float alpha = max(col.r, max(col.g, col.b));
    fragColor = vec4(col, alpha) * qt_Opacity;
}
