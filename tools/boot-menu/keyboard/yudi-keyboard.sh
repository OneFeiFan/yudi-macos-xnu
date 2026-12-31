#!/system/bin/sh
# SPDX-License-Identifier: MIT
# The keyboard cover on its contacts. The stock driver is also what powers it:
# it switches the keyboard's controller on, lets the tablet charge the keyboard
# (always on a charger, otherwise from 20 % of the tablet's own battery up) and
# registers keys, touchpad and mouse. Nothing of Android has to run for that.
# The module comes from the recovery or from this tablet's own vendor_dlkm.
set -u
umask 077
root=${YUDI_KEYBOARD_ROOT:-}
name=nanosic_driver
stock=d87f6340ba21873e723ddabe7a8ef198c53d6eb8d4e61a735c13a34c3d3396db # OS3.0.6.0
tmp=$root/tmp/yudi-keyboard

die() { echo "键盘：$*" >&2; exit 1; }
loaded() { [ -d "$root/sys/module/$name" ]; }
device() {
    for d in "$root"/sys/bus/i2c/devices/*-004c; do
        if [ -e "$d/driver" ] && [ -r "$d/_version176x" ]; then echo "$d"; return 0; fi
    done
    return 1
}
# "Connected=[1] Power=[1] POGOPIN=[...] ...", from the driver
report() {
    d=$(device) || return 1
    s=$(head -n 1 "$d/_version176x" 2>/dev/null) || s=
    c=${s#*Connected=\[}; c=${c%%\]*}; p=${s#*Power=\[}; p=${p%%\]*}
    case "$c$p" in [01][01]) ;; *) c=unknown; p=unknown ;; esac
    echo "YUDI_KEYBOARD_READY connected=$c power=$p"
    case "$c" in
        1) echo "键盘：已接上触点" ;;
        0) echo "键盘：驱动已就绪，等待接上触点" ;;
    esac
}
from_vendor() {
    slot=$(getprop ro.boot.slot_suffix)
    case "$slot" in _a|_b) ;; *) return 1 ;; esac
    part=$root/dev/block/mapper/vendor_dlkm$slot
    [ -e "$part" ] || return 1
    mkdir -p "$tmp/mnt"
    for type in erofs ext4; do
        mount -r -t "$type" "$part" "$tmp/mnt" 2>/dev/null || continue
        cp "$tmp/mnt/lib/modules/$name.ko" "$tmp/$name.ko"
        code=$?
        umount "$tmp/mnt"
        return "$code"
    done
    return 1
}
start() {
    if ! loaded; then
        for m in qti_battery_charger_main panel_event_notifier; do
            [ -d "$root/sys/module/$m" ] || die "缺少 $m，恢复环境不完整"
        done
        rm -rf "$tmp"
        mkdir -m 700 "$tmp" || die "不能建立临时目录"
        source=
        for f in "$root/lib/modules/$name.ko" "$root/vendor/lib/modules/$name.ko" "$root/vendor_dlkm/lib/modules/$name.ko"; do
            if [ -s "$f" ]; then source=$f; cp "$f" "$tmp/$name.ko"; break; fi
        done
        if [ -z "$source" ]; then
            from_vendor || die "没有找到 $name.ko"
            source=vendor_dlkm
        fi
        sum=$(sha256sum "$tmp/$name.ko"); sum=${sum%% *}
        # Another release of the system brings another build. The kernel still
        # checks the version of every symbol and refuses one that does not fit.
        if [ "$sum" = "$stock" ]; then known=1; else known=0; fi
        echo "YUDI_KEYBOARD_MODULE source=$source sha256=$sum known=$known"
        insmod "$tmp/$name.ko" || die "内核拒绝了驱动"
        rm -f "$tmp/$name.ko"
    fi
    i=0
    until device > /dev/null; do
        i=$((i+1))
        [ "$i" -le 25 ] || { dmesg | grep '\[nanodev\]' | tail -n 8 >&2; die "驱动没有找到键盘控制器"; }
        sleep 0.2
    done
    sleep 1 # the first answer about the contacts
    report
}
[ -n "$root" ] || [ "$(id -u)" = 0 ] || die "需要 root"
[ "$(getprop ro.product.device)" = yudi ] || die "只支持 yudi"
case "${1:-}" in
    start) start ;;
    status) loaded && report || { echo "键盘：驱动未加载"; exit 1; } ;;
    *) echo "用法：sh yudi-keyboard.sh start | status" >&2; exit 2 ;;
esac
