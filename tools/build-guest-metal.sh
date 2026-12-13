#!/usr/bin/env bash
# Build the yudi hardware bundle for an arm64e macOS process on an Apple Silicon Mac.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
mode=${1:?usage: build-guest-metal.sh components|bundle OUTPUT_DIRECTORY}
output=${2:?missing output directory}
case "$mode" in
    components) mkdir "$output" ;;
    bundle) test -f "$output/guest-metal-components.tar.gz" ;;
    *) echo "Expected components or bundle" >&2; exit 2 ;;
esac
output=$(cd "$output" && pwd)
driver="$root/source/graphics/turnip"
# Use a stable dependency path in dedicated CI jobs. Rust embeds these paths.
if [[ ${GITHUB_ACTIONS:-} == true ]]; then
    work="${RUNNER_TEMP:?}/yudi-arm64e-build"
    mkdir -m 700 "$work"
else
    work=$(mktemp -d)
fi
trap 'rm -rf "$work"' EXIT
export PYTHONHASHSEED=0 ZERO_AR_DATE=1
export GIT_CEILING_DIRECTORIES="$work"
cd "$work"

# Fetch immutable source trees into a disposable directory. The build never edits the checkout.
fetch_source() {
    local repo=$1 revision=$2 dest=$3
    mkdir "$dest"
    curl --fail --silent --show-error --location --retry 3 \
        "https://codeload.github.com/$repo/tar.gz/$revision" |
        tar -xz -C "$dest" --strip-components=1
}

SDKROOT=$(xcrun --sdk macosx --show-sdk-path)
export SDKROOT
export MACOSX_DEPLOYMENT_TARGET=14.0
src="$root/source/xnulinux/gpu/xnu-cpu-metal/src"
plugin="$src/xnu-cpu-metal-bundle"
bundle="$work/XnuCpuMetal.bundle"
contents="$bundle/Contents"
libs="$contents/Frameworks"
if [[ $mode == components ]]; then
    mkdir -p "$contents/MacOS" "$contents/Resources/vulkan/icd.d" "$libs"
    cp "$src/xnu-cpu-metal-bundle/Info.plist" "$contents/"

    fetch_source steelbrain/metal2vulkan d9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5 m2v-vendor-local
    cp -R "$src/m2v-vendor-local/." m2v-vendor-local/
    # 0001-0004 and the arm64e loader are already in the yudi overlay.
    # Apply only the extra compiler and cache changes for this revision.
    (
        cd m2v-vendor-local
        export GIT_CEILING_DIRECTORIES="$(dirname "$PWD")"
        for patch in "$src/../patches/metal2vulkan"/000[678]-*.patch; do
            git apply --whitespace=error "$patch"
        done
    )
    cp -R "$src/xnu-m2v-bridge" .
    fetch_source ash-rs/ash 0.38.0 ash-source
    # Do not patch ash with ash-arm64e-pointer-auth.patch here: that patch strips
    # the signature from dlsym/vkGetInstanceProcAddr results, which was needed
    # while the Rust side was compiled without pointer authentication. With the
    # pauthtest ABI the compiler authenticates those discriminator-0 pointers
    # itself; stripping them first would make every call fail authentication.
    # DVM's build-metal-bridge-macos.py uses unpatched ash for the same reason.
    cat >> xnu-m2v-bridge/Cargo.toml <<EOF

[patch.crates-io]
ash = { path = "$work/ash-source/ash" }
EOF
    cargo +nightly-2026-11-24 update -p ash --precise 0.38.0 \
        --manifest-path xnu-m2v-bridge/Cargo.toml
    # The pinned nightly enables -Zpointer-authentication only when the target's
    # cfg(target_abi) is `pauthtest` (compiler/rustc_session/src/session.rs checks
    # CfgAbi::Pauthtest). Derive that target spec from arm64e-apple-darwin without
    # changing its LLVM triple, so the Rust runtime gets the same arm64e return
    # address signing that clang applies to the plugin and the Vulkan loader.
    # Without it the system dyld TLV machinery faults with PAC_EXCEPTION.
    target_json="$work/arm64e-pauthtest.json"
    rustc +nightly-2026-11-24 -Z unstable-options --print target-spec-json \
        --target arm64e-apple-darwin > "$target_json"
    python3 - "$target_json" <<'PY'
