#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Helpers for standalone macOS from a decrypted yudi OrangeFox. The recovery
# calls "prep" by itself before a start. ram and disk change the selected
# launcher and say so, everything else is gone after a reboot.
set -eu
umask 077
here=$(cd "$(dirname "$0")" && pwd -P)
self=$here/yudi.sh
host=$here/yudi-host
tmp=/tmp/yudi-tools
base=/data/adb/yudi-macos
sh=/system/bin/sh

die() { echo "失败：$*" >&2; exit 1; }
offline() { [ ! -d /sys/module/xnu ] || die "macOS 正在运行，请先关机"; }
guard() {
    [ "$(id -u)" = 0 ] || die "需要 root"
    [ "$(getprop ro.product.device)" = yudi ] || die "只支持 yudi"
    # Android has no such service. "stopped": macOS runs without the menu.
    case "$(getprop init.svc.recovery)" in running|stopped) ;; *) die "请在橙狐里运行" ;; esac
    case "$here" in /data/adb/*) ;; *) die "请先把整个目录放到 /data/adb/yudi-tools" ;; esac
    [ -s "$host" ] || die "目录不完整，请重新推送"
    chmod 700 "$here" "$self" "$host"
    [ -d "$tmp" ] || mkdir -m 700 "$tmp"
    [ ! -L "$tmp" ] && [ "$(stat -c '%u:%g:%a' "$tmp")" = 0:0:700 ] || die "$tmp 权限异常"
}

# ---- memory ------------------------------------------------------------------
# The launcher sizes macOS from MemFree alone. Page cache left by OrangeFox is
# clean and can be dropped, but the budget does not count it as free.
meminfo() {
    while read -r key value _; do
        if [ "$key" = "$1:" ]; then echo "$value"; return 0; fi
    done < /proc/meminfo
    return 1
}
mem() {
    offline
    before=$(meminfo MemFree)
    sync
    echo 3 > /proc/sys/vm/drop_caches
    echo 1 > /proc/sys/vm/compact_memory
    after=$(meminfo MemFree)
    echo "内存：空闲 $((before/1024)) MB → $((after/1024)) MB"
}

# ---- speed -------------------------------------------------------------------
# Android runs the vendor's post_boot script after every start and OrangeFox
# does not. Without it the CPU governor, L3, LLCC and DDR scaling stay at kernel
# defaults. Run the tablet's own copy, then correct it for pinned vCPU threads.
put() { [ -w "$1" ] && echo "$2" > "$1" 2>/dev/null; }
keep() { # the first value seen in this boot
    if [ -r "$1" ] && ! grep -Fq "$1 " "$tmp/perf.stock" 2>/dev/null; then echo "$1 $(cat "$1")" >> "$tmp/perf.stock"; fi
}
stock() { sed -n "s#^$1 ##p" "$tmp/perf.stock"; }
tune() { keep "$1"; put "$1" "$2" || missed="$missed ${1##*/}"; }
vendor_tuning() {
    if [ -f "$tmp/perf.vendor" ]; then return 0; fi
    slot=$(getprop ro.boot.slot_suffix)
    case "$slot" in _a|_b) ;; *) return 1 ;; esac
    [ "$(cat /sys/devices/soc0/chip_family 2>/dev/null)" = 0x82 ] || return 1
    orig=$(readlink /proc/self/ns/mnt)
    export orig slot sh
    # Only the chip's own file. Its caller also sets up zram, which the
    # launcher refuses. A private mount namespace leaves nothing mounted.
    unshare -m "$sh" -eu <<'MOUNT' > "$tmp/perf.log" 2>&1 || return 1
