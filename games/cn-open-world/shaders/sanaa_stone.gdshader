shader_type spatial;
render_mode cull_disabled, diffuse_burley, specular_schlick_ggx;
uniform vec4 base_tint : source_color = vec4(0.78, 0.72, 0.62, 1.0);
uniform float block_width = 0.82;
uniform float block_height = 0.38;
uniform float weathering = 0.16;
uniform float base_roughness = 0.88;
varying vec3 local_position;
varying vec3 local_normal;
float hash21(vec2 p) {
 vec3 p3 = fract(vec3(p.xyx) * 0.1031);
 p3 += dot(p3, p3.yzx + 33.33);
 return fract((p3.x + p3.y) * p3.z);
}
float value_noise(vec2 p) {
 vec2 i = floor(p);
 vec2 f = fract(p);
 f = f * f * (3.0 - 2.0 * f);
 float a = hash21(i);
 float b = hash21(i + vec2(1.0, 0.0));
 float c = hash21(i + vec2(0.0, 1.0));
 float d = hash21(i + vec2(1.0, 1.0));
 return mix(mix(a, b, f.x), mix(c, d, f.x), f.y);
}
void vertex() {
 local_position = VERTEX;
 local_normal = NORMAL;
}
void fragment() {
 vec3 n = normalize(local_normal);
 bool roof_face = abs(n.y) > 0.72;
 vec2 surface_uv;
 if (roof_face) {
  surface_uv = local_position.xz;
 } else {
  vec2 tangent = normalize(vec2(-n.z, n.x));
  surface_uv = vec2(dot(local_position.xz, tangent), local_position.y);
 }
 float coarse_noise = value_noise(surface_uv * 0.34);
 float medium_noise = value_noise(surface_uv * 2.8);
 float fine_noise = value_noise(surface_uv * 18.0);
 float seam = 0.0;
 float cell_noise = 0.0;
 if (roof_face) {
  vec2 tile_coord = surface_uv / vec2(0.72, 0.72);
  vec2 tile_id = floor(tile_coord);
  vec2 tile = fract(tile_coord);
  float edge = min(min(tile.x, 1.0 - tile.x), min(tile.y, 1.0 - tile.y));
  seam = 1.0 - smoothstep(0.018, 0.052, edge);
  cell_noise = hash21(tile_id) * 0.10 - 0.05;
 } else {
  vec2 block_coord = surface_uv / vec2(max(block_width, 0.25), max(block_height, 0.18));
  vec2 block_id = floor(block_coord);
  vec2 block = fract(block_coord);
  block.x = fract(block.x + mod(block_id.y, 2.0) * 0.5);
  float edge = min(min(block.x, 1.0 - block.x), min(block.y, 1.0 - block.y));
  seam = 1.0 - smoothstep(0.012, 0.045, edge);
  cell_noise = hash21(block_id) * 0.13 - 0.065;
 }
 float mineral_variation = (coarse_noise - 0.5) * 0.15 + (medium_noise - 0.5) * 0.10 + (fine_noise - 0.5) * 0.045;
 float stains = smoothstep(0.54, 0.90, value_noise(surface_uv * 0.11)) * weathering;
 vec3 stone = base_tint.rgb * (1.0 + mineral_variation + cell_noise - stains);
 stone *= mix(1.0, 0.72, seam);
 if (roof_face) stone *= 0.94;
 ALBEDO = max(stone, vec3(0.025));
 ROUGHNESS = clamp(base_roughness + fine_noise * 0.06 + seam * 0.04, 0.68, 1.0);
 METALLIC = 0.0;
 SPECULAR = 0.18;
}
