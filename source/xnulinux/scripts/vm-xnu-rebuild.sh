#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Inside the VM: apply xnulinux's XNU patches to the k27 tree, rebuild the kernel incrementally, and (when the macOS 27.2
# kernelcache is there) relink the kernel collection with Apple's kexts. The kernel's segment slots inside the collection
# (k27/segaddrs.sh) follow the kernel's size: when kc27-layout.py moves them, the kernel is linked again.
set -e -o pipefail	# a failed kernel build stops here: never repackage the previous kernel
case "${YUDI_REC_PEN-0}" in
  0|1) ;;
  *) echo "YUDI_REC_PEN must be 0 or 1" >&2; exit 2 ;;
esac
# A copied/streamed build script can select its source tree explicitly.
if [[ -n ${XNULINUX_SRC:-} ]]; then
  src=$(cd "$XNULINUX_SRC" && pwd -P)
elif [[ -f ${BASH_SOURCE[0]:-} && -d $(dirname "${BASH_SOURCE[0]}")/../xnu-patches ]]; then
  src=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
else
  echo "Set XNULINUX_SRC to the xnulinux source directory when running a copied or streamed script." >&2
  exit 1
fi
cd "${DVM_ROOT:-$HOME/w/dvm}"
case "${YUDI_KC_BUILD_ONLY:-0}" in
  0) ;;
  1) [[ -s out/kc/kc27.bin ]] || { echo "Missing out/kc/kc27.bin" >&2; exit 1; } ;;
  *) echo "YUDI_KC_BUILD_ONLY must be 0 or 1" >&2; exit 2 ;;
esac
export PATH=$PATH:/usr/lib/llvm-21/bin
T=out/k27/xnu
# Stage the entire series before updating any source. Unchanged files retain
# their mtime so the kernel builder can reuse incremental objects.
P="$src/xnu-patches"
case "${YUDI_FKI_EXTENTS:-0}" in
  0) memory_args=() ;;
  1)
    [[ ${YUDI_KC_BUILD_ONLY:-0} == 1 ]] || { echo "FKI extents require build-only mode" >&2; exit 2; }
    memory_args=(--fki-extents) ;;
  *) echo "Unknown YUDI_FKI_EXTENTS option" >&2; exit 2 ;;
esac
# XNU_ASSERTIONS=0 leaves out assert(), read-write lock owner records and proc
# reference backtraces, which every system call and fault pays for. It changes
# the configuration of the whole kernel, so the next build is a full one. Taken
# out first: the series itself is always checked against the plain sources.
case "${XNU_ASSERTIONS:-1}" in
  0|1) ;;
  *) echo "XNU_ASSERTIONS must be 0 or 1" >&2; exit 2 ;;
esac
# XNU_HOST_EVENTS=1 lets the host interrupt a driver, for tools/gpu-native.
case "${XNU_HOST_EVENTS:-0}" in
  0|1) ;;
  *) echo "XNU_HOST_EVENTS must be 0 or 1" >&2; exit 2 ;;
