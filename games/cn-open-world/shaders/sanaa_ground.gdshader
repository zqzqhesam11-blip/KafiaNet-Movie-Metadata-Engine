shader_type spatial;
render_mode diffuse_burley, specular_schlick_ggx;
uniform vec4 base_tint : source_color = vec4(0.50, 0.45, 0.36, 1.0);
uniform int surface_kind = 0;
uniform float base_roughness = 0.95;
varying vec3 local_position;
float hash21(vec2 p) {
 vec3 p3 = fract(vec3(p.xyx) * 0.1031);
 p3 += dot(p3, p3.yzx + 33.33);
 return fract((p3.x + p3.y) * p3.z);
}
float noise21(vec2 p) {
 vec2 i = floor(p);
 vec2 f = fract(p);
 f = f * f * (3.0 - 2.0 * f);
 return mix(mix(hash21(i), hash21(i + vec2(1.0, 0.0)), f.x), mix(hash21(i + vec2(0.0, 1.0)), hash21(i + vec2(1.0, 1.0)), f.x), f.y);
}
void vertex() { local_position = VERTEX; }
void fragment() {
 vec2 p = local_position.xz;
 float broad = noise21(p * 0.11);
 float grain = noise21(p * 5.5);
 float micro = noise21(p * 31.0);
 float pattern = 0.0;
 float shade = 1.0;
 if (surface_kind == 0) {
  float ripple = noise21(vec2(p.x * 0.14 + broad * 1.7, p.y * 0.42));
  pattern = (broad - 0.5) * 0.18 + (grain - 0.5) * 0.10 + (micro - 0.5) * 0.05;
  shade = 1.0 - smoothstep(0.78, 0.98, ripple) * 0.06;
 } else if (surface_kind == 1) {
  float aggregate = hash21(floor(p * 7.0));
  pattern = (broad - 0.5) * 0.12 + (grain - 0.5) * 0.13 + (micro - 0.5) * 0.08;
  shade = 0.92 + aggregate * 0.10;
 } else {
  vec2 tile = fract(p / 1.8);
  float edge = min(min(tile.x, 1.0 - tile.x), min(tile.y, 1.0 - tile.y));
  float joint = 1.0 - smoothstep(0.012, 0.035, edge);
  pattern = (broad - 0.5) * 0.11 + (grain - 0.5) * 0.06 - joint * 0.08;
  shade = 0.94 + hash21(floor(p / 1.8)) * 0.08;
 }
 ALBEDO = max(base_tint.rgb * (1.0 + pattern) * shade, vec3(0.015));
 ROUGHNESS = clamp(base_roughness + (micro - 0.5) * 0.08, 0.78, 1.0);
 METALLIC = 0.0;
 SPECULAR = 0.08;
}
