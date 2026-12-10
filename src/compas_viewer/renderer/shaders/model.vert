#version 330 core

// Inputs
in vec3 position;
in vec4 color;
in float object_index;
in vec3 vertex_normal;
in vec4 arrowhead;

// Uniforms
uniform mat4 projection;
uniform mat4 viewworld;
uniform samplerBuffer transformBuffer;
uniform samplerBuffer settingsBuffer;
uniform bool is_grid;
uniform bool is_instance;
uniform bool use_vertex_normals;
uniform bool use_arrowheads;
uniform int element_type;

// Outputs
out vec4 vertex_color;
out vec3 ec_pos;
out vec3 ec_vertex_normal;
out float is_selected;
out float show;
out float show_points;
out float show_lines;
out float show_faces;
out vec4 instance_color;
out float object_opacity;
flat out int is_arrowhead;

float getEffectiveShow(float objectIndex) {
    float showValue = texelFetch(settingsBuffer, int(objectIndex * 3)).r;
    float parentIndex = texelFetch(settingsBuffer, int(objectIndex * 3) + 2).r;
    
    while (parentIndex >= 0.0 && showValue > 0.0) {
        showValue *= texelFetch(settingsBuffer, int(parentIndex * 3)).r;
        parentIndex = texelFetch(settingsBuffer, int(parentIndex * 3) + 2).r;
    }
    return showValue;
}

float getEffectiveSelection(float objectIndex) {
    float selectionValue = texelFetch(settingsBuffer, int(objectIndex * 3) + 1).a;
    float parentIndex = texelFetch(settingsBuffer, int(objectIndex * 3) + 2).r;
    
    while (parentIndex >= 0.0 && selectionValue == 0.0) {  // Continue until we find a selected parent
        selectionValue = max(selectionValue, texelFetch(settingsBuffer, int(parentIndex * 3) + 1).a);
        parentIndex = texelFetch(settingsBuffer, int(parentIndex * 3) + 2).r;
    }
    return selectionValue;
}

mat4 getEffectiveTransform(float objectIndex) {
    mat4 transform = transpose(mat4(
        texelFetch(transformBuffer, int(objectIndex * 4) + 0),
        texelFetch(transformBuffer, int(objectIndex * 4) + 1),
        texelFetch(transformBuffer, int(objectIndex * 4) + 2),
        texelFetch(transformBuffer, int(objectIndex * 4) + 3)
    ));
    
    float parentIndex = texelFetch(settingsBuffer, int(objectIndex * 3) + 2).r;
    
    while (parentIndex >= 0.0) {
        mat4 parentTransform = transpose(mat4(
            texelFetch(transformBuffer, int(parentIndex * 4) + 0),
            texelFetch(transformBuffer, int(parentIndex * 4) + 1),
            texelFetch(transformBuffer, int(parentIndex * 4) + 2),
            texelFetch(transformBuffer, int(parentIndex * 4) + 3)
        ));
        transform = parentTransform * transform;
        parentIndex = texelFetch(settingsBuffer, int(parentIndex * 3) + 2).r;
    }
    
    return transform;
}

vec4 cameraFacingCorner(vec4 base, vec3 baseToTip, float widthScale) {
    float headLength = length(baseToTip);
    if (headLength == 0.0) {
        return base;
    }

    vec3 tip = base.xyz + baseToTip;
    vec2 projectedBase = base.xy;
    if (projection[3][3] == 0.0 && base.z < -1e-6 && tip.z < -1e-6) {
        // Keep the base aligned with the shaft endpoint in perspective.
        projectedBase *= tip.z / base.z;
    }
    vec2 projectedShaft = tip.xy - projectedBase;
    float projectedLength = length(projectedShaft);
    vec2 along = projectedLength > 1e-5 * headLength ? projectedShaft / projectedLength : vec2(0.0, 1.0);
    vec2 across = vec2(-along.y, along.x);
    // An end-on view still needs a triangle with nonzero screen area.
    float height = max(projectedLength, 0.25 * headLength);
    vec2 corner = tip.xy - along * height + across * (widthScale * height);
    return vec4(corner, tip.z, base.w);
}

void main() {
    // Initialize transform matrix and handle grid case
    mat4 transform = is_grid ? mat4(1.0) : getEffectiveTransform(object_index);

    float pointSize = 1.0;

    // Set visibility and display settings
    if (is_grid) {
        show = show_points = show_lines = show_faces = 1.0;
        is_selected = 0.0;
        object_opacity = 1.0;
    } else {
        vec4 settings_row1 = texelFetch(settingsBuffer, int(object_index * 3));
        vec4 settings_row2 = texelFetch(settingsBuffer, int(object_index * 3) + 1);
        vec4 settings_row3 = texelFetch(settingsBuffer, int(object_index * 3) + 2);
        show = getEffectiveShow(object_index);
        show_points = settings_row1.g;
        show_lines = settings_row1.b;
        show_faces = settings_row1.a;
        instance_color = vec4(settings_row2.rgb, 1.0);
        is_selected = getEffectiveSelection(object_index);
        object_opacity = settings_row3.g;
        pointSize = settings_row3.b;
    }

    // Calculate final position
    vertex_color = color;
    vec4 worldPos = transform * vec4(position, 1.0);
    is_arrowhead = element_type == 2 && !is_grid && use_arrowheads && arrowhead.w != 0.0 ? 1 : 0;
    ec_vertex_normal = vec3(0.0);
    if (element_type == 2 && use_vertex_normals && !is_grid && !is_instance && dot(vertex_normal, vertex_normal) > 0.0) {
        mat3 linear_transform = mat3(viewworld * transform);
        float orientation = sign(determinant(linear_transform));
        if (orientation != 0.0) {
            // Reflections reverse which winding faces the camera.
            ec_vertex_normal = orientation * transpose(inverse(linear_transform)) * vertex_normal;
        }
    }
    
    // Bypass matrix transformations 2D elements
    if (element_type == 4) {
        gl_Position = vec4(position, 1.0);
        ec_pos = position;
    } else {
        vec4 viewPos = viewworld * worldPos;
        if (is_arrowhead != 0) {
            // The tip has a zero offset. The two base corners share its view depth.
            viewPos = cameraFacingCorner(viewPos, mat3(viewworld * transform) * arrowhead.xyz, arrowhead.w);
        }
        gl_Position = projection * viewPos;
        ec_pos = vec3(viewPos);
    }
    
    // Make small points easier to acquire without changing visible rendering.
    gl_PointSize = is_instance ? max(pointSize, 12.0) : pointSize;
}
