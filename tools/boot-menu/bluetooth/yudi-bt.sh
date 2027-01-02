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
    # Android has no such service. "stopped": macOS runs without the menu.
    case "$(getprop init.svc.recovery)" in running|stopped) ;; *) die "请在橙狐里运行" ;; esac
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
# macOS drives the chip itself: no BlueZ here, and what was paired in Android or
# with BlueZ stays as it is.
native() { [ -e "$home/native" ]; }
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
    if alive bluetoothd || { native && alive radio; }; then echo "蓝牙：已在运行"; return 0; fi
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
    if native; then
        # shellcheck disable=SC2086
        service radio "$tmp/yudi-bt" up --native "${YUDI_BT_WIRE:-/dev/xnu-bt}" --firmware "${YUDI_BT_FIRMWARE:-$tmp/firmware}" --pen-state "$state/pen.json" ${YUDI_BT_ARGS:-}
        wait_for 160 started        # macOS may still be starting
        if ! ready; then cat "$tmp/radio.log" >&2; stop; die "没有把蓝牙交给 macOS"; fi
        echo "蓝牙：已启动，由 macOS 控制。在系统设置里配对设备"
        return 0
    fi
    # shellcheck disable=SC2086
    service radio "$tmp/yudi-bt" up --firmware "${YUDI_BT_FIRMWARE:-$tmp/firmware}" --state "$state" --pen-reconnect "$here/yudi-bt.sh" ${YUDI_BT_ARGS:-}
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
    while alive radio && { native || alive bluetoothd; }; do sleep 2; done
    echo "蓝牙：意外停止" >&2
    stop
    return 1
}
# For the desktop: start alone leaves nobody to notice when one of them dies.
# Three repairs in a session, since each one takes the power off the chip. Ends
# after stop, or once the module that runs macOS is gone.
keep() {
    trap 'stop; exit 0' TERM INT HUP
    left=3 seen=0
    # In a shell of its own: a failed start exits, and must not take this along.
    (start) || [ -d "$tmp" ] || return 1
    while [ "$left" -gt 0 ]; do
        sleep "${YUDI_BT_CHECK:-3}"
        if [ -d /sys/module/xnu ]; then seen=1; elif [ "$seen" = 1 ]; then return 0; fi
        [ ! -e "$tmp/stopped" ] && [ -d "$tmp" ] || return 0
        if native; then parts=radio; else parts='radio dbus bluetoothd'; fi
        lost=
        for name in $parts; do alive "$name" || lost="$lost $name"; done
        [ -n "$lost" ] || continue
        for name in $lost; do echo "YUDI_BT_LOST $name"; done
        left=$((left-1))
        for name in radio bluetoothd; do tail -n 20 "$tmp/$name.log" 2>/dev/null; done
        stop
        sleep "${YUDI_BT_CHECK:-3}"
        if (start); then echo "YUDI_BT_RESTARTED left=$left"; else echo "YUDI_BT_RESTART_FAILED left=$left"; fi
    done
    echo "蓝牙：不再自动重启" >&2
    return 1
}
status() {
    if native; then
        ready && alive radio || { echo "蓝牙：没有运行"; return 1; }
        grep '^YUDI_' "$tmp/radio.log" | tail -n 4
        echo "蓝牙：由 macOS 控制"
        return 0
    fi
    if ! alive bluetoothd; then echo "蓝牙：未运行"; return 1; fi
    grep '^YUDI_BT_READY' "$tmp/radio.log"
    ld bluetoothctl devices Paired
    echo "已连接："
    ld bluetoothctl devices Connected
}
# Only a previously paired, trusted pen. No pairing agent, trust changes
# or looping scans. A magnetic edge can trigger one attempt. The user can wake the pen during discovery.
pen_info() {
    info=$(ld bluetoothctl info "$pen" 2>/dev/null) || return 1
    echo "$info" | grep -Eq '^[[:space:]]*Name: (Xiaomi )?Focus Pen( Pro)?$' &&
        echo "$info" | grep -Eq '^[[:space:]]*Paired: yes$' &&
        echo "$info" | grep -Eq '^[[:space:]]*Trusted: yes$' &&
        echo "$info" | grep -Eq '^[[:space:]]*Blocked: no$' &&
        echo "$info" | grep -qi '00001812-0000-1000-8000-00805f9b34fb'
}
pen_link() { echo "$info" | grep -Eq '^[[:space:]]*Connected: yes$'; }
pen_input() {
    for f in /sys/class/hidraw/hidraw*/device/uevent; do
        grep -Eqi '^HID_ID=0005:00000022:0000(4D80|5081)$' "$f" 2>/dev/null && return 0
    done
    return 1
}
reconnect_pen() {
    alive bluetoothd && alive radio || die "蓝牙未启动"
    target=
    for pen in $(ld bluetoothctl devices Paired | awk '$1=="Device"{print $2}'); do
        echo "$pen" | grep -Eqi '^([0-9a-f]{2}:){5}[0-9a-f]{2}$' || continue
        pen_info || continue
        [ -z "$target" ] || die "有多支已配对的焦点笔，请单独选择"
        target=$pen
    done
    [ -n "$target" ] || die "未找到已配对、受信任且启用的焦点笔"
    pen=$target
    pen_info || die "焦点笔状态已变"
    if ! pen_link; then
        echo 'YUDI_PEN_RECONNECT stage=scan'
        ld bluetoothctl --timeout 10 scan le >/dev/null 2>&1
        pen_info || die "扫描后焦点笔状态已变"
        if ! pen_link; then
            echo 'YUDI_PEN_RECONNECT stage=connect'
            ld bluetoothctl --timeout 12 connect "$pen" >/dev/null 2>&1
        fi
    fi
    pen_info && pen_link || die "焦点笔未连接，请取下并唤醒笔"
    wait_for 5 pen_input || die "焦点笔已连接，未出现匹配的 HID 节点"
    pen_info && pen_link || die "焦点笔连接已断开"
    echo 'YUDI_PEN_RECONNECT stage=hid'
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
    start|status|run|keep) "$1" ;;
    stop) [ ! -d "$tmp" ] || : > "$tmp/stopped"; stop ;;
    reconnect-pen) reconnect_pen ;;
    pair) shift; pair "$@" ;;
    native)
        case "${2:-}" in
            on) : > "$home/native"; echo "下次启动 macOS 起，由 macOS 自己的蓝牙控制" ;;
            off) rm -f "$home/native"; echo "下次启动 macOS 起，由橙狐控制，沿用安卓的配对" ;;
            *) if native; then echo "macOS"; else echo "橙狐"; fi ;;
        esac ;;
    *) echo "用法：sh yudi-bt.sh start | stop | status | run | keep | reconnect-pen | pair [地址] | native [on|off]" >&2; exit 2 ;;
esac
