#!/usr/bin/env bash
# Package the self-contained yudi host runtime bundle for arm64 Android.
#
# Usage: package-runtime-bundle.sh HOST_COMPONENTS_DIR OUTPUT_DIR [SOURCE_REVISION]
#
# HOST_COMPONENTS_DIR is the output of tools/build-host-display.sh. The bundle
# carries everything the host display chain needs without a chroot: the
# programs, the glibc loader and every shared library resolved on this build
# machine, and the pinned Android-compatible Mesa Turnip driver below.
set -euo pipefail

if [[ $# -lt 2 || $# -gt 4 ]]; then
    echo "Usage: $0 HOST_COMPONENTS_DIR OUTPUT_DIR [SOURCE_REVISION] [LAUNCH_SCRIPTS_DIR]" >&2
    exit 2
fi

host=$(cd "$1" && pwd)
mkdir -p "$2"
out=$(cd "$2" && pwd)
revision=${3:-}
launch_dir=${4:-}

case "${YUDI_GRAPHICS:-legacy}" in
    legacy) endpoint=vgpu-daemon-m2v-fence; backend=libvirglrenderer.so.1;;
    b13) endpoint=xm2v-hostcall; backend=libxnu_m2v.so;;
    *) echo 'Unknown graphics profile' >&2; exit 2;;
esac
for file in "$endpoint" display-bridge "$backend" libdisplay_producer.so; do
    [[ -f $host/$file ]] || { echo "Missing host component: $file" >&2; exit 1; }
done

runtime=$out/runtime
work=$(mktemp -d "$out/package.XXXXXXXX")
trap 'rm -rf "$work"' EXIT

rm -rf "$runtime"
mkdir -p "$runtime/bin" "$runtime/lib" "$runtime/share"
install -m755 "$host/$endpoint" "$host/display-bridge" "$runtime/bin/"
install -m644 "$host/$backend" "$host/libdisplay_producer.so" "$runtime/lib/"

# The glibc loader the programs ask for, under the name the launch scripts use.
loader=$(readelf -l "$runtime/bin/$endpoint" |
         awk '/Requesting program interpreter/ { print $NF }' | tr -d ']')
[[ -n $loader && -f $loader ]] || { echo "Cannot resolve the program interpreter" >&2; exit 1; }
cp -L "$loader" "$runtime/lib/ld-linux-aarch64.so.1"

# Every shared library the programs and the renderer need, resolved here, ships
# at the soname the binaries reference.
queue=("$runtime/bin/$endpoint" "$runtime/bin/display-bridge"
       "$runtime/lib/$backend" "$runtime/lib/libdisplay_producer.so")