[ -n "$orig" ] && [ "$orig" != "$(readlink /proc/self/ns/mnt)" ]
mount -o rprivate -t none none /
d=$(mktemp -d /tmp/yudi-tools/vendor.XXXXXX)
trap 'umount "$d" 2>/dev/null || :; rmdir "$d"' EXIT
mount -r -t erofs -o nodev,nosuid "/dev/block/mapper/vendor$slot" "$d"
script=$d/bin/init.kernel.post_boot-cape.sh
[ -f "$script" ] && [ ! -L "$script" ]
"$sh" +eu "$script"
MOUNT
    : > "$tmp/perf.vendor"
}
# Lowest GPU level that still reaches the wanted clock. Level 0 is the fastest.
gpu_level() {
    n=0; pick=0
    for mhz in $(cat "$1/freq_table_mhz"); do
        if [ "$mhz" -ge "$2" ]; then pick=$n; fi
        n=$((n+1))
    done
    echo "$pick"
}
perf() {
    cpu=/sys/devices/system/cpu; gpu=/sys/class/kgsl/kgsl-3d0; missed=
    case "${1:-}" in
        stock)
            if [ -f "$tmp/perf.stock" ]; then
                while read -r node value; do put "$node" "$value" || :; done < "$tmp/perf.stock"
                rm -f "$tmp/perf.stock"
            fi
            rm -f "$tmp/perf"
            echo "性能：已还原。厂商调度参数在重启前保留"; return 0 ;;
        balanced) little=0 big=0 clock=0 ;;
        fast) little=1113600 big=1209600 clock=400 ;;
        *) die "用法：yudi.sh perf fast|balanced|stock" ;;
    esac
    for p in "$cpu"/cpufreq/policy*; do keep "$p/scaling_min_freq"; keep "$p/scaling_governor"; done
    from=厂商参数
    vendor_tuning || from=内置参数
    for p in "$cpu"/cpufreq/policy*; do
        [ -d "$p" ] || continue
        if grep -qw walt "$p/scaling_available_governors" 2>/dev/null; then tune "$p/scaling_governor" walt; fi
        case "$p" in *policy0) floor=$little ;; *) floor=$big ;; esac
        low=$(stock "$p/scaling_min_freq")
        # Round up to a clock this cluster really has.
        if [ "$floor" != 0 ]; then
            for f in $(cat "$p/scaling_available_frequencies" 2>/dev/null); do
                if [ "$f" -ge "$floor" ]; then low=$f; break; fi
            done
        fi
        tune "$p/scaling_min_freq" "$low"
    done
    # XNU pins one thread to every core. Parking a core would stall that vCPU.
    for c in "$cpu"/cpu*/core_ctl/enable; do if [ -e "$c" ]; then tune "$c" 0; fi; done
    if [ -r "$gpu/freq_table_mhz" ]; then
        keep "$gpu/min_pwrlevel"
        if [ "$clock" = 0 ]; then level=$(stock "$gpu/min_pwrlevel"); else level=$(gpu_level "$gpu" "$clock"); fi
        tune "$gpu/min_pwrlevel" "$level"
        tune "$gpu/idle_timer" 80
    fi
    echo "$1" > "$tmp/perf"
    echo "性能：$1，已应用（$from）${missed:+，未生效：$missed}"
}

