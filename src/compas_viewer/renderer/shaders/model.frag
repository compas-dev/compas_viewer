#version 330 core

// Inputs
in vec4 vertex_color;
in vec3 ec_pos;
in vec3 ec_vertex_normal;
in float is_selected;
in float show;
in float show_points;
in float show_lines;
in float show_faces;
in vec4 instance_color;
in float object_opacity;
flat in int is_arrowhead;

// Uniforms
uniform float opacity;
uniform bool is_lighted;
uniform bool orthographic_light;
uniform vec3 selection_color;
uniform vec3 selection_contrast;
uniform bool use_selection_color_directly;
uniform bool use_selection_contrast;
uniform int element_type;
uniform bool is_instance;
uniform bool is_grid;
uniform bool measurement_faces_visible;
uniform bool opaque_face_pass;

out vec4 fragColor;

void main() {
    // Early visibility checks
    if (show == 0.0 || 
        (element_type == 0 && show_points == 0.0) ||
        (element_type == 1 && show_lines == 0.0) ||
        (element_type == 2 && show_faces == 0.0) ||
        (element_type == 3 && show_points == 0.0 && show_lines == 0.0 && (show_faces == 0.0 || !measurement_faces_visible)) ||
        (is_instance && is_grid)) {
        discard;
    }

    // Handle instanced objects
    if (is_instance) {
        fragColor = instance_color;
        return;
    }

    // The replacement viewport can change object opacity without moving
    // triangles between index buffers. Intrinsically translucent colors
    // use the unrestricted pass.
    if (element_type == 2 && opaque_face_pass && object_opacity < 1.0) {
        discard;
    }

    // Calculate color and alpha
    float alpha = opacity * object_opacity * vertex_color.a;
    vec3 color = vertex_color.rgb;

    // Handle selection highlighting
    if (is_selected > 0.5) {
        float scale = element_type == 0 ? 0.9 : element_type == 1 ? 0.8 : 1.0;
        bool contrast = use_selection_contrast && show_faces > 0.5 && element_type != 2;
        vec3 highlight = contrast ? selection_contrast : selection_color;
        color = use_selection_color_directly ? highlight : selection_color * scale;
        alpha = max(alpha, 0.5);
    }

#ifdef ROUND_POINT_MARKERS
    // Draw circular points.
    if (element_type == 0 || element_type == 3) {
        vec2 center = gl_PointCoord - vec2(0.5);
        if (length(center) > 0.5) {
            discard;
        }
    }
#endif

    // Apply lighting if needed
    if (is_lighted && element_type == 2 && !is_grid && is_arrowhead == 0) {
        vec3 face_normal = cross(dFdx(ec_pos), dFdy(ec_pos));
        vec3 ec_normal = normalize(dot(ec_vertex_normal, ec_vertex_normal) > 0.0 ? ec_vertex_normal : face_normal);
        vec3 L = orthographic_light ? vec3(0.0, 0.0, 1.0) : normalize(-ec_pos);
        fragColor = vec4(color * dot(ec_normal, L), alpha);
    } else {
        fragColor = vec4(color, alpha);
    }
}
