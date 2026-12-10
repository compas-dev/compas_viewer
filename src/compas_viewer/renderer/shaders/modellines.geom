#version 330 core

layout (lines) in;
layout (triangle_strip, max_vertices = 12) out;

// from vertex shader
in vec4 vertex_color[];
in vec3 ec_pos[];
in float is_selected[];
in float show[];
in float show_points[];
in float show_lines[];
in float show_faces[];
in vec4 instance_color[];
in float object_opacity[];
in float linewidth[];
in float marker_radius[];

// to fragment shader
out vec4 g_vertex_color;
out vec3 g_ec_pos;
out float g_is_selected;
out float g_show;
out float g_show_points;
out float g_show_lines;
out float g_show_faces;
out vec4 g_instance_color;
out float g_object_opacity;
noperspective out vec2 g_pick_position;
flat out float g_pick_radius;
flat out vec3 g_marker_start;
flat out vec3 g_marker_end;

uniform vec2 viewport; // The (width, height) of the viewport in pixels
uniform vec2 framebuffer_size;
uniform bool round_pick_caps;

vec3 marker_start;
vec3 marker_end;

void emit_stroke_vertex(int endpoint, vec2 position, vec2 pick_position, float pick_radius) {
    vec4 clip = gl_in[endpoint].gl_Position;
    gl_Position = vec4(position * clip.w, clip.zw);
    g_vertex_color = vertex_color[endpoint];
    g_ec_pos = ec_pos[endpoint];
    g_is_selected = is_selected[endpoint];
    g_show = show[endpoint];
    g_show_points = show_points[endpoint];
    g_show_lines = show_lines[endpoint];
    g_show_faces = show_faces[endpoint];
    g_instance_color = instance_color[endpoint];
    g_object_opacity = object_opacity[endpoint];
    g_pick_position = pick_position;
    g_pick_radius = pick_radius;
    g_marker_start = marker_start;
    g_marker_end = marker_end;
    EmitVertex();
}

void emit_pick_cap(int endpoint, vec2 center, vec2 extension, vec2 offset, float radius) {
    // Keep each cap at its endpoint's depth and the segment's depth interpolation intact.
    emit_stroke_vertex(endpoint, center - offset, vec2(0.0, -radius), radius);
    emit_stroke_vertex(endpoint, center + offset, vec2(0.0, radius), radius);
    emit_stroke_vertex(endpoint, center + extension - offset, vec2(radius, -radius), radius);
    emit_stroke_vertex(endpoint, center + extension + offset, vec2(radius, radius), radius);
    EndPrimitive();
}

void main() {
    vec2 p1 = gl_in[0].gl_Position.xy / gl_in[0].gl_Position.w;
    vec2 p2 = gl_in[1].gl_Position.xy / gl_in[1].gl_Position.w;
    marker_start = vec3((p1 + 1.0) * 0.5 * framebuffer_size, marker_radius[0]);
    marker_end = vec3((p2 + 1.0) * 0.5 * framebuffer_size, marker_radius[1]);
    vec2 direction = p2 - p1;
    float width = linewidth[0];

    if (round_pick_caps) {
        // Work in logical pixels so caps stay round at any aspect ratio.
        direction *= viewport * 0.5;
        if (dot(direction, direction) == 0.0) {
            return;
        }
    }

    vec2 tangent = normalize(direction);
    vec2 offset = vec2(-tangent.y, tangent.x) * width / viewport;
    emit_stroke_vertex(0, p1 - offset, vec2(0.0), 0.0);
    emit_stroke_vertex(0, p1 + offset, vec2(0.0), 0.0);
    emit_stroke_vertex(1, p2 - offset, vec2(0.0), 0.0);
    emit_stroke_vertex(1, p2 + offset, vec2(0.0), 0.0);
    EndPrimitive();

    if (round_pick_caps) {
        vec2 extension = tangent * width / viewport;
        float radius = width * 0.5;
        emit_pick_cap(0, p1, -extension, offset, radius);
        emit_pick_cap(1, p2, extension, offset, radius);
    }
}
