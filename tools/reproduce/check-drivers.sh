#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Compile three independent IOKit drivers against SDK headers in a scratch tmpfs.
# Nothing is linked, signed or installed. Only the check log leaves the sandbox.
set -euo pipefail
[[ $# == 1 ]] || { echo "Usage: bash $0 /path/to/MacOSX26.1.sdk" >&2; exit 2; }
root=$(realpath -e "$(dirname "$0")/../..")
sdk=$(realpath -e "$1")
test -d "$sdk/System/Library/Frameworks/Kernel.framework/Headers"
bwrap --die-with-parent --unshare-net --unshare-pid --clearenv \
    --ro-bind /usr /usr --ro-bind /etc /etc --symlink usr/bin /bin \
    --symlink usr/lib /lib --symlink usr/lib64 /lib64 --dev /dev --proc /proc \
    --tmpfs /tmp --dir /tmp/home --setenv HOME /tmp/home \
    --setenv PATH /usr/lib/llvm-21/bin:/usr/bin:/bin \
    --ro-bind "$root/source/xnulinux/kexts" /src --ro-bind "$sdk" /MacOSX26.1.sdk \
    --tmpfs /out --chdir /src bash -seu <<'BUILD'
sdk=/MacOSX26.1.sdk
clang++ --version
for name in XnuDisk XnuDisplay XnuInput; do
    opt=()
    case $name in
        # Use standard and stable kernel APIs. sys/file.h declares kauth_cred_t.
        XnuDisplay) opt=(-DYUDI_NATIVE_SCANOUT=1 -D__APPLE_API_STRICT_CONFORMANCE=1 -include sys/file.h);;
        # Avoid userspace MacTypes.h in the SDK's HID headers.
        XnuInput) opt=(-DYUDI_REC_PEN=1);;
    esac
    clang++ -c -target arm64e-apple-macos26.1 -isysroot "$sdk" -nostdinc \
        -std=gnu++20 -O2 -mkernel -fapple-kext -fno-exceptions -fno-rtti -DKERNEL=1 \
        -isystem "$(clang++ -print-resource-dir)/include" \
        -isystem "$sdk/System/Library/Frameworks/Kernel.framework/Headers" \
        -I /src/include "${opt[@]}" "$name/$name.cpp" -o "/out/$name.o"
    file "/out/$name.o" | grep -F 'Mach-O 64-bit arm64e'
    sha256sum "$name/$name.cpp" "/out/$name.o"
done
echo DRIVERS_SDK_COMPILE_OK
BUILD
