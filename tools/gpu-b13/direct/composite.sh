#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Model-only. No Rust, desktop packaging or Mesa build. Use existing Vulkan
# headers, the paired client ABI and the same draw recorder as the device.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${1:?usage: composite.sh NEW_OUT [MESA_SOURCE] [--sample]}")
inc="$here/../../../source/xnulinux/gpu/xnu-cpu-metal/src/xnu-m2v-bridge/include"
headers=${2:-/usr}
test -r "$headers/include/vulkan/vulkan.h"
export VK_DRIVER_FILES="${LVP_ICD:-/usr/share/vulkan/icd.d/lvp_icd.x86_64.json}"
test -r "$VK_DRIVER_FILES"
export VK_ICD_FILENAMES="$VK_DRIVER_FILES" XDG_RUNTIME_DIR="$out" LP_NUM_THREADS=1
mkdir "$out"
python3 -B "$here/check-lvp.py" "$out/check-lvp.cc"
# One known fragment output lets us calculate an independent per-pixel
# premultiplied-alpha oracle. No synthetic AIR library or replacement compiler.
cat > "$out/layer.vert" <<'GLSL'
#version 450
void main() {
    vec2 p[3] = vec2[3](vec2(-1,-1),vec2(3,-1),vec2(-1,3));
    bool valid = gl_VertexIndex >= 3 && gl_VertexIndex < 6 && gl_InstanceIndex == 7;
    gl_Position = vec4(valid ? p[gl_VertexIndex % 3] : vec2(-3),0,1);
}
GLSL
cat > "$out/layer.frag" <<'GLSL'
#version 450
layout(location=0) out vec4 result;
void main() { result = vec4(0.5,0.0,0.0,0.5); }
GLSL
test_source=composite-test.cc
if [[ ${3:-} == --sample ]]; then
    test_source=sample-test.cc
    cat > "$out/layer.frag" <<'GLSL'
#version 450
layout(set=0,binding=0) uniform sampler2D layer;
layout(location=0) out vec4 result;
void main() { result = texture(layer,gl_FragCoord.xy / vec2(8,4)); }
GLSL
elif [[ -n ${3:-} ]]; then
    exit 2
fi
for stage in vert frag; do
    glslangValidator -V "$out/layer.$stage" --vn "$stage" -o "$out/$stage.h"
done
c++ -std=c++17 -I"$here" -I"$out" -I"$headers/include" -I"$inc" -DYUDI_TU_SERVER \
    -DXR_CPU_AIR -Wall -Werror -Wno-unused-function -Wno-missing-field-initializers \
    -O1 -ffunction-sections -fdata-sections -Wl,--gc-sections,-z,defs -pthread \
    -fsanitize=address,undefined -fno-sanitize-recover=all -no-pie \
    "$here/$test_source" -l:libvulkan.so.1 -ldl -o "$out/composite-test"
icd=$(python3 -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["ICD"]["library_path"])' "$VK_DRIVER_FILES")
ASAN_OPTIONS=detect_leaks=1:halt_on_error=1 "$out/composite-test" "$icd"
