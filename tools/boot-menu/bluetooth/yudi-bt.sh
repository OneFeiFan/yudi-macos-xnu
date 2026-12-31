#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Bluetooth in a decrypted yudi OrangeFox. Started by init after unlocking,
# or by hand. Firmware is read from the current slot, bonds from Android.
set -u
umask 077
here=$(cd "$(dirname "$0")" && pwd -P)
# A launch kit brings the current program only. BlueZ and the bonds stay in the
# folder that was installed once.
home=$here
[ -d "$here/run" ] || home=${YUDI_BT_HOME:-/data/adb/yudi-bt}
run=$home/run
state=$home/state
tmp=/tmp/yudi-bt
bus=$tmp/bus
export DBUS_SYSTEM_BUS_ADDRESS="unix:path=$bus"

die() { echo "失败：$*" >&2; exit 1; }
guard() {
    [ "$(id -u)" = 0 ] || die "需要 root"
    [ "$(getprop ro.product.device)" = yudi ] || die "只支持 yudi"
    [ "$(getprop init.svc.recovery)" = running ] || die "请在橙狐里运行"
    [ "$(getprop twrp.user.0.decrypt)" = 1 ] || die "请先解锁"
    [ -s "$run/bluetoothd" ] && [ -s "$here/yudi-bt" ] || die "目录不完整，请重新推送"
    # A copy that passed through Windows has lost its execute bits.
    chmod 700 "$home" "$run" "$run"/*
}
ld() { prog=$1; shift; "$run/ld-linux-aarch64.so.1" --library-path "$run" "$run/$prog" "$@"; }
alive() { [ -f "$tmp/$1.pid" ] && kill -0 "$(cat "$tmp/$1.pid")" 2>/dev/null; }
# name command...: runs in its own session, survives adb and the menu.
service() {
    name=$1; shift
    setsid "$@" > "$tmp/$name.log" 2>&1 </dev/null &
    echo "$!" > "$tmp/$name.pid"
    # init and adbd kill everything in their control group when they restart.
    echo "$!" 2>/dev/null > /sys/fs/cgroup/cgroup.procs || echo "$!" 2>/dev/null > /acct/cgroup.procs || :
}
end() {
    if alive "$1"; then
        pid=$(cat "$tmp/$1.pid")
        kill -TERM "$pid" 2>/dev/null
        i=0; while kill -0 "$pid" 2>/dev/null; do
            i=$((i+1)); if [ "$i" -gt 50 ]; then kill -KILL "$pid"; break; fi
            sleep 0.1
        done
    fi
    rm -f "$tmp/$1.pid"
}
wait_for() { # seconds command...
    n=$(($1*5)); shift
    while ! "$@"; do n=$((n-1)); [ "$n" -gt 0 ] || return 1; sleep 0.2; done
}
ready() { grep -q '^YUDI_BT_READY' "$tmp/radio.log" 2>/dev/null; }
started() { ready || ! alive radio; }

firmware() {
    slot=$(getprop ro.boot.slot_suffix)
    case "$slot" in _a|_b) ;; *) return 1 ;; esac
    mkdir -p "$tmp/mnt" "$tmp/firmware"
    mount -r -t vfat "/dev/block/bootdevice/by-name/bluetooth$slot" "$tmp/mnt" || return 1
    cp "$tmp"/mnt/image/hpbtfw* "$tmp"/mnt/image/hpnv* "$tmp/firmware/"
    code=$?
    umount "$tmp/mnt"
    return "$code"
}
stop() {
    end bluetoothd
    end dbus
    end radio
}
start() {
    if alive bluetoothd; then echo "蓝牙：已在运行"; return 0; fi
    rm -rf "$tmp"
    mkdir -m 700 "$tmp"
    # Not run from the kit, which could then not be replaced.
    cp "$here/yudi-bt" "$tmp/yudi-bt" && chmod 700 "$tmp/yudi-bt" || die "不能准备蓝牙程序"
    mkdir -p "$state"
    chmod 700 "$state"
    [ -n "${YUDI_BT_FIRMWARE:-}" ] || firmware || die "读取蓝牙固件失败"
    # Fixed at build time in Ubuntu's bluetoothd. The ramdisk has no /var/lib.
    mkdir -p /var/lib
    if [ "$(readlink /var/lib/bluetooth)" != "$state" ]; then
        [ ! -e /var/lib/bluetooth ] || die "/var/lib/bluetooth 已被占用"
        ln -sfn "$state" /var/lib/bluetooth
    fi
    # glibc programs look root up here, Android has no such file. RAM only.
    [ -e /etc/passwd ] || { echo 'root:x:0:0:root:/:/system/bin/sh' > /etc/passwd; chmod 644 /etc/passwd; }
    [ -e /etc/group ] || { echo 'root:x:0:' > /etc/group; chmod 644 /etc/group; }
    cat > "$tmp/bus.conf" <<BUS
<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN" "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
 <type>system</type>
 <listen>unix:path=$bus</listen>
 <auth>EXTERNAL</auth>
 <policy context="default">
  <allow own="*"/><allow send_destination="*" eavesdrop="true"/><allow eavesdrop="true"/><allow user="*"/>
 </policy>
</busconfig>
BUS
    cat > "$tmp/main.conf" <<'CONF'
[General]
Name = 小米平板 6 Max
Class = 0x000114
FastConnectable = true
JustWorksRepairing = confirm
[Policy]
AutoEnable = true
CONF
    # shellcheck disable=SC2086
    service radio "$tmp/yudi-bt" up --firmware "${YUDI_BT_FIRMWARE:-$tmp/firmware}" --state "$state" ${YUDI_BT_ARGS:-}
    wait_for 40 started
    if ! ready; then cat "$tmp/radio.log" >&2; stop; die "蓝牙芯片没有启动"; fi
    ln="$run/ld-linux-aarch64.so.1"
    service dbus "$ln" --library-path "$run" "$run/dbus-daemon" --nofork --config-file="$tmp/bus.conf"
    wait_for 5 test -S "$bus" || { stop; die "消息总线没有启动"; }
    # Input only. No audio, network or file transfer services.
    service bluetoothd "$ln" --library-path "$run" "$run/bluetoothd" -n -f "$tmp/main.conf" -p input,hog,policy,battery,deviceinfo,gap,autopair
    sleep 1
    alive bluetoothd || { cat "$tmp/bluetoothd.log" >&2; stop; die "bluetoothd 没有启动"; }
    echo "蓝牙：已启动。已配对的键盘和笔会自动连接"
}
# For init: stays in the foreground and takes the radio down with it.
run() {
    trap 'stop; exit 0' TERM INT HUP
    start || return 1
    while alive bluetoothd && alive radio; do sleep 2; done
    echo "蓝牙：意外停止" >&2
    stop
    return 1
}
status() {
    if ! alive bluetoothd; then echo "蓝牙：未运行"; return 1; fi
    grep '^YUDI_BT_READY' "$tmp/radio.log"
    ld bluetoothctl devices Paired
    echo "已连接："
    ld bluetoothctl devices Connected
}
# A new keyboard, mouse or pen. Put it into pairing mode first.
pair() {
    alive bluetoothd || die "先运行 yudi-bt.sh start"
    if [ $# = 0 ]; then
        ld bluetoothctl --timeout 12 scan on > /dev/null
        ld bluetoothctl devices
        echo "然后执行：yudi-bt.sh pair 地址"
        return 0
    fi
    ld bluetoothctl --timeout 60 --agent KeyboardDisplay pair "$1" &&
        ld bluetoothctl trust "$1" && ld bluetoothctl connect "$1"
}
guard
case "${1:-}" in
    start|stop|status|run) "$1" ;;
    pair) shift; pair "$@" ;;
    *) echo "用法：sh yudi-bt.sh start | stop | status | run | pair [地址]" >&2; exit 2 ;;
esac