# ---- size and memory of macOS ------------------------------------------------
# Both live in a digest-bound release. Derive a sibling and let the shipped
# selector decide: it reruns every launcher check and keeps the old release.
launcher() { sed -n 's/^launcher_sha256=//p' "$1" 2>/dev/null; }
# Every selection remembers the one before it. Going back step by step also
# retires those records. A step for another disk size cannot be taken: then
# select the target itself, which works as long as it has no record of its own.
behind() {
    c=$2; n=0
    while [ "$n" -lt 40 ]; do
        c=$(launcher "$base/selection-kit-$(printf %.16s "$c")/before.conf")
        [ -n "$c" ] || return 1
        if [ "$c" = "$1" ]; then return 0; fi
        n=$((n+1))
    done
    return 1
}
use() {
    while :; do
        now=$(launcher "$base/active.conf")
        if [ "$1" = "$now" ]; then break; fi
        if behind "$1" "$now" && "$sh" /system/bin/yudi-select.sh restore "$now" 2>/dev/null; then continue; fi
        "$sh" /system/bin/yudi-select.sh select "$1" || return 1
    done
    prune
}
# Prints the launcher of a derived release and notes the ones made here.
derive() {
    ls "$base/releases" > "$tmp/before"
    next=$("$host" rekit --base "$base" "$@") || return 1
    rev=kit-$(printf %.16s "$next")
    grep -qx "$rev" "$tmp/before" || echo "$rev" >> "$here/derived"
    echo "$next"
}
# Each derived release is a full copy. Delete those that neither the current
# selection nor its history needs, and never one that came with a kit.
prune() {
    [ -s "$here/derived" ] || return 0
    sort -u "$here/derived" > "$tmp/derived"
    : > "$here/derived"
    while read -r rev; do
        case "$rev" in kit-????????????????) ;; *) continue ;; esac
        if grep -qs "^revision=$rev\$" "$base/active.conf" "$base"/selection-*/before.conf; then
            echo "$rev" >> "$here/derived"
        elif [ -d "$base/releases/$rev" ] && [ ! -L "$base/releases/$rev" ]; then
            rm -rf "$base/releases/$rev"
        fi
    done < "$tmp/derived"
}
ram() {
    if [ -z "${1:-}" ]; then "$host" advice "$here"; return 0; fi
    offline
    case "$1" in auto|default) ;; *) die "用法：yudi.sh ram [auto|default]" ;; esac
    next=$(derive --memory "$1") || die "没有改动"
    use "$next" || { prune; die "启动器没有接受新设置，仍使用原来的"; }
    echo "$1" > "$here/ram"
    "$host" settle "$here"
    "$host" advice "$here"
}
disk() {
    offline
    now=$(sed -n 's/^revision=//p' "$base/active.conf")
    image=$(cat "$base/releases/$now/WORK-DISK")
    [ -f "$image" ] && [ "$(readlink -f "$image")" = "$image" ] || die "找不到系统磁盘"
    case "${1:-}" in
        plan) "$host" disk plan --disk "$image" ;;
        grow)
            case "${2:-}" in ''|*[!0-9]*|????*) die "用法：yudi.sh disk grow 增加的GB数" ;; esac
            "$host" disk grow --disk "$image" --add-gib "$2" || die "磁盘没有改动"
            if next=$(derive --disk "$image") && use "$next"; then
                echo "启动 macOS 后，在终端执行：sudo diskutil apfs resizeContainer disk0s2 0"
            else
                "$host" disk rollback --disk "$image" || die "请不要启动 macOS，把 yudi.sh report 的结果发给开发者"
                prune
                die "启动器没有接受新磁盘，已恢复原来的大小"
            fi ;;
        rollback)
            "$host" disk rollback --disk "$image" || die "磁盘没有改动"
            next=$(derive --disk "$image") && use "$next" ||
                die "磁盘已恢复，但启动器没有切换。请在橙狐里恢复上一启动项" ;;
        *) die "用法：yudi.sh disk plan | grow GB | rollback" ;;
    esac
}

# Served by "watch" while macOS runs.
share() {
    case "${1:-}" in
        on) rm -f "$here/share.off" ;;
        off) : > "$here/share.off" ;;
        '') ;;
        *) die "用法：yudi.sh share [on|off]" ;;
    esac
    if [ -e "$here/share.off" ]; then echo "共享文件夹：关闭"; else echo "共享文件夹：开启，对应内部存储的 macOS 文件夹"; fi
    if [ -n "${1:-}" ]; then echo "下次启动 macOS 生效"; fi
}
report() {
    out=$here/report.txt
    "$host" report "$here" > "$out"
    echo "已写入 $out"
    echo "取出：adb pull $out"
}
status() {
    echo "空闲内存：$(( $(meminfo MemFree)/1024 )) MB"
    echo "性能：$(cat "$tmp/perf" 2>/dev/null || echo 未调整)"
    "$host" advice "$here"
}
# One step failing must not cost the others, or the start itself.
prep() {
    offline
    "$sh" "$self" perf "$(cat "$here/perf" 2>/dev/null || echo fast)" || :
    # Finish the record of a use that crashed before the launcher asks for memory.
    "$host" settle "$here" || :
    # Notes the lowest memory of this use. Ends with macOS.
    setsid "$host" watch "$here" > "$tmp/watch.log" 2>&1 </dev/null &
    "$sh" "$self" mem || :
}

guard
case "${1:-}" in
    prep|mem|status|report) "$1" ;;
    perf) shift; perf "$@"; echo "$1" > "$here/perf" ;; # also what prep applies from now on
    ram|disk|share) run=$1; shift; "$run" "$@" ;;
    *) echo "用法：sh yudi.sh prep | status | report | mem | perf fast|balanced|stock | ram [auto|default] | disk plan|grow GB|rollback | share [on|off]" >&2; exit 2 ;;
esac