esac
option() {
  python3 -IB - "$src/scripts/apply-hosted-patches.py" "$T" "$P/options/$2.patch" "$1" <<'OPTION'
import runpy, sys
from pathlib import Path
script, tree, patch = map(Path, sys.argv[1:4])
lib = runpy.run_path(str(script))
tree, patch = tree.resolve(), patch.resolve()
if sys.argv[4] == 'apply':
    lib['apply_series'](tree, [patch])
elif lib['patch_in'](tree, patch, '--reverse', '--check').returncode == 0:
    result = lib['patch_in'](tree, patch, '--reverse')
    if result.returncode:
        raise SystemExit(result.stderr)
OPTION
}
option remove host-events
option remove no-assertions
python3 "$src/scripts/apply-hosted-patches.py" "$T" "$P" "${memory_args[@]}"
# Apply last, also to existing FKI trees whose optional memory patches are
# already installed. Archived builds keep their exact original series.
python3 -IB - "$src/scripts/apply-hosted-patches.py" "$T" "$P/preboot/0032-linux64-system-preboot.patch" <<'PREBOOT'
import runpy, sys
from pathlib import Path
script, tree, patch = map(Path, sys.argv[1:])
runpy.run_path(str(script))['apply_series'](tree.resolve(), [patch.resolve()])
PREBOOT
if [[ ${XNU_ASSERTIONS:-1} == 0 ]]; then option apply no-assertions; fi
if [[ ${XNU_HOST_EVENTS:-0} == 1 ]]; then option apply host-events; fi
# the machine layer's headers (shared with xnu.ko), where every component's sources find them
mkdir -p $T/EXTERNAL_HEADERS/linux64
for h in "$P"/include/*.h; do cmp -s "$h" "$T/EXTERNAL_HEADERS/linux64/$(basename "$h")" || cp "$h" "$T/EXTERNAL_HEADERS/linux64/"; done
if [ "${YUDI_FKI_LOANS:-0}" = 1 ]; then
    for name in loan.h guest-loan.h guest-exchange.h guest-service.h; do
        cp "$src/fki-memory/$name" "$T/EXTERNAL_HEADERS/linux64/$name"
    done
fi
# Hosted yudi supplies the virtual generic timer. The physical timer control
# register is outside its platform interface. The K27 builder refreshes the
# timer object when applying its per-object flags.
export XNU_VIRTUAL_TIMER_ONLY=1
t=$SECONDS; JOBS=12 bash k27/build-kernel27.sh 2>&1 | tail -15; echo "kernel: $((SECONDS - t)) s"
if [ -e out/kc/kc27.bin ]; then
  manifest_dir=$(mktemp -d out/k27/yudi-kexts.XXXXXX)
  trap 'rm -r -- "$manifest_dir"' EXIT
  linker_root="$PWD"
  if [[ ${YUDI_KC_BUILD_ONLY:-0} == 1 ]]; then
    linker_root="$PWD/$manifest_dir"
    mkdir "$linker_root/scripts"
    cp scripts/kc-build.py "$linker_root/scripts/"
  fi
  # A larger kernel can leave less than the pretty-printed prelink plist needs.
  # Apply only to the matching builder, retaining the original segment limits.
  compact_patch="$src/scripts/kc-compact-prelink.patch"
  # DVM can be a plain directory under the yudi checkout. Never let git
  # silently skip paths relative to that enclosing repository.
  ( cd "$linker_root"
    export GIT_CEILING_DIRECTORIES="$(dirname "$PWD")"
    if ! git apply --reverse --check "$compact_patch" 2>/dev/null; then
      git apply "$compact_patch"
    fi
    grep -q 'prelink metadata changed during XML compaction' scripts/kc-build.py
    if [[ ${YUDI_KC_BUILD_ONLY:-0} == 1 ]]; then
      git apply --whitespace=error "$src/scripts/kc-preserve-checks.patch"
      grep -q 'Keep the vendor measurement' scripts/kc-build.py
    fi
  )
  # the hosted system's extra Apple kexts (in kc27, not kept by default): IOSurface for actool, CoreImage and friends
  for id in $(grep -v '^#' "$P/kc-keep-extra.txt"); do grep -qx "$id" configs/kc-keep.txt || echo "$id" >> configs/kc-keep.txt; done
  # YUDI_KC_NFS=1: Apple's NFS client for the shared Android folder, with the library it names
  if [[ ${YUDI_KC_NFS:-0} == 1 ]]; then
    for id in com.apple.filesystems.nfs com.apple.kext.triggers; do grep -qx "$id" configs/kc-keep.txt || echo "$id" >> configs/kc-keep.txt; done
  fi
  previous_layout=$(cat k27/segaddrs.sh)
  python3 k27/kc27-layout.py out/kc/kc27.bin out/k27/kernel-k27.macho --write k27/segaddrs.sh | tail -2
  if [[ "$previous_layout" != "$(cat k27/segaddrs.sh)" ]]; then
    echo "kernel slots moved: linking the kernel again"
    JOBS=12 bash k27/build-kernel27.sh 2>&1 | tail -3
  fi
  # xnulinux's own kexts (kexts/*/NAME.json + NAME.cpp), built against the k27 kernel's objects and linked into the collection
  NATIVE=
  # IONetworkingFamily's kernel headers (IOKit/network/*.h) for XnuEthernet: Apple's open source IONetworkingFamily-188 (APSL,
  # fetched here, not kept in the repository), whose __PRIVATE_SPI__ declarations name the reserved slots 2-5 the shipped family
  # uses (the SDK's headers leave slot 5 a reserved stub the collection does not export)
  NETINC="$PWD/out/k27/netinc"; NETSRC="$PWD/out/k27/IONetworkingFamily-188"; mkdir -p "$NETINC/IOKit"
  [ -e "$NETSRC/IOEthernetController.h" ] || git clone -q --depth 1 --branch IONetworkingFamily-188 https://github.com/apple-oss-distributions/IONetworkingFamily.git "$NETSRC"
  ln -sfn "$NETSRC" "$NETINC/IOKit/network"
  # IOHIDFamily's kernel headers (IOKit/hid/*.h) for XnuInput and IOStorageFamily's (IOKit/storage/*.h) for XnuDisk: the SDK's
  # Kernel.framework has them
  for h in toolchains/sdks/*.sdk/System/Library/Frameworks/Kernel.framework/Headers/IOKit/hid; do
    [ -e "$h/IOHIDDevice.h" ] && { ln -sfn "$PWD/$h" "$NETINC/IOKit/hid"; ln -sfn "$PWD/$h/../hidsystem" "$NETINC/IOKit/hidsystem"; ln -sfn "$PWD/$h/../hidevent" "$NETINC/IOKit/hidevent"; ln -sfn "$PWD/$h/../graphics" "$NETINC/IOKit/graphics"; ln -sfn "$PWD/$h/../storage" "$NETINC/IOKit/storage"
      ln -sfn "$PWD/${h%%/System/*}/usr/include/TargetConditionals.h" "$NETINC/TargetConditionals.h"
      ln -sfn "$PWD/$h/../../HIDDriverKit" "$NETINC/HIDDriverKit"; break; }	# IOHIDDevice.h includes HIDDriverKit/IOHIDDevice.h
  done
  for n in XnuCPU XnuCpuMetal XnuDisk XnuDisplay XnuDrm XnuEAN XnuEthernet XnuInput; do
    dir="$src/kexts/$n"
    cp "$dir/$n.json" "$manifest_dir/$n.json"
    input_flags=()
    if [[ $n == XnuInput && ${YUDI_REC_PEN-0} == 1 ]]; then
      input_flags=(-D YUDI_REC_PEN=1)
    fi
    python3 scripts/build-native-kext.py "$n" "$dir/$n.cpp" "${input_flags[@]}" -I "$NETINC" -I "$src/kexts/include" --obj "${KEXT_OBJ:-k27-obj}"
    NATIVE="$NATIVE $manifest_dir/$n.json"
  done
  if [[ ${YUDI_KC_BUILD_ONLY:-0} == 1 ]]; then
    # Link with the measured vendor code unchanged. Publish the output only
    # after the arm64e entries and retained code measurement have been checked.
    images=$(sed -n 's/^DI_KEXTS="\([^"]*\)"$/\1/p' k27/try.sh)
    [[ "$images" == com.apple.driver.DiskImages* ]] || { echo "Unknown DiskImages layout" >&2; exit 1; }
    read -r -a disk_images <<< "$images"
    mapfile -t keep < configs/kc-keep.txt
    read -r -a native_files <<< "$NATIVE"
    PYTHONPATH="$PWD/scripts" python3 -B "$linker_root/scripts/kc-build.py" \
      out/kc/kc27.bin out/k27/kernel-k27.macho "$manifest_dir/verified.bin" \
      --keep "${keep[@]}" "${disk_images[@]}" --native "${native_files[@]}" >out/k27/kc-build.log
    if [[ ${YUDI_FKI_LOANS:-0} == 1 ]]; then memory_args+=(--fki-loans); fi
    python3 -B "$src/scripts/verify-hosted-kc.py" "$manifest_dir/verified.bin" "${memory_args[@]}"
    mv "$manifest_dir/verified.bin" out/k27/kc-k27.bin
    exit 0
  fi
  t=$SECONDS; K27_NO_BOOT=1 NATIVE="$NATIVE" bash k27/try.sh 0 2>&1 | tail -3; echo "collection: $((SECONDS - t)) s"
  grep -iE 'error|unresolved|XnuCpuMetal' out/k27/kc-build.log | tail -8 || true
  # AMFI of the collection's macOS expects the code-signature platform version of that build; the system disk's binaries
  # carry their own (macOS 27.0.1: 26 where 27.2's AMFI expects 27)
  python3 "$src/scripts/kc-amfi-platform.py" out/k27/kc-k27.bin ${AMFI_PLATFORM:-26}
  sudo cp out/k27/kc-k27.bin /lib/firmware/xnu/kc.bin
fi
ls -la out/k27/kernel-k27.macho
sudo cp out/k27/kernel-k27.macho /lib/firmware/xnu/kernel.macho
sync	# the VM may be stopped from the host right after (tart/krunkit stop): unsynced pages of the collection would be lost
