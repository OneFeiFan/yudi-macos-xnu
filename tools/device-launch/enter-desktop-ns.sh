#!/system/bin/sh
set -eu
export PATH=/system/bin

if [ "$(id -u)" -ne 0 ]; then
    echo "Run this launcher as Android root." >&2
    exit 1
fi

root=/data/local/chroots/debian-arm64/rootfs
if [ "$#" -eq 0 ]; then
    set -- /bin/bash --login
fi

exec unshare -m /system/bin/sh -c '
    set -eu
    umask 022
    root=$1
    shift

    mount -o rslave none /
    if awk '\''$5 == "/data" && / shared:/ { found=1 } END { exit !found }'\'' /proc/self/mountinfo; then
        echo "Refusing to mount under a shared /data." >&2
        exit 1
    fi

    mount -t proc -o ro,nosuid,nodev,noexec proc "$root/proc"
    # libdrm needs the real sysfs (drmGetDevice2 reads /sys/dev/char and
    # /sys/class/drm); an empty tmpfs makes the Mesa loader fail with
    # "failed to retrieve device information".
    if [ -x /data/adb/ksu/bin/busybox ]; then
        /data/adb/ksu/bin/busybox mount -o bind /sys "$root/sys" || \
            mount -t tmpfs -o ro,nosuid,nodev,noexec,mode=755,size=1m tmpfs "$root/sys"
    else
        mount -t tmpfs -o ro,nosuid,nodev,noexec,mode=755,size=1m tmpfs "$root/sys"
    fi
    mount -t tmpfs -o nosuid,nodev,mode=755,size=64m tmpfs "$root/run"
    # Anland: expose the Android display daemon socket at /run/display.sock
    if [ -S /data/local/tmp/display_daemon.sock ]; then
        touch "$root/run/display.sock"
        if [ -x /data/adb/ksu/bin/busybox ]; then
            /data/adb/ksu/bin/busybox mount -o bind /data/local/tmp/display_daemon.sock "$root/run/display.sock"
        else
            mount -o bind /data/local/tmp/display_daemon.sock "$root/run/display.sock"
        fi
    else
        echo "warning: /data/local/tmp/display_daemon.sock not found" >&2
    fi
    # macOS framebuffer + input for the mac bridge
    mkdir -p "$root/mac"
    if [ -x /data/adb/ksu/bin/busybox ]; then
        /data/adb/ksu/bin/busybox mount -o bind /data/local/tmp/xnu-native-e2e-test "$root/mac" || true
    else
        mount -o bind /data/local/tmp/xnu-native-e2e-test "$root/mac" || true
    fi
    mount -t tmpfs -o nosuid,mode=755,size=8m tmpfs "$root/dev"
    mkdir -p "$root/dev/dri"
    toybox mknod -m 666 "$root/dev/dri/renderD128" c 226 128
    toybox mknod -m 666 "$root/dev/dri/card0" c 226 0
    toybox mknod -m 666 "$root/dev/kgsl-3d0" c 504 0
    mkdir -p "$root/dev/dma_heap"
    toybox mknod -m 666 "$root/dev/dma_heap/system" c 248 1
    toybox mknod -m 666 "$root/dev/null" c 1 3
    toybox mknod -m 666 "$root/dev/zero" c 1 5
    toybox mknod -m 666 "$root/dev/full" c 1 7
    toybox mknod -m 666 "$root/dev/random" c 1 8
    toybox mknod -m 666 "$root/dev/urandom" c 1 9
    toybox mknod -m 666 "$root/dev/tty" c 5 0
    mkdir "$root/dev/pts" "$root/dev/shm"
    mount -t devpts -o newinstance,ptmxmode=0666,mode=0620,gid=5,nosuid,noexec devpts "$root/dev/pts"
    mount -t tmpfs -o nosuid,nodev,mode=1777,size=64m tmpfs "$root/dev/shm"
    ln -s pts/ptmx "$root/dev/ptmx"
    ln -s /proc/self/fd "$root/dev/fd"
    ln -s fd/0 "$root/dev/stdin"
    ln -s fd/1 "$root/dev/stdout"
    ln -s fd/2 "$root/dev/stderr"

    exec env -i HOME=/root USER=root LOGNAME=root LANG=C.UTF-8 \
        TERM="${TERM:-xterm}" PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
        /system/bin/chroot "$root" "$@"
' chroot-session "$root" "$@"
