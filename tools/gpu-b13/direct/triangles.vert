#version 450
// No vertex/draw/primitive ID, no descriptors and no side effects.
layout(location = 0) in vec2 pos;
layout(location = 1) in vec4 rgba;
layout(location = 0) out vec4 color;
void main() {
    gl_Position = vec4(pos, 0.0, 1.0);
    color = rgba;
}