import json, sys
path = sys.argv[1]
spec = json.load(open(path))
spec['abi'] = 'pauthtest'
spec['llvm-abiname'] = 'pauthtest'
json.dump(spec, open(path, 'w'), indent=1)
PY
    # pauthtest defaults every pointer-authentication option to on; init-fini is
    # turned off because dyld signs Mach-O initializer pointers itself. This is
    # DVM's proven configuration (build-metal-bridge-macos.py) and reproduces
    # clang's arm64e ABI: pacibsp/retab returns, blraaz calls, paciza pointers.
    RUSTFLAGS="-Zpointer-authentication=-init-fini" \
        cargo +nightly-2026-11-24 rustc -Zjson-target-spec --crate-type staticlib --locked --release \
        -Zbuild-std=std,panic_unwind --manifest-path xnu-m2v-bridge/Cargo.toml --target "$target_json"
    archive="$work/xnu-m2v-bridge/target/arm64e-pauthtest/release/libxnu_m2v.a"
    # The pauthtest target requires dynamic linking and rustc refuses to bundle
    # native static libraries, so the C diagnostics helper stays separate. Add
    # its object to the archive that we link into the dylib ourselves.
    helper_object=$(find "$work/xnu-m2v-bridge/target/arm64e-pauthtest/release/build" \
        -name yudi_m2v_os_log.o -print | head -n 1)
    test -n "$helper_object"
    ar rcs "$archive" "$helper_object"
    xcrun clang -arch arm64e -dynamiclib -Wl,-force_load,"$archive" -liconv -lSystem \
        -install_name @rpath/libxnu_m2v.dylib -o "$libs/libxnu_m2v.dylib"
    lipo "$libs/libxnu_m2v.dylib" -verify_arch arm64e

    xcrun clang++ -arch arm64e -bundle -O2 -std=c++20 -fobjc-arc -isysroot "$SDKROOT" \
        -F"$SDKROOT/System/Library/PrivateFrameworks" \
        -I"$plugin" -I"$src/xnu-m2v-bridge/include" "$plugin/XnuCpuMetalPlugin.mm" \
        -L"$libs" -lxnu_m2v -Wl,-rpath,@loader_path/../Frameworks \
        -framework Foundation -framework Metal -framework IOKit -framework IOSurface -framework IOGPU \
        -o "$contents/MacOS/XnuCpuMetal"

    fetch_source KhronosGroup/Vulkan-Headers 6802bb4733b63ed5efd3adb308a6c885ef180ea1 headers
    fetch_source KhronosGroup/Vulkan-Loader fa218055ff4948b159f31d43f800c808a13d51df loader
    cmake -S headers -B headers-build -G Ninja -DCMAKE_INSTALL_PREFIX="$work/vulkan-prefix"
    cmake --install headers-build
    cmake -S loader -B loader-build -G Ninja -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_OSX_ARCHITECTURES=arm64e -DCMAKE_PREFIX_PATH="$work/vulkan-prefix" \
        -DVULKAN_HEADERS_INSTALL_DIR="$work/vulkan-prefix" -DBUILD_TESTS=OFF \
        -DSYSCONFDIR=/Library/GPUBundles/XnuCpuMetal.bundle/Contents/Resources \
        -DCMAKE_INSTALL_PREFIX="$work/vulkan-prefix"
    cmake --build loader-build
    cmake --install loader-build
    cp -L vulkan-prefix/lib/libvulkan.1.dylib "$libs/"
    install_name_tool -id @rpath/libvulkan.1.dylib "$libs/libvulkan.1.dylib"

    for binary in "$contents/MacOS/XnuCpuMetal" "$libs"/*.dylib; do
        [[ $(lipo -archs "$binary") == arm64e ]] || { echo "Unexpected architecture in $binary" >&2; exit 1; }
    done
    tar -czf "$output/guest-metal-components.tar.gz" XnuCpuMetal.bundle
    exit 0
fi

tar -xzf "$output/guest-metal-components.tar.gz" -C "$work"
fetch_source Droid-VM/UniXNU 527b8b7a31192df14b96d10a70c339845ed2cd12 droid-refs
inputs=droid-refs/scripts/data/adreno-compiler-inputs.json
mesa_rev=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["mesa"]["commit"])' "$inputs")
fetch_source Droid-VM/mesa "$mesa_rev" mesa
python3 -c 'import json,sys; print(*json.load(open(sys.argv[1]))["patches"], sep="\n")' "$inputs" > patch-list
while IFS= read -r patch; do
    git -C mesa apply "$work/droid-refs/$patch"
done < patch-list
git -C mesa apply "$driver/meson-xnudrm.patch"
# The upstream transport uses a different ABI; both yudi translation units are required.
test -s "$driver/tu_knl_darwin_virtgpu.cc"
cp "$driver/yudi_xnudrm.c" "$driver"/tu_*.{cc,h} "$driver"/tu_*.inc mesa/src/freedreno/vulkan/
cat > darwin.ini <<'CROSS'
[binaries]
c = ['xcrun', 'clang', '-arch', 'arm64e']
cpp = ['xcrun', 'clang++', '-arch', 'arm64e']
objc = ['xcrun', 'clang', '-arch', 'arm64e']
objcpp = ['xcrun', 'clang++', '-arch', 'arm64e']
ar = 'ar'
strip = 'strip'
[host_machine]
system = 'darwin'
cpu_family = 'aarch64'
cpu = 'arm64e'
endian = 'little'
CROSS
meson setup mesa-build mesa --cross-file darwin.ini --buildtype=release \
    -Dvulkan-drivers=freedreno -Dfreedreno-kmds=darwin -Dtu-darwin-abi-dir="$driver" \
    -Dgallium-drivers= -Dplatforms=macos -Dglx=disabled -Degl=disabled -Dgbm=disabled \
    -Dopengl=false -Dgles1=disabled -Dgles2=disabled -Dllvm=disabled -Dxmlconfig=disabled \
    -Dtools= -Dbuild-tests=false -Dvideo-codecs= -Dvulkan-layers= -Dlibunwind=disabled -Dlmsensors=disabled
ninja -C mesa-build src/freedreno/vulkan/libvulkan_freedreno.dylib
built_driver=mesa-build/src/freedreno/vulkan/libvulkan_freedreno.dylib
nm -uj "$built_driver" > "$work/undefined-symbols"
if grep -E 'dwv_|yudi_xnudrm_' "$work/undefined-symbols" >&2; then
    echo "Turnip has unresolved yudi transport symbols" >&2
    exit 1
fi
nm -gjU "$built_driver" > "$work/exported-symbols"
grep -Fxq '_vk_icdGetInstanceProcAddr' "$work/exported-symbols"
cp "$built_driver" "$libs/libvulkan_virtio.dylib"
install_name_tool -id @rpath/libvulkan_virtio.dylib "$libs/libvulkan_virtio.dylib"
for path in ../Frameworks ../../../Frameworks; do
    manifest="$contents/Resources/virtio_icd.aarch64.json"
    if [[ $path == ../../../Frameworks ]]; then manifest="$contents/Resources/vulkan/icd.d/virtio_icd.aarch64.json"; fi
    printf '{"file_format_version":"1.0.1","ICD":{"library_path":"%s/libvulkan_virtio.dylib","api_version":"1.4.363","library_arch":"64"}}\n' "$path" > "$manifest"
done

for binary in "$contents/MacOS/XnuCpuMetal" "$libs"/*.dylib; do
    [[ $(lipo -archs "$binary") == arm64e ]] || { echo "Unexpected architecture in $binary" >&2; exit 1; }
    codesign --force --sign - "$binary"
done
codesign --force --sign - "$bundle"
# WindowServer loads the root-owned bundle as a different user, even with umask 077.
chmod -R u+rwX,go+rX,go-w "$bundle"
codesign --verify --deep --strict "$bundle"
tar -czf "$output/XnuCpuMetal-arm64e.bundle.tar.gz" XnuCpuMetal.bundle
(cd "$output" && shasum -a 256 XnuCpuMetal-arm64e.bundle.tar.gz > SHA256SUMS)
