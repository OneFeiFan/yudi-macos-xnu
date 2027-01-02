#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Offline ARM64 display modules and optional native XNU host. No installation or guest build.
set -euo pipefail
umask 077
native=0
exclusive=0
if [[ ${1-} == --exclusive ]]; then native=1; exclusive=1; shift; fi
if [[ ${1-} == --native ]]; then native=1; shift; fi
[[ $# == 2 ]] || { echo "usage: $0 [--native|--exclusive] FKI_OUTPUT NEW_DIRECTORY" >&2; exit 2; }
here=$(dirname "$(realpath -e "$0")")
project=$(realpath -e "$here/../../..")
ack=$(realpath -e "$1")
[[ -n $2 && ! -L $2 && ! -e $2 ]]
target=$(realpath -m "$2")
[[ $target == "$project"/out/* && $target/ != "$ack/"* ]]
clang=$(realpath -e "$ack/src/prebuilts-master/clang/host/linux-x86/clang-r416183b")
pool=$project/tools/boot-menu/memory/exclusive
if (( exclusive )); then
    python3 -IB "$pool/verify.py" "$ack"
else
(
    cd "$ack"
    sha256sum --quiet -c <<'EOF'
89829edda3db334ec2743d43a00a47129a832955cbc117dc5ae0b2606801f145  out/dist/Image
20beed8b58383a2498f5ceb8e460f8b37505c52176bf10136c96e2aa9ecda08d  out/common/Module.symvers
6aae851b153e523584cd456884aa539c0e1568bf19f847054c4f27f6ecaa0614  out/common/.config
EOF
)
fi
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
if (( ! exclusive )); then
    patch -s --batch --forward --fuzz=0 -d "$scratch/graphics/host" -p1 < "$project/source/xnulinux/fki-memory/dma-loan.patch"
fi
gpu=$project/tools/gpu-native
cp "$gpu/host"/{yudi_gpu.c,gpu-ioctl.h,gpu-link.h} "$gpu/wire.h" "$scratch/yudi-gpu/"
printf '%s\n' 'obj-m += yudi_gpu.o' 'ccflags-y += -std=gnu11 -Wno-declaration-after-statement' >"$scratch/yudi-gpu/Makefile"
# Preserve measured SCM strings via Kbuild's release metadata input.
# These identify the reference build. Record the actual source digests separately.
for m in graphics/host graphics/scanout-provider/yudi-scanout; do
    printf '%s\n' '-gfc82a10560ea-dirty' >"$scratch/$m/.scmversion"
done
printf '%s\n' '-gbe90c1b58316-dirty' >"$scratch/yudi-gpu/.scmversion"

if (( native )); then
    # Prepare the native FKI host module strictly from the pinned source checkout.
    x="$project/source/xnulinux"
    wifi="$project/tools/boot-menu/wifi"
    mkdir -p "$scratch/xnulinux/xnu-patches"
    cp -R "$x"/{xnu-ko,iosurface_import.h,shared_scanout.h} "$scratch/xnulinux/"
    cp -R "$x/xnu-patches/include" "$scratch/xnulinux/xnu-patches/"
    module="$scratch/xnulinux/xnu-ko"
    apply_host_patch() {
        if (( exclusive )); then
            # Both shared patches anchor their exit hook just before the
            # optional loan cleanup. Use the next two context lines instead.
            sed -e 's/^ \txnufb_cleanup();$/ \tif (window_l1) {/' \
                -e 's/^ \tcancel_delayed_work_sync(&loan_cleanup);$/ \txnufb_cleanup();/' "$1"
        else
            cat "$1"
        fi | patch -s --batch --forward --fuzz=0 -d "$module" -p1
    }
    apply_host_patch "$x/fki-memory/xnu-ko.patch"
    apply_host_patch "$x/fki-memory/sleep-input.patch"
    if (( ! exclusive )); then
        apply_host_patch "$x/fki-memory/host-service.patch"
        cp "$x/fki-memory"/{loan,host-loan,host-exchange,host-service}.h "$module/"
    fi
    apply_host_patch "$wifi/scan-host.patch"
    python3 -IB - "$project" "$scratch" "$module" <<'PY_MODULE'
from pathlib import Path
import runpy
import shutil
import sys

project, stage, module = map(Path, sys.argv[1:])
menu = project / "tools/boot-menu"
fit = runpy.run_path(str(menu / "memory/fit/project.py"))
fit["project"](stage / "fit")
shutil.copyfile(stage / "fit/fki_extents.h", module / "fki_extents.h")
leave = runpy.run_path(str(menu / "wifi/leave-stage.py"))["stage"](stage / "leave")
shutil.copyfile(leave / "leave-slot.h", module / "leave-slot.h")
native = runpy.run_path(str(menu / "wifi/native/stage.py"))["rec"](stage / "radio")
for f in ("scan-abi.h", "scan-host.h", "scan-slot.h"):
    shutil.copyfile(native / f, module / f)
PY_MODULE
    patch -s --batch --forward --fuzz=0 -d "$module" -p1 < "$wifi/after-disk.patch"
    cp "$gpu/host/gpu-link.h" "$gpu/wire.h" "$module/"
    apply_host_patch "$gpu/host/xnu-ko.patch"
    if (( exclusive )); then
        patch -s --batch --forward --fuzz=0 -d "$module" -p1 < "$x/fki-memory/panel-host.patch"
        cp "$project/tools/boot-native/audio-owner"/audio-{abi,state,host}.h "$module/"
        patch -s --batch --forward --fuzz=0 -d "$module" -p1 < "$x/fki-memory/sound-host.patch"
        cp "$x/fki-memory/wire-host.h" "$x/kexts/include/wire-abi.h" "$module/"
        python3 -IB "$x/fki-memory/wire-host.py" "$module/xnu_main.c"
        profile=$(cat "$ack/exclusive-mib")
        if [[ $profile == 12608 ]]; then
            cp "$pool/compact.h" "$module/fox-claim.h"
        else
            cp "$pool/claim.h" "$module/fox-claim.h"
        fi
        python3 -IB - "$module/xnu_main.c" "$profile" <<'PY_FOX'
from pathlib import Path
import sys
p = Path(sys.argv[1])
s = p.read_text()
for old,new in [('#include "fki_extents.h"', '#include "fki_extents.h"\n#include "fox-claim.h"'),
                ('int err = yudi_ram_alloc(', 'int err = yudi_fox_alloc(')]:
    if s.count(old)!=1:
        raise ValueError(old)
    s=s.replace(old,new)
if sys.argv[2]=='12608':
    marker='a_cpu_entry = macho_sym(&img, "_linux64_cpu_entry");'
    # run_m2b resolves the memory ABI before calling enter_arm_init.
    # Only addresses in the relocated image survive the final lookup.
    enter=s[s.index('static int enter_arm_init('):s.index('static int run_m2a(')]
    caller=s[s.index('static int run_m2b('):s.index('static void xnu_release(void);')]
    if enter.count(marker)!=1 or 'macho_sym(' in enter.split(marker)[1] or (
            caller.rfind('macho_sym(') >= caller.index('enter_arm_init(ba)')):
        raise ValueError('KC firmware still in use')
    for old,new in [
        ('static void *blob;', ''),
        ('err = fki_blob_get(image, &data, &size, &blob);',
         '''err = yudi_fox_stage(&guest_ram, image, &data, &size,
			     (fki_u64)host_guard_mb * YUDI_MIB,
			     /* The bootstrap rounds down to one unit. */
			     (fki_u64)ram_mb * YUDI_MIB + YUDI_UNIT);'''),
        ('if (blob) fki_blob_put(blob);', ''),
        (marker, marker+'''
	/* macho_sym returns relocated addresses, never pointers into the file.
	 * build_boot has already copied the optional ramdisk and trust cache. */
	img.file = NULL;
	img.symtab = NULL;
	logkv("xnu: FKI pool KC staging bytes", img.file_size);
	img.file_size = 0;
	yudi_fox_unstage(&guest_ram);
	if (tc_blob) { fki_blob_put(tc_blob); tc_blob = NULL; tc_data = NULL; }
	if (rd_blob) { fki_blob_put(rd_blob); rd_blob = NULL; rd_data = NULL; }
	logs("xnu: FKI staging cleared");''')]:
        if s.count(old)!=1:
            raise ValueError(old)
        s=s.replace(old,new)
p.write_text(s)
PY_FOX
    fi
    cp "$scratch/yudi-gpu/.scmversion" "$module/.scmversion"
fi
inputs=(graphics yudi-gpu)
if (( native )); then inputs+=(xnulinux); fi
(cd "$scratch"; find "${inputs[@]}" -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) >"$scratch/results/source.sha256"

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
    --bind "$scratch" "$src" --chdir "$src" bash -seu -- "$a/build-out/common" "$b/out/common" "$native" <<'BUILD'
dma=$PWD/graphics/host
scan=$PWD/graphics/scanout-provider/yudi-scanout
gpu=$PWD/yudi-gpu
args=(ARCH=arm64 LLVM=1 LLVM_IAS=1 CROSS_COMPILE=aarch64-linux-gnu- CLANG_TRIPLE=aarch64-linux-gnu-)
PATH=/clang/bin:$PATH make -j1 -C "$1" "${args[@]}" M="$dma" KCFLAGS=-DYUDI_SCANOUT_ONLY=1 modules
PATH=/clang/bin:$PATH make -j1 -C "$1" "${args[@]}" M="$scan" KBUILD_EXTRA_SYMBOLS="$dma/Module.symvers" modules
PATH=/usr/lib/llvm-14/bin:$PATH make -j1 -C "$2" "${args[@]}" M="$gpu" CC=clang AS=clang GCC_TOOLCHAIN=/ ccflags-remove-y= \
    "KCFLAGS=-ffile-prefix-map=$gpu=yudi-gpu" modules
if [[ $3 == 1 ]]; then
    module=$PWD/xnulinux/xnu-ko
    PATH=/usr/lib/llvm-14/bin:$PATH make -j12 -C "$2" "${args[@]}" M="$module" CC=clang AS=clang GCC_TOOLCHAIN=/ ccflags-remove-y= \
        "KCFLAGS=-Wno-unused-but-set-variable -ffile-prefix-map=$module=xnulinux/xnu-ko" AFLAGS_world.o=-g0 \
        "KBUILD_EXTRA_SYMBOLS=$dma/Module.symvers $scan/Module.symvers $gpu/Module.symvers" modules
    cp "$module/xnu.ko" results/
fi
cp "$dma/yudi_dma16.ko" "$scan/yudi_scanout.ko" "$gpu/yudi_gpu.ko" results/
BUILD
(
    cd "$scratch/results"
    sha256sum ./*.ko
    if (( ! exclusive )); then
        echo '7d752265350da3032d66d0f5912fea31347a90f78130081016620c52e4e824df  yudi_dma16.ko' | sha256sum -c -
    fi
    sha256sum -c <<'EOF'
c07dad8d08975767ab54b54f8d9273b97dc680d2b133e599f89baf089f6cc2be  yudi_scanout.ko
8c96b668728820f1893e16ac5eca6e105737bf4457ae7f5eed582dc99f6f5e84  yudi_gpu.ko
EOF
    if (( exclusive )); then
        python3 -IB "$pool/verify.py" "$ack" xnu.ko
    elif (( native )); then
        python3 -IB - "$project/manifests/native-components.json" <<'CHECK' | sha256sum -c -
import json, sys
from pathlib import Path

expected = json.loads(Path(sys.argv[1]).read_bytes())["files"]["modules/xnu.ko"]
print(expected, " xnu.ko")
CHECK
    fi
)
mv -Tn "$scratch/results" "$target"
test ! -e "$scratch/results"
echo DISPLAY_MODULES_EXACT
if (( exclusive )); then echo NATIVE_HOST_MODULE_EXCLUSIVE; elif (( native )); then echo NATIVE_HOST_MODULE_EXACT; fi
