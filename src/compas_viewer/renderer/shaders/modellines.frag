#version 330 core

// Inputs
in vec4 g_vertex_color;
in vec3 g_ec_pos;
in float g_is_selected;
in float g_show;
in float g_show_points;
in float g_show_lines;
in float g_show_faces;
in vec4 g_instance_color;
in float g_object_opacity;
noperspective in vec2 g_pick_position;
flat in float g_pick_radius;
flat in vec3 g_marker_start;
flat in vec3 g_marker_end;

// Uniforms
uniform float opacity;
uniform bool is_lighted;
uniform vec3 selection_color;
uniform vec3 selection_contrast;
uniform bool use_selection_color_directly;
uniform bool use_selection_contrast;
uniform int element_type;
uniform bool is_instance;
uniform bool is_grid;

out vec4 fragColor;

bool inside_marker(vec3 marker) {
    vec2 offset = gl_FragCoord.xy - marker.xy;
    return marker.z > 0.0 && dot(offset, offset) < marker.z * marker.z;
}

void main() {
    // Early visibility checks
    if (g_show == 0.0 || 
        (element_type == 0 && g_show_points == 0.0) ||
        (element_type == 1 && g_show_lines == 0.0) ||
        (element_type == 2 && g_show_faces == 0.0) ||
        (is_instance && is_grid)) {
        discard;
    }

    if (inside_marker(g_marker_start) || inside_marker(g_marker_end)) {
        discard;
    }

    // Handle instanced objects
    if (is_instance) {
        if (g_pick_radius > 0.0 && dot(g_pick_position, g_pick_position) > g_pick_radius * g_pick_radius) {
            discard;
        }
        fragColor = g_instance_color;
        return;
    }

    // Calculate color and alpha
    float alpha = opacity * g_object_opacity * g_vertex_color.a;
    vec3 color = g_vertex_color.rgb;

    // Handle selection highlighting
    if (g_is_selected > 0.5) {
        float scale = element_type == 0 ? 0.9 : element_type == 1 ? 0.8 : 1.0;
        bool contrast = use_selection_contrast && g_show_faces > 0.5 && element_type != 2;
        vec3 highlight = contrast ? selection_contrast : selection_color;
        color = use_selection_color_directly ? highlight : selection_color * scale;
        alpha = max(alpha, 0.5);
    }

    // Draw circular points
    if (element_type == 0) {
        vec2 center = gl_PointCoord - vec2(0.5);
        if (length(center) > 0.5) {
            discard;
        }
    }

    // Apply lighting if needed
    if (is_lighted && !is_grid) {
        vec3 ec_normal = normalize(cross(dFdx(g_ec_pos), dFdy(g_ec_pos)));
        vec3 L = normalize(-g_ec_pos);
        fragColor = vec4(color * dot(ec_normal, L), alpha);
    } else {
        fragColor = vec4(color, alpha);
    }
}
