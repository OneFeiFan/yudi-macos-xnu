#!/system/bin/sh
# SPDX-License-Identifier: GPL-2.0-or-later
# Run in a private copy of model/ on the Android test host, never in a desktop kit.
set -eu
lib=${1:?absolute path to Debian trixie arm64 lib directory}
case "$lib" in /*) ;; *) exit 1;; esac
b13=${2:?absolute path to matching B13 host lib directory}
case "$b13" in /*) ;; *) exit 1;; esac
test -s "$b13/libxnu_m2v.so"
cd "$(dirname "$0")"
sha256sum -c sha256 >/dev/null
export YUDI_M2V_LD="$lib/ld-linux-aarch64.so.1" YUDI_M2V_LIB="$PWD/lib:$lib:$b13"
export __EGL_VENDOR_LIBRARY_FILENAMES="$PWD/vendor.json"
unset MESA_LOADER_DRIVER_OVERRIDE LIBGL_DRIVERS_PATH
export MESA_SHADER_CACHE_DISABLE=true
export XDG_RUNTIME_DIR="$PWD" HOME="$PWD"
unset YUDI_M2V_MULTI XR_MODEL_FD LIBGL_ALWAYS_SOFTWARE GALLIUM_DRIVER
exec timeout 15 "$YUDI_M2V_LD" --library-path "$YUDI_M2V_LIB" \
    "$PWD/fd-client-model" "$PWD/fd-worker-model"
