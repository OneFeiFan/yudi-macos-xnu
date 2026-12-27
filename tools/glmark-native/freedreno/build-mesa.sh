#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# lfdevs dev/adreno-main includes PR #139. No Zink, Vulkan or software rasterizer.
set -euo pipefail
# WSL can append Windows Python helpers to PATH. Use the Linux toolchain only.
export PATH="${MESA_BUILD_PATH:-$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin}"
s=$(cd "$(dirname "$0")" && pwd)
out=${1:?usage: build-mesa.sh NEW_OUTPUT [DOWNLOAD_CACHE]}
cache=${2:-"$out/download"}
ref=c49a0725df902d3da44a3e31a6fdc9cfba74a66b
sum=90bbab50d84bfa5e7d01df84eb3a642b34e1bbf4bfc4f13d5c9bc7afbaffc1c4
mkdir -p "$(dirname "$out")"
mkdir "$out"
mkdir -p "$cache"
cache=$(realpath "$cache")
W=$(realpath "$out")
cd "$W"
fetch() {
    local url=$1 file=$2 hash=$3
    if ! test -f "$file"; then
        curl --fail --location --retry 2 --proto '=https' --proto-redir '=https' "$url" -o "$file.part"
        test "$(sha256sum <"$file.part" | cut -d' ' -f1)" = "$hash"
        mv "$file.part" "$file"
    fi
    test "$(sha256sum <"$file" | cut -d' ' -f1)" = "$hash" || {
        echo "Bad input $file" >&2; exit 1;
    }
}
prepare_link() {
    mkdir link link-sys
    while read -r hash url; do
        pkg="$cache/${url##*/}"
        fetch "https://deb.debian.org/debian/$url" "$pkg" "$hash"
        dpkg-deb -x "$pkg" link-sys
    done <"$s/trixie-runtime.sha256"
    while read -r hash lib; do
        cp -L "link-sys/usr/lib/aarch64-linux-gnu/$lib" "link/$lib"
    done <"$s/link.sha256"
    (cd link && sha256sum -c "$s/link.sha256")
}
if [[ ${3:-} != --prepare-only ]]; then prepare_link; fi
fetch "https://codeload.github.com/lfdevs/mesa-for-android-container/tar.gz/$ref" "$cache/source.tgz" "$sum"
mkdir mesa
tar -xzf "$cache/source.tgz" --strip-components=1 -C mesa --no-same-owner
# Meson represents in-tree library RPATHs relative to $ORIGIN. A sibling
# sysroot leaves absolute, path-length-dependent padding and build IDs.
mkdir mesa/.yudi-sysroot
while read -r hash url; do
    pkg="$cache/${url##*/}"
    fetch "https://deb.debian.org/debian/$url" "$pkg" "$hash"
    dpkg-deb -x "$pkg" mesa/.yudi-sysroot
done <"$s/trixie-arm64.sha256"
cat >cross.ini <<EOF
[binaries]
c='aarch64-linux-gnu-gcc'
cpp='aarch64-linux-gnu-g++'
ar='aarch64-linux-gnu-ar'
strip='aarch64-linux-gnu-strip'
pkg-config='pkg-config'
[host_machine]
system='linux'
cpu_family='aarch64'
cpu='aarch64'
endian='little'
[properties]
sys_root='$W/mesa/.yudi-sysroot'
pkg_config_libdir='$W/mesa/.yudi-sysroot/usr/lib/aarch64-linux-gnu/pkgconfig'
needs_exe_wrapper=true
[built-in options]
c_args=['-ffile-prefix-map=$W=.', '-isystem', '$W/mesa/.yudi-sysroot/usr/include']
cpp_args=['-ffile-prefix-map=$W=.', '-isystem', '$W/mesa/.yudi-sysroot/usr/include']
c_link_args=['-Wl,-rpath-link,$W/mesa/.yudi-sysroot/usr/lib/aarch64-linux-gnu']
cpp_link_args=['-Wl,-rpath-link,$W/mesa/.yudi-sysroot/usr/lib/aarch64-linux-gnu']
EOF
# The Turnip experiment needs the same pinned Mesa and cross sysroot only.
if [[ ${3:-} == --prepare-only ]]; then exit 0; fi
export SOURCE_DATE_EPOCH=1797130890
meson setup build mesa --cross-file cross.ini --prefix=/usr --libdir=lib/aarch64-linux-gnu --wrap-mode=nofallback --buildtype=release -Doptimization=2 -Db_ndebug=true -Dplatforms=[] -Dgallium-drivers=freedreno -Dfreedreno-kmds=kgsl -Dvulkan-drivers=[] -Dllvm=disabled -Degl=enabled -Dgbm=enabled -Dgles1=disabled -Dgles2=enabled -Dglx=disabled -Dopengl=true -Dglvnd=enabled -Degl-native-platform=surfaceless -Dgallium-va=disabled -Dvideo-codecs=[] -Dbuild-tests=false -Dvalgrind=disabled -Dlibunwind=disabled -Dlmsensors=disabled -Dxmlconfig=disabled
python3 - "$W" <<'PY_RPATH'
import pathlib, re, sys
for line in pathlib.Path("build/build.ninja").read_text().splitlines():
    if "LINK_ARGS" in line and any(sys.argv[1] in arg for arg in re.findall(r"-Wl,-rpath,([^ ]+)", line)):
        sys.exit("unexpected absolute staging RPATH")
PY_RPATH
ninja -C build -j"${JOBS:-8}"
DESTDIR="$W/stage" meson install --no-rebuild -C build
printf '%s\n' "$ref" >stage/mesa.revision
(cd stage; sha256sum mesa.revision usr/lib/aarch64-linux-gnu/{libEGL_mesa.so.0,libgbm.so.1,libgallium-27.0.0-devel.so} >mesa.sha256)
