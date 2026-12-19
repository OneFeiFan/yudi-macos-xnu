#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Offline only. Run on the Linux build machine with the native host library.
# Usage: bash check-render8.sh OUTPUT NATIVE_LIB_DIRECTORY [LAVAPIPE_JSON]
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$1
lib=$2
icd=${3:-/usr/share/vulkan/icd.d/lvp_icd.x86_64.json}
test -r "$icd"
export VK_DRIVER_FILES="$icd" VK_ICD_FILENAMES="$icd"
bash "$here/build-ring-host.sh" "$out" "$lib" --model
out=$(cd "$out" && pwd)
inc="$here/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
cc=${CC:-cc}
cd "$here"
"$cc" -std=gnu11 -O2 -Wall -Werror -Wno-unused-function -DXR_RING -DXR_XNU_MAP \
    -DXR_MAP_TEST -I"$out" -I"$inc" -pthread check-render-encode.c xnu-view.c test-xnu.c \
    -o "$out/check-render-encode"
"$out/check-render-encode"
mkdir -p "$out/cache"
"$out/check-ring-render" libvulkan.so.1 "$icd" "$out/cache"
# Reuse the real shared-buffer two-frame test. Each pass now contains a
# viewport, scissor, unbind and state commands as well as the final end.
"$cc" -std=gnu11 -O2 -Wall -Werror -I"$inc" -x c - -L"$out" -Wl,-rpath,'$ORIGIN' \
    -lxnu_m2v_remote -o "$out/two-passes" <<'C'
#include "xnu_m2v.h"
static bool finish_pass(Xm2vRenderEncoder *e) {
    return xm2v_render_encoder_set_viewport(e, 0, 0, 67, 41, 0, 1) &&
           xm2v_render_encoder_set_scissor(e, 0, 0, 67, 41) &&
           xm2v_render_encoder_set_cull_mode(e, 0) &&
           xm2v_render_encoder_set_vertex_buffer(e, NULL, 0, 0) &&
           xm2v_render_encoder_set_blend_color(e, .5, .25, 0, 1) &&
           xm2v_render_encoder_end(e);
}
#define xm2v_render_encoder_end finish_pass
#include "surface.c"
C
python3 -B - "$out" "$icd" <<'PY'
from pathlib import Path
import os, re, socket, subprocess, sys
out, icd = map(Path, sys.argv[1:])
args = ['libvulkan.so.1', icd, out/'cache']
log = out/'render8.log'
a, b = socket.socketpair(type=socket.SOCK_SEQPACKET)
with a, b, log.open('w') as stream:
    def start(name, sock):
        fd = sock.fileno()
        env = dict(os.environ, XR_MODEL_FD=str(fd), YUDI_M2V_TRACE='1')
        child = subprocess.Popen([out/name, *args], pass_fds=(fd,), env=env,
                                 stderr=stream, stdout=subprocess.PIPE)
        sock.close()
        return child
    host = start('xm2v-model', a)
    processes = [host]
    try:
        guest = start('two-passes', b)
        processes.append(guest)
        pixels = guest.communicate(timeout=45)[0].decode()
        print(pixels, end='')
        assert guest.returncode == 0 and host.wait(timeout=10) == 0, log
    finally:
        for proc in processes:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)
text = log.read_text()
assert pixels.count('padding=ok tail=ok') == 2 and 'bgra=ff0000ff' in pixels and 'bgra=0000ffff' in pixels
assert re.search(r'ring drain token=\d+ ops=\d+ bytes=\d+ answers=\d+ failures=0', text), log
assert re.search(r'm2v_render pid=\d+ mono_us=\d+ runs=\d+ calls=12\b', text), log
assert re.search(r'm2v_render8 pid=\d+ mono_us=\d+ compact=12 saved=288\b', text), log
assert 'hashed=0 uploaded=0 returned=0 pending=0 dead=0' in text and 'renderer_error=0' in text, log
print('PASS two render passes, compact=12 saved=288, shared mapping retired')
PY
