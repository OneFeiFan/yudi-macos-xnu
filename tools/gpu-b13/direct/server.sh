#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build the opt-in B13 server against the exact paired host, ring, and ABI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=$(realpath -m "${1:?usage: server.sh NEW_OUT --arm64 | --model SERVER_AIR MESA | --sample-pair SERVER_AIR MESA}")
case ${2:-} in
    --arm64) cc=aarch64-linux-gnu-gcc ;;
    --model|--sample-pair) cc=cc
        air=$(realpath "${3:?native AIR output with server feature}")
        mesa=$(realpath "${4:?path to ARM build mesa directory}")
        test -f "$air/libyudi_tu_air.a" && test -f "$air/red.air"
        if [[ $2 == --sample-pair ]]; then test -f "$air/alv.air"; fi
        test -f "${LVP_ICD:-/usr/share/vulkan/icd.d/lvp_icd.x86_64.json}"
        ;;
    *) exit 2 ;;
esac
mkdir "$out"
python3 -B "$here/../prepare.py" --fki-loans "$out/paired"
b="$out/paired/source/xnulinux/gpu/xnu-m2v-remote"
inc="$b/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
cp "$inc/xnu_m2v.h" "$out/"
python3 -B "$b/gen.py" "$out/xnu_m2v.h" "$out" > "$out/gen.log"
flags=(-I"$out" -I"$b" -DXR_XNU_MAP -DXR_RING -O2 -ffunction-sections -Wall -Werror -Wno-unused-function -pthread)
# Compile the selector with exactly the normal B13 version first. It
# must not consume OPEN or attach the normal decoder to a direct client.
if [[ $2 == --sample-pair ]]; then
    mkdir "$out/session"
    python3 -B "$here/server-profile.py" "$b" "$out/session" --paired-worker
    cc -std=gnu11 "${flags[@]}" -I"$here" -DXR_MAP_TEST -DXR_TEST_HOST -no-pie \
       -fsanitize=address,undefined -fno-sanitize-recover=all -Wl,--gc-sections \
       "$out/session/hostcall.c" "$here/check-session.c" "$b/test-xnu.c" "$b/xnu-map.c" \
       -o "$out/paired-model"
    cc -std=gnu11 "${flags[@]}" -I"$here" -DTEST_SELECTION "$here/check-session.c" -o "$out/check-session"
    "$out/check-session"
fi
bash "$here/mark-session.sh" "$b"
python3 -B "$here/server-profile.py" "$b" "$out"
host=("$out/hostcall.c" "$out/server.c" "$out/xnu-map.c")
cd "$out"
if [[ $2 == --arm64 ]]; then
    "$cc" -std=gnu11 "${flags[@]}" -c "${host[@]}"
    aarch64-linux-gnu-ar rcs libfixture.a hostcall.o server.o xnu-map.o
    exit
fi

# No KGSL emulation on device. Only the native test build uses memfd + LVP.
if [[ $2 == --sample-pair ]]; then flags+=(-O0); fi
flags+=(-DXR_MAP_TEST -fsanitize=address,undefined -fno-sanitize-recover=all)
cc -std=gnu11 "${flags[@]}" -DXR_TEST_HOST -c "${host[@]}" "$b/test-xnu.c"
# The shared recorder also defines the standalone triangle reference. Generate
# its headers locally so this model needs only Mesa source headers, not an
# earlier device build. B13 pipelines still require their own AIR modules.
for stage in vert frag; do
    glslangValidator -V "$here/triangles.$stage" --vn "$stage" -o "$stage.h"
done
python3 -B "$here/check-lvp.py" check-lvp.cc
c++ -std=c++17 "${flags[@]}" -DYUDI_TU_SERVER -DXR_CPU_AIR -I"$here" \
    -I"$mesa/include" -I"$mesa/src/freedreno/vulkan" -Wno-missing-field-initializers \
    -no-pie -Wl,--gc-sections,-z,defs -o xm2v-model check-lvp.cc \
    hostcall.o server.o xnu-map.o test-xnu.o "$air/libyudi_tu_air.a" -ldl -lm -l:libvulkan.so.1
cc -std=gnu11 "${flags[@]}" -fPIC -shared "$b/client.c" "$b/xnu-view.c" "$b/test-xnu.c" \
    -Wl,-z,defs -o libxnu_m2v_remote.so
fixtures=("$air/red.air")
if [[ $2 == --sample-pair ]]; then
    fixtures+=("$air/alv.air")
else
cc -std=gnu11 "${flags[@]}" -no-pie "$here/server-test.c" -L. -lxnu_m2v_remote \
    -Wl,-rpath,'$ORIGIN' -o driver
python3 -B - "$out" "$air/red.air" <<'PY'
import os, socket, sys, subprocess
from pathlib import Path
out, air = map(Path, sys.argv[1:])
icd = os.environ.get("LVP_ICD", "/usr/share/vulkan/icd.d/lvp_icd.x86_64.json")
env = dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1", YUDI_M2V_TRACE="1", XR_TEST_SCATTER="1", VK_DRIVER_FILES=icd,
           VK_ICD_FILENAMES=icd, XDG_RUNTIME_DIR=str(out.resolve()))
for key in ("YUDI_M2V_LD", "YUDI_M2V_LIB", "XM2V_LOCAL_FD", "YUDI_M2V_MULTI"):
    env.pop(key, None)
a,b = socket.socketpair(type=socket.SOCK_SEQPACKET)
with a, b, (out/"test.log").open("w+") as log:
    def start(sock, argv):
        fd=sock.fileno()
        p=subprocess.Popen(argv, pass_fds=[fd], stdout=log, stderr=log, env=dict(env, XR_MODEL_FD=str(fd)))
        sock.close()
        return p
    host=start(a, [out/"xm2v-model", "-", "-", "-"])
    client=start(b, [out/"driver",air])
    try:
        rc = client.wait(timeout=30)
        rh = host.wait(timeout=15)
    finally:
        for p in (host,client):
            if p.poll() is None:
                p.kill()
                p.wait()
    log.seek(0)
    text=log.read()
    if rc or rh:
        sys.exit(f"client={rc}, host={rh}\n{text[-1900:]}")
    need=("cancelled=1 unchanged=1", "pixels=2747 pitch=320 padding=ok status=4",
          "pixels=3431 pitch=384 padding=ok status=4", "direct B13 retained=0",
          "pending=0 dead=0 deferred=0", "ring session bindings=3 renderer_error=0",
          "failures=0")
    if any(item not in text for item in need) or text.count("shared map token=") != 3 or text.count("shared unmap token=") != 3:
        sys.exit(f"missing pass or drain evidence, inspect {out / 'test.log'}")
    for line in text.replace("\\n", "\n").splitlines():
        if any(key in line for key in ("B13 software", "direct B13 retained=0", "ring drain ", "wire grants=", "ring session ")):
            print(line)
PY
fi
c++ -std=c++17 "${flags[@]}" -no-pie -I"$b/../xnu-cpu-metal/src/xnu-cpu-metal-bundle" \
    "$here/surface-test.cc" -L. -lxnu_m2v_remote -Wl,-rpath,'$ORIGIN' -o surface-test
python3 -B "$here/surface-pair.py" "$out" "$b" "${fixtures[@]}"
