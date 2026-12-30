#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Offline ARM64 external display modules. No installation or guest build.
set -euo pipefail
umask 077
[[ $# == 2 ]] || { echo "usage: $0 FKI_OUTPUT NEW_DIRECTORY" >&2; exit 2; }
here=$(dirname "$(realpath -e "$0")")
project=$(realpath -e "$here/../../..")
ack=$(realpath -e "$1")
[[ -n $2 && ! -L $2 && ! -e $2 ]]
target=$(realpath -m "$2")
[[ $target == "$project"/out/* && $target/ != "$ack/"* ]]
clang=$(realpath -e "$ack/src/prebuilts-master/clang/host/linux-x86/clang-r416183b")
(
    cd "$ack"
    sha256sum --quiet -c <<'EOF'
89829edda3db334ec2743d43a00a47129a832955cbc117dc5ae0b2606801f145  out/dist/Image
20beed8b58383a2498f5ceb8e460f8b37505c52176bf10136c96e2aa9ecda08d  out/common/Module.symvers
6aae851b153e523584cd456884aa539c0e1568bf19f847054c4f27f6ecaa0614  out/common/.config
EOF
)
mkdir -p "$(dirname "$target")"
scratch=$(mktemp -d "$(dirname "$target")/display.XXXXXXXX")
cleanup() {
    [[ $scratch == "$project"/out/*/display.???????? || $scratch == "$project"/out/display.???????? ]] || return 1
    [[ $(realpath -e "$scratch") == "$scratch" ]] || return 1
    rm -rf -- "$scratch"
}
trap cleanup EXIT
mkdir -p "$scratch"/{graphics,results,yudi-gpu}
cp -R "$project/source/graphics"/{host,scanout-provider} "$scratch/graphics/"
patch -s --batch --forward --fuzz=0 -d "$scratch/graphics/host" -p1 < "$project/source/xnulinux/fki-memory/dma-loan.patch"
gpu=$project/tools/gpu-native
cp "$gpu/host"/{yudi_gpu.c,gpu-ioctl.h,gpu-link.h} "$gpu/wire.h" "$scratch/yudi-gpu/"
printf '%s\n' 'obj-m += yudi_gpu.o' 'ccflags-y += -std=gnu11 -Wno-declaration-after-statement' >"$scratch/yudi-gpu/Makefile"
# Preserve measured SCM strings via Kbuild's release metadata input.
# These identify the reference build. Record the actual source digests separately.
for m in graphics/host graphics/scanout-provider/yudi-scanout; do
    printf '%s\n' '-gfc82a10560ea-dirty' >"$scratch/$m/.scmversion"
done
printf '%s\n' '-gbe90c1b58316-dirty' >"$scratch/yudi-gpu/.scmversion"
(cd "$scratch"; find graphics yudi-gpu -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) >"$scratch/results/source.sha256"

# These absolute strings occur in the deployed DWARF. Never open a previous
# build tree. The two views are read-only mounts of the same new FKI export.
v=/home/test/projects/yudi-macos-xnu/out
a=$v/android-fki-7hookp83
b=$v/rec-memory-fit-1228/ack
src=$v/fki-submit-20261227/modules/build.EAABtErG
printf 'include %s/src/common/Makefile\n' "$a" >"$scratch/display.mk"
printf 'include %s/src/common/Makefile\n' "$b" >"$scratch/native.mk"
bwrap --die-with-parent --unshare-net --unshare-pid --clearenv \
    --ro-bind /usr /usr --ro-bind /etc /etc --ro-bind /sys /sys \
    --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --dir /tmp/home --setenv HOME /tmp/home \
    --setenv PATH /usr/bin:/bin --setenv LC_ALL C.UTF-8 --ro-bind "$clang" /clang \
    --ro-bind "$ack/src/common" "$a/src/common" --ro-bind "$ack/src/common" "$b/src/common" \
    --ro-bind "$ack/out/common" "$a/build-out/common" --ro-bind "$ack/out/common" "$b/out/common" \
    --ro-bind "$scratch/display.mk" "$a/build-out/common/Makefile" \
    --ro-bind "$scratch/native.mk" "$b/out/common/Makefile" \
    --bind "$scratch" "$src" --chdir "$src" bash -seu -- "$a/build-out/common" "$b/out/common" <<'BUILD'
dma=$PWD/graphics/host
scan=$PWD/graphics/scanout-provider/yudi-scanout
gpu=$PWD/yudi-gpu
args=(ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu-)
PATH=/clang/bin:$PATH make -j1 -C "$1" "${args[@]}" M="$dma" KCFLAGS=-DYUDI_SCANOUT_ONLY=1 modules
PATH=/clang/bin:$PATH make -j1 -C "$1" "${args[@]}" M="$scan" KBUILD_EXTRA_SYMBOLS="$dma/Module.symvers" modules
PATH=/usr/lib/llvm-14/bin:$PATH make -j1 -C "$2" "${args[@]}" M="$gpu" CC=clang AS=clang GCC_TOOLCHAIN=/ ccflags-remove-y= \
    "KCFLAGS=-ffile-prefix-map=$gpu=yudi-gpu" modules
cp "$dma/yudi_dma16.ko" "$scan/yudi_scanout.ko" "$gpu/yudi_gpu.ko" results/
BUILD
(
    cd "$scratch/results"
    sha256sum ./*.ko
    sha256sum -c <<'EOF'
7d752265350da3032d66d0f5912fea31347a90f78130081016620c52e4e824df  yudi_dma16.ko
c07dad8d08975767ab54b54f8d9273b97dc680d2b133e599f89baf089f6cc2be  yudi_scanout.ko
322cd227e3583041c470163045bb899d1907fd8dd8545162cf16ac96a5627d2a  yudi_gpu.ko
EOF
)
mv -Tn "$scratch/results" "$target"
test ! -e "$scratch/results"
echo DISPLAY_MODULES_EXACT