# Both files were already installed and queued above. The loader reports
# these same paths via LD_LIBRARY_PATH, so copying them again would fail.
declare -A carried=(["$backend"]=1 [libdisplay_producer.so]=1)
while ((${#queue[@]})); do
    file=${queue[0]}
    queue=("${queue[@]:1}")
    while IFS= read -r dependency; do
        name=$(basename "$dependency")
        [[ -n ${carried[$name]:-} ]] && continue
        carried[$name]=1
        cp -L "$dependency" "$runtime/lib/$name"
        queue+=("$runtime/lib/$name")
    done < <(LD_LIBRARY_PATH="$runtime/lib" ldd "$file" 2>/dev/null |
             awk '$2 == "=>" && $3 ~ /^\// { print $3 }')
done

# lfdevs' mesa-for-android-container build, the Turnip the device was
# validated with (Mesa 27.0.0-devel, KGSL-capable; Debian's stock freedreno
# does not initialize on this device).
lfdevs_release=mesa-27.0.0-devel-20261025-r2
lfdevs_asset=mesa-for-android-container_27.0.0-devel-20261025-r2_debian_trixie_arm64.tar.gz
lfdevs_sha=79e1aaf5a49e204fae68a5c87c76248701ba723f4349bda87d310f456c5705cf
lfdevs_url="https://github.com/lfdevs/mesa-for-android-container/releases/download/${lfdevs_release}/${lfdevs_asset}"
curl -fsSL -o "$work/mesa.tar.gz" "$lfdevs_url"
printf '%s  %s\n' "$lfdevs_sha" "$work/mesa.tar.gz" | sha256sum -c -
mkdir "$work/mesa"
tar -xzf "$work/mesa.tar.gz" -C "$work/mesa"
turnip=$work/mesa/usr/lib/aarch64-linux-gnu/libvulkan_freedreno.so
[[ -f $turnip ]] || { echo "Turnip is missing from the lfdevs package" >&2; exit 1; }
install -m644 "$turnip" "$runtime/lib/libvulkan_freedreno.so"

# Turnip's own dependencies, resolved with the package's library directory.
while IFS= read -r dependency; do
    name=$(basename "$dependency")
    [[ -n ${carried[$name]:-} ]] && continue
    carried[$name]=1
    cp -L "$dependency" "$runtime/lib/$name"
done < <(LD_LIBRARY_PATH="$work/mesa/usr/lib/aarch64-linux-gnu" ldd "$turnip" 2>/dev/null |
         awk '$2 == "=>" && $3 ~ /^\// { print $3 }')

# The ICD manifest sits beside the launch configuration and names the library
# beside it in the bundle.
if [[ "$endpoint" = xm2v-hostcall ]]; then
    # The Ubuntu 24.04 SONAMEs match but four Turnip WSI imports are missing.
    # Drivers without the corresponding WSI imports do not need the overlay.
    readelf -W --dyn-syms "$turnip" > "$work/turnip-symbols"
    if grep -Eq ' UND (wl_display_create_queue_with_name|xcb_dri3_(free_syncobj|import_syncobj_checked)|xcb_present_pixmap_synced)(@|$)' "$work/turnip-symbols"; then
        python3 -B "$(dirname "$0")/prepare-turnip-libs.py" "$runtime" "$work/debs" --fetch
    fi
    LD_LIBRARY_PATH="$runtime/lib" ldd -r "$runtime/lib/libvulkan_freedreno.so" > "$work/relocations" 2>&1
    if grep -E 'undefined symbol:|not found' "$work/relocations"; then exit 1; fi
fi
cat > "$runtime/share/freedreno_icd.json" <<'JSON'
{
    "ICD": {
        "api_version": "1.4.363",
        "library_arch": "64",
        "library_path": "../lib/libvulkan_freedreno.so"
    },
    "file_format_version": "1.0.1"
}
JSON

# No entry may leave a dependency unresolved inside the bundle.
for file in "$runtime"/bin/* "$runtime"/lib/$backend "$runtime"/lib/libvulkan_freedreno.so; do
    deps=$(LD_LIBRARY_PATH="$runtime/lib" ldd "$file")
    if grep -q 'not found' <<<"$deps"; then
        echo "Unresolved dependency: $file" >&2
        grep 'not found' <<<"$deps" >&2
        exit 1
    fi
done

# The launch scripts travel with the bundle they start, so the two cannot
# pair with the wrong release.
if [[ -n $launch_dir ]]; then
    for script in start.sh host-runtime.sh bridge-runtime.sh run-startup-worker.sh \
                  capture-startup-kernel.sh watch-iosurface-import.sh boot-probe.sh \
                  pool-watch.sh; do
        [[ -f $launch_dir/$script ]] || { echo "Missing launch script: $script" >&2; exit 1; }
        install -m755 "$launch_dir/$script" "$runtime/$script"
    done
fi

if [[ $endpoint = xm2v-hostcall ]]; then
    test -s "$runtime/lib/libvulkan.so.1"
    printf 'b13\n' >"$runtime/GRAPHICS"
    if readelf -d "$runtime/bin/$endpoint" "$runtime/lib/$backend" | grep -Ei 'NEEDED.*(virgl|virtgpu)'; then exit 1; fi
fi
[[ -n $revision ]] && printf '%s\n' "$revision" > "$runtime/SOURCE-REVISION"

tar -czf "$out/yudi-host-runtime-linux-arm64.tar.gz" -C "$runtime" .
(cd "$out" && sha256sum yudi-host-runtime-linux-arm64.tar.gz > SHA256SUMS)
echo "Runtime bundle: $out/yudi-host-runtime-linux-arm64.tar.gz"
