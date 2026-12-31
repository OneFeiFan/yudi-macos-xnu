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
        [ -e "$d/driver" ] || continue
        if [ -r "$d/_version176x" ] || [ "$(cat "$d/name" 2>/dev/null)" = 803 ]; then echo "$d"; return 0; fi
    done
    return 1
}
# The 803 on yudi binds on I2C but publishes its status on the class
# device. Only a powered, connected cover has a POGOPIN field.
report() {
    d=$(device) || return 1
    c=unknown p=unknown pogo=unknown
    for f in "$root/sys/class/nanodev/nanodev0/_version176x" "$d/_version176x"; do
        [ -r "$f" ] || continue
        s=$(head -n 1 "$f" 2>/dev/null) || continue
        case "$s" in Connected=\[[01]\]\ Power=\[[01]\]*) ;; *) continue ;; esac
        c=${s#Connected=\[}; c=${c%%\]*}
        p=${s#*Power=\[}; p=${p%%\]*}
        case " $s " in
            *' POGOPIN=[ERROR] '*) pogo=ERROR ;;
            *' POGOPIN=[OK] '*) pogo=OK ;;
        esac
        break
    done
    echo "YUDI_KEYBOARD_READY connected=$c power=$p pogo=$pogo"
    case "$c$p:$pogo" in
        11:OK)
            case "$s" in
                *'versionKeyboard=[null]'*) echo "键盘：触点暂报正常，键盘版本未返回" ;;
                *) echo "键盘：控制器已缓存键盘版本，连接以 A2 回报为准" ;;
            esac ;;
        11:ERROR) echo "键盘：已连接并供电，但驱动报告触点异常" ;;
        10:*) echo "键盘：已连接，尚未供电" ;;
        0?:*) echo "键盘：驱动已就绪，等待接上触点" ;;
        *) echo "键盘：驱动已就绪，触点状态未确认" ;;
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
    # The driver puts itself off until the panel is there, and says so in the
    # kernel log. On the tablet that took longer than 5 s, in the background.
    i=0
    until device > /dev/null; do
        i=$((i+1))
        [ "$i" -le 300 ] || { dmesg | grep '\[nanodev\]' | tail -n 8 >&2; die "驱动没有找到键盘控制器"; }
        sleep 0.2
    done
    sleep 1 # the first answer about the contacts
    report
}
[ -n "$root" ] || [ "$(id -u)" = 0 ] || die "需要 root"
[ "$(getprop ro.product.device)" = yudi ] || die "只支持 yudi"
case "${1:-}" in
    start|probe|cycle)
        start || exit 1
        mode=session
        if [ "$1" != start ]; then
            [ ! -e /tmp/yudi-recovery-live/display.sock ] || die "桌面正在运行，请查看键盘日志"
            [ ! -e /sys/module/xnu ] || die "请先结束桌面"
            mode=$1
        elif [ -z "${YUDI_RECOVERY_SOCKET:-}" ]; then
            exit 0
        fi
        # Limit control writes to the vendor ABI whose packet layout we checked.
        note=$root/sys/module/$name/notes/.note.gnu.build-id
        expected=662d0df43ca682e5b480d40714d4be8694d5391a89f9ba5d01ddcc789d60cfab
        sig=$(sha256sum "$note" 2>/dev/null)
        [ "${sig%% *}" = "$expected" ] || die "驱动版本未确认，保留原输入节点，跳过控制命令"
        [ -z "$root" ] || die "模拟目录禁止访问设备"
        exec "$(dirname "$0")/yudi-cover" "$mode" ;;
    status)
        loaded || die "驱动未加载"
        report || die "驱动已加载，尚未找到键盘控制器" ;;
    *) echo "用法：sh yudi-keyboard.sh start | status | probe | cycle" >&2; exit 2 ;;
esac
