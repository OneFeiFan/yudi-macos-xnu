#!/usr/bin/env bash
# Build only the external modules against the public FKI header and ABI contract.
set -euo pipefail
root=$PWD
test "$(git -C fki rev-parse HEAD)" = "$FKI_REVISION"
export ACK_BIN="$root/clang/clang-r416183b/bin"
if [[ ! -e "$ACK_BIN/clang-12" ]]; then
    git init -q clang
    git -C clang remote add origin https://android.googlesource.com/platform/prebuilts/clang/host/linux-x86
    git -C clang sparse-checkout init --cone
    git -C clang sparse-checkout set clang-r416183b
    git -C clang fetch --filter=blob:none --depth=1 origin "$CLANG_REVISION"
    git -C clang checkout --detach "$CLANG_REVISION"
fi
echo "5c190576d99caae4d351993a8160c092e3fe07c469fbdf6f7e36a4a9ca7c2dc5  $ACK_BIN/clang-12" | sha256sum -c -
"$ACK_BIN/clang" --version
src="$root/fki/source"
out="$root/out/ack"
dist="$root/out/fki-dist"
mkdir -p "$out" "$dist"
# The release kernel is built from an exported common/ tree without an SCM suffix.
export GIT_CEILING_DIRECTORIES="$root/fki"
(
    export PATH="$ACK_BIN:$PATH" ROOT_DIR="$root/fki" KERNEL_DIR=source
    set +u
    source "$src/build.config.gki.aarch64"
    set -u
    export ARCH LLVM LLVM_IAS CROSS_COMPILE CROSS_COMPILE_COMPAT KCFLAGS
    args=(-C "$src" O="$out" CLANG_TRIPLE=aarch64-linux-gnu-)
    make "${args[@]}" "$DEFCONFIG"
    # Use the exact lists declared by this ACK tree, including abi_gki_aarch64_fki.
    cd "$src"
    python3 - "$KMI_SYMBOL_LIST" $ADDITIONAL_KMI_SYMBOL_LISTS > "$out/abi_symbollist.raw" <<'PY'
import configparser, sys
lists = configparser.ConfigParser(allow_no_value=True, strict=False)
lists.optionxform = str
for file in sys.argv[1:]:
    with open(file) as src:
        lists.read_file(src)
names = {name for group in lists.sections() if group.endswith(("whitelist", "symbol_list"))
         for name in lists[group]}
if "fki_enter" not in names:
    raise SystemExit("Missing FKI ABI list")
print("\n".join(sorted(names)))
PY
    scripts/config --file "$out/.config" -d UNUSED_SYMBOLS -e TRIM_UNUSED_KSYMS \
        --set-str UNUSED_KSYMS_WHITELIST "$out/abi_symbollist.raw"
    make "${args[@]}" olddefconfig
    for flag in FKI MODVERSIONS TRIM_UNUSED_KSYMS LTO_CLANG_THIN CFI_CLANG; do
        grep -Fx "CONFIG_$flag=y" "$out/.config"
    done
    make "${args[@]}" -j"$(nproc)" modules_prepare
)
test "$(cat "$out/include/config/kernel.release")" = 5.10.272
# Pinned 82bdfaa export CRCs from builds 48956344546 and 48959557348.
# Kbuild also needs an empty namespace column for these vmlinux symbols.
test "$FKI_REVISION" = 82bdfaa2874b02ff07b61e857a7db7f73cc58c2d
abi="$root/.github/abi/yudi-5.10.272.symvers"
echo "9cf6c855fa735e3e566e132dbb7c45d882b18532a194dec3eff9906bcc745670  $abi" | sha256sum -c -
awk '{print $0 "\t"}' "$abi" > "$out/Module.symvers"
if [[ ${YUDI_FKI_EXTENTS:-0} == 1 ]]; then
    extra="$root/.github/abi/yudi-5.10.272-extents.symvers"
    echo "8701c61918e429824a8abe484bee4b38130f20620de15a3474ac5d0f37767bb1  $extra" | sha256sum -c -
    awk '{print $0 "\t"}' "$extra" >> "$out/Module.symvers"
fi
if [[ ${YUDI_FKI_LOANS:-0} == 1 ]]; then
    extra="$root/.github/abi/yudi-5.10.272-loans.symvers"
    echo "61753e8864c3ea0728181e4c006bb624fe6ff7cfcd48a54e90ba1e9c1c22c714  $extra" | sha256sum -c -
    awk '{print $0 "\t"}' "$extra" >> "$out/Module.symvers"
fi
grep -qw fki_file_sync "$out/Module.symvers"
bash tools/build-kmods.sh "$out" "$root/out/kmods"
cp out/kmods/{yudi_dma16,yudi_scanout,xnu}.ko "$dist/"
if [[ ${YUDI_GRAPHICS:-legacy} == b13 ]]; then
    test "$(modinfo -F yudi_profile "$dist/yudi_dma16.ko")" = b13
    aarch64-linux-gnu-nm "$dist/yudi_dma16.ko" > "$out/yudi-dma16-symbols"
    grep -qw __crc_yudi_import_guest_groups "$out/yudi-dma16-symbols"
    if grep -Eq 'register_shrinker|yudi_fast_ioctl|yudi_refill_workfn' "$out/yudi-dma16-symbols"; then
        echo 'Unexpected legacy DMA allocator in B13' >&2
        exit 1
    fi
fi
cp "$out/Module.symvers" "$dist/"
cp "$out/.config" "$dist/kernel.config"
cd "$dist"
for file in *.ko; do
    modinfo -F vermagic "$file" | grep '^5\.10\.272 '
    modprobe --dump-modversions "./$file" > "$file.versions"
    test -s "$file.versions"
done
printf '%s\n' "$GITHUB_SHA" > SOURCE-REVISION
printf '%s\n' "$FKI_REVISION" > KERNEL-REVISION
sha256sum -- * > SHA256SUMS
