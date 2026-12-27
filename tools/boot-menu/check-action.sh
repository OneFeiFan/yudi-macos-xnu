#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Optional, single translation unit against Android 16 sources. No lunch, Soong or Ninja.
set -euo pipefail
if [[ $# != 2 ]]; then echo "Usage: bash check-action.sh ORANGEFOX_16 NEW_OBJECT" >&2; exit 2; fi
d=$(realpath "$1")
fox=$d/bootable/recovery
here=$(cd "$(dirname "$0")" && pwd)
out=$2
[[ ! -e "$out" && ! -L "$out" ]] || exit 1
for spec in bionic:33fcbd9974be3b3b2899a484f8c0cb8dfa2d5e82 \
    prebuilts/clang/host/linux-x86:2d4dcbff7cb42f360f368bacf51cfe711fd1cb0f; do
    [[ $(git -C "$d/${spec%:*}" rev-parse HEAD) == "${spec#*:}" ]] || { echo "Expected $spec" >&2; exit 1; }
done
b=$d/bionic/libc
c=$d/prebuilts/clang/host/linux-x86/clang-r547379
cc=("$c/bin/clang++" --target=aarch64-linux-android36 -std=c++17 -fno-exceptions -frtti
    -nostdlibinc -nostdinc++ -isystem "$c/include/c++/v1" -isystem "$b/include"
    -isystem "$b/kernel/uapi/asm-arm64" -isystem "$b/kernel/uapi" -isystem "$b/kernel/android/uapi"
    -Wall -Werror -Wextra -I"$here")
readarray -t inc < <(sed -n '/^    include_dirs: /,/^    \],/s|^[[:space:]]*"\([^"]*\)".*$|\1|p' "$fox/gui/Android.bp" "$fox/Android.bp")
for i in "${inc[@]}" bootable/recovery/gui bootable/recovery system/core/libutils/include \
    system/logging/liblog/include system/core/libsystem/include external/boringssl/src/include \
    external/zlib system/core/libutils/binder/include system/core/libcutils/include_outside_system \
    external/selinux/libselinux/include; do
    cc+=(-I"$d/$i")
done
# Unused vendor feature in upstream action.cpp. Never link this probe into a recovery image.
cc+=('-DTW_OZIP_DECRYPT_KEY=""' -fno-strict-aliasing -Wno-error=non-c-typedef-for-linkage
     -Wno-error=vla-cxx-extension -Wno-unused-parameter -Wno-unused-function -Wno-unused-variable
     -D_USE_SYSTEM_ZIPARCHIVE '-DTWRES="/twres/"' -Wno-error=deprecated-declarations -Wno-error=unused-private-field)
python3 -B - "$here" "$fox" "$out" "${cc[@]}" <<'PY'
from pathlib import Path
import runpy, subprocess, sys, tempfile
here, fox, out = map(Path, sys.argv[1:4])
recipe = runpy.run_path(str(here / "prepare.py"))
with tempfile.TemporaryDirectory(dir=out.parent) as d:
    tmp = Path(d)
    recipe["replay"](fox, tmp, recipe["source_patch"]())
    subprocess.run(["nice", "-n", "15", *sys.argv[4:], "-c", tmp / "gui/action.cpp", "-o",
                    tmp / "action.o"], check=True)
    (tmp / "action.o").rename(out)
PY
