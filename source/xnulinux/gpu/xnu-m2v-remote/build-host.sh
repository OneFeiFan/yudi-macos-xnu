#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Linux M2V for the device and offline comparisons. The optional Git path can be bare.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: build-host.sh OUTPUT [STEELBRAIN_METAL2VULKAN_GIT]}
mkdir -p "$out"
out=$(cd "$out" && pwd)
src="$here/../xnu-cpu-metal/src"
rev=d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5
job=$(mktemp -d "$out/src.XXXXXXXX")
mkdir "$job/m2v-vendor-local"
if [[ $# == 2 ]]; then
    git -C "$2" archive "$rev" | tar -x -C "$job/m2v-vendor-local"
else
    curl -fsSL --retry 3 "https://codeload.github.com/steelbrain/metal2vulkan/tar.gz/$rev" |
        tar -xz --strip-components=1 -C "$job/m2v-vendor-local"
fi
cp -R "$src/m2v-vendor-local/." "$job/m2v-vendor-local/"
(
    cd "$job/m2v-vendor-local"
    export GIT_CEILING_DIRECTORIES="$job"
    for patch in "$src/../patches/metal2vulkan"/000[678]-*.patch; do
        git apply --whitespace=error "$patch"
    done
    git apply --whitespace=error "$here/turnip-fragment-loops.patch"
)
cp -R "$src/xnu-m2v-bridge" "$job/"
bridge="$job/xnu-m2v-bridge"
mkdir "$job/wire"
python3 "$here/gen.py" "$bridge/include/xnu_m2v.h" "$job/wire"
cp "$here/host_probe.rs" "$here/host_dma.rs" "$here/host_render.rs" "$job/wire/gen_render.rs" "$bridge/src/"
printf '\ninclude!("host_probe.rs");\ninclude!("host_dma.rs");\nmod host_render;\n' >> "$bridge/src/lib.rs"
export CARGO_TARGET_DIR="$out/target" CARGO_PROFILE_DEV_DEBUG=0 CARGO_INCREMENTAL=0
flags=()
target_dir=$CARGO_TARGET_DIR
# Normalize path-dependency identities in Cargo, before rustc and ThinLTO.
# Keep independent staging directories and line tables for profiling.
export CARGO_PROFILE_DEV_TRIM_PATHS=all CARGO_PROFILE_RELEASE_TRIM_PATHS=all
case "${YUDI_HOST_TARGET:-native}" in
    native) profile=${YUDI_HOST_PROFILE:-dev} ;;
    aarch64-unknown-linux-gnu)
        profile=release
        export CARGO_TARGET_AARCH64_UNKNOWN_LINUX_GNU_LINKER=aarch64-linux-gnu-gcc
        flags=(-Z build-std=std,panic_abort --target "$YUDI_HOST_TARGET")
        target_dir="$CARGO_TARGET_DIR/$YUDI_HOST_TARGET"
        ;;
    *) echo "Unsupported target: $YUDI_HOST_TARGET" >&2; exit 2 ;;
esac
case "$profile" in
    dev) libdir="$target_dir/debug" ;;
    release)
        # Keep symbols for sampling in both native CI and cross-built device libraries.
        export CARGO_PROFILE_RELEASE_DEBUG=1 CARGO_PROFILE_RELEASE_STRIP=none
        flags+=(--release)
        libdir="$target_dir/release"
        ;;
    *) echo "Unsupported host profile: $profile" >&2; exit 2 ;;
esac
cargo +nightly-2026-11-24 rustc --manifest-path "$job/xnu-m2v-bridge/Cargo.toml" \
    --locked -j "${CARGO_BUILD_JOBS:-3}" --crate-type cdylib "${flags[@]}"
test -f "$libdir/libxnu_m2v.so"
printf 'Host library: %s\n' "$libdir/libxnu_m2v.so"
