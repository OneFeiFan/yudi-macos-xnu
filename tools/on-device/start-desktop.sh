#!/system/bin/sh
# Start the macOS desktop session on the tablet after a reboot.
#
# usage: start-desktop.sh zero-diag-<tag>
#
# Loads the two provider modules, then runs the validated launch chain from
# tools/device-launch (installed on the tablet). The launcher returns after it
# has started the host daemon and the display bridge; the session keeps running
# in the background. Observe visible-ab/<tag>.bridge.log for `source=shared`
# and a growing `presented` counter.
#
# Paths can be overridden with XNU_BOOT_DIR and XNU_E2E_DIR.
set -eu

tag=${1:?usage: start-desktop.sh zero-diag-<tag>}
case "$tag" in
    zero-diag-[a-z]*) : ;;
    *) echo "invalid session tag (zero-diag-...)" >&2; exit 2 ;;
esac

boot=${XNU_BOOT_DIR:-/data/local/tmp/yudi-redeploy-20261207}
launch=${XNU_LAUNCH_DIR:-$boot/github-47723555518}
e2e=${XNU_E2E_DIR:-/data/local/tmp/xnu-native-e2e-test}

test ! -d /sys/module/xnu || { echo "xnu module is already loaded" >&2; exit 4; }
# Scripts copied through /sdcard often lose the execute bit; invoke with sh.
test -r "$launch/start.sh" || { echo "launcher missing: $launch/start.sh" >&2; exit 5; }

setenforce 0
insmod "$boot/yudi_dma16.ko"
insmod "$boot/yudi_scanout.ko"
test -r /sys/module/yudi_dma16/parameters/pressure_epoch || {
    echo "dma16 provider is missing pressure_epoch" >&2
    exit 6
}

cd "$launch"
YUDI_RECOVERED_NETWORK=0 sh start.sh "$tag" observe
echo "YUDI_ON_DEVICE_DESKTOP_STARTED tag=$tag status=$e2e/visible-ab/$tag.launcher.status"
