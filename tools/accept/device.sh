#!/system/bin/sh
# SPDX-License-Identifier: MIT
# What one macOS session on the tablet says about itself. Run over adb as root
# while macOS is up, or after it with the disk as argument. Only reads.
#   sh device.sh [/path/to/work.img]
# PASS and FAIL come from the logs. LOOK needs a person, NONE was not tried.
set -u
root=${YUDI_ACCEPT_ROOT:-}
disk=${1:-$(cat "$root/sys/module/xnu/parameters/disk" 2>/dev/null)}
[ -n "$disk" ] || { echo "macOS 未运行，请给出工作盘路径" >&2; exit 2; }
logs=$root$disk.yudi/visible-ab
native=$(ls -t "$logs"/zero-diag-recovery-*.native.log 2>/dev/null | head -n 1)
[ -n "$native" ] || { echo "没有找到会话日志：$logs" >&2; exit 2; }
b=${native%.native.log}
k=$b.kernel.log
fails=0
say() { printf '%-4s %-4s %s\n' "$1" "$2" "$3"; [ "$2" != FAIL ] || fails=$((fails+1)); }
n() { c=$(grep -c "$1" "$2" 2>/dev/null); echo "${c:-0}"; }
last() { grep "$1" "$2" 2>/dev/null | tail -n 1; }
echo "YUDI_ACCEPT session=${b##*/}"
# Without it nothing below could tell a good session from a lost one.
if [ ! -s "$k" ]; then say D0 FAIL "没有内核日志，无法判定"; echo "YUDI_ACCEPT_DEVICE FAIL=1"; exit 1; fi

# D1: display
if grep -q '^YUDI_PANEL_KMS_ACTIVE ' "$native"; then
    # The bridge may fail before the next KMS commit. Keep the first error.
    bad=$(grep -E '^YUDI_PANEL_KMS_ERROR|^YUDI_PANEL_NEXT: |^YUDI_NATIVE_EXIT status=-?[1-9][0-9]*([[:space:]]|$)' "$native" | head -n 1)
    if [ -z "$bad" ]; then say D1 PASS "面板已启动，最近翻转采样 $(last '^YUDI_PANEL_FLIP ' "$native" | sed 's/.*\(flips=[0-9]*\).*/\1/')"
    else say D1 FAIL "显示故障：$bad"; fi
else say D1 FAIL "面板没有启动"; fi
# D2: what used to end the display
slow=$(n '^YUDI_PANEL_SLOW ' "$native") unfinished=$(n '^YUDI_PANEL_UNFINISHED ' "$native") stale=$(n '^YUDI_PANEL_STALE ' "$native")
if [ "$((slow+unfinished+stale))" = 0 ]; then say D2 NONE "未发现围栏延迟或取帧重试记录"
else
    flips=$(grep -n '^YUDI_PANEL_\(FLIP\|SLOW\|UNFINISHED\|STALE\) ' "$native" | tail -n 1)
    case "$flips" in
        *YUDI_PANEL_FLIP*) say D2 PASS "GPU 变慢后继续显示 slow=$slow unfinished=$unfinished stale=$stale" ;;
        *) say D2 LOOK "slow=$slow unfinished=$unfinished stale=$stale，其后没有翻转记录，请看屏幕" ;;
    esac
fi
# D2a: a running display process can still be stuck on the previous front.
# The native log samples flips. Use the per-flip CSV for the actual serial.
check=$(awk '
    /YUDI_PANEL_HASH .*action=(review|discard|fail)/ {
        for(i=1;i<=NF;i++) if($i ~ /^serial=/) serial=substr($i,8)
        abandoned=0
    }
    serial && /YUDI_SCANOUT_RETRY .*outcome=abandoned/ {abandoned++}
    END {if(serial) print serial, abandoned+0}
' "$k")
if [ -n "$check" ]; then
    seq=${check% *}
    lost=${check#* }
    front=$(tail -n 2 "$b.frames.csv" 2>/dev/null | awk -F, 'NF>=13 && $2~/^[0-9]+$/ {n=$2} END {print n}')
    if [ -n "$front" ] && awk -v f="$front" -v s="$seq" 'BEGIN {exit ((f-s+4294967296)%4294967296 >= 2147483648)}'; then
        say D2a PASS "校验异常后已继续翻转，候选帧 $seq，最新帧 $front"
    elif [ -n "$front" ] && [ "$lost" -ge 5 ]; then
        say D2a FAIL "候选帧 $seq 校验异常，之后放弃 $lost 次，仍停在 $front"
    else
        say D2a LOOK "候选帧 $seq 校验异常，尚未确认后续翻转"
    fi
fi
# D3: sleep and wake
asleep=$(n 'linux64: system sleep' "$k") woke=$(n 'linux64: system wake' "$k") dark=$(n '^YUDI_PANEL_SLEEP ' "$native") lit=$(n '^YUDI_PANEL_WAKE ' "$native")
if [ "$asleep" = 0 ]; then say D3 NONE "没有系统睡眠（熄屏 $dark 次，亮屏 $lit 次）"
elif [ "$asleep" = "$woke" ] && [ "$dark" = "$lit" ]; then say D3 PASS "睡眠 $asleep 次都已唤醒，熄屏 $dark 次都已亮屏"
else say D3 LOOK "睡眠 $asleep 唤醒 $woke，熄屏 $dark 亮屏 $lit。若此刻正在睡眠属正常"; fi
late=$(last 'PM notification timeout' "$k" | sed 's/.*PM notification timeout/PM notification timeout/')
[ -z "$late" ] || say D3a LOOK "睡眠被程序拖延：$late"

# D4, D5: battery
if grep -q '^YUDI_POWER percent=' "$b.power.log" 2>/dev/null && grep -q 'XnuInput: battery' "$k"; then
    say D4 PASS "$(last '^YUDI_POWER percent=' "$b.power.log")，共 $(n '^YUDI_POWER percent=' "$b.power.log") 次变化"
else say D4 FAIL "macOS 没有收到电量"; fi
if grep -q '^YUDI_POWER_STOP ' "$b.power.log" 2>/dev/null; then
    if grep -q 'xnu: guest halted, run ended' "$k"; then say D5 PASS "低电量时已正常关机"; else say D5 FAIL "低电量已请求关机，没有正常停机记录"; fi
elif grep -q 'YUDI_POWER_STOP_FAILED' "$b.power.log" 2>/dev/null; then say D5 FAIL "$(last YUDI_POWER_STOP_FAILED "$b.power.log")"
else say D5 NONE "没有触发低电量"; fi

# D6: Wi-Fi. Modes and results only, the driver logs no names.
join=$(last 'YudiWifi: join request ' "$k" | sed 's/.*YudiWifi: //')
secure=$(grep 'YudiWifi: join request ' "$k" 2>/dev/null | grep -v 'upper=0 ' | tail -n 1 | sed 's/.*YudiWifi: //')
if [ -z "$join" ]; then say D6 NONE "没有连接请求到达驱动。若刚才点过 WPA2 网络，这就是故障，请报告"
elif [ -z "$secure" ]; then say D6 NONE "只有开放网络：$join"
else case "$secure" in
    *'rc=0 '*) say D6 LOOK "驱动已接受加密网络：$secure。请确认能打开网页" ;;
    *) say D6 FAIL "驱动拒绝加密网络：$secure" ;;
esac; fi

# D6a: a link that went down by itself, and steps of a change that failed
down=$(n 'YudiWifi: port retired' "$k") step=$(last 'YudiWifi: \(leave\|join abort\|scan abort\) rc=' "$k" | sed 's/.*YudiWifi: //')
if [ "$down" = 0 ]; then [ -z "$join" ] || say D6a PASS "连接没有自行中断"
else say D6a LOOK "连接自行中断 $down 次：$(last 'YudiWifi: port retired' "$k" | sed 's/.*YudiWifi: //')。睡眠唤醒各计一次属正常"; fi
[ -z "$step" ] || say D6b LOOK "切换网络的前一步失败：$step"

# D7: Bluetooth
if grep -q '已启动' "$b.bt.log" 2>/dev/null; then
    lost=$(n '^YUDI_BT_LOST ' "$b.bt.log") back=$(n '^YUDI_BT_RESTARTED ' "$b.bt.log") failed=$(n 'YUDI_BT_RESTART_FAILED\|不再自动重启' "$b.bt.log")
    if [ "$failed" != 0 ]; then say D7 FAIL "蓝牙重启失败 $failed 次"
    elif [ "$lost" = 0 ]; then say D7 PASS "蓝牙已启动，没有异常退出"
    elif [ "$back" != 0 ]; then say D7 PASS "蓝牙异常退出后已恢复 $back 次"
    else say D7 LOOK "蓝牙有进程退出，尚未看到恢复"; fi
else say D7 FAIL "蓝牙没有启动：$(tail -n 1 "$b.bt.log" 2>/dev/null)"; fi
link=$(last '^YUDI_BT_LINK ' "$root/tmp/yudi-bt/radio.log")
case "$link" in
    '') say D7a NONE "没有链路统计" ;;
    *silent=0*broken=0*) say D7a PASS "$link" ;;
    *) say D7a FAIL "$link" ;;
esac

# D8: both kernels. Ignore only the normal libignition boot parameter.
worst=$(grep -E 'XNU panic|Kernel panic|Internal error|Oops|BUG: |Unable to handle|oom-kill|Out of memory|initproc' "$k" 2>/dev/null |
    grep -Ev '^(\[[[:space:]0-9.]+\][[:space:]]+)?(fki: darwin console: )?libignition: [0-9]+:[[:space:]]+initproc[[:space:]]+:[[:space:]]+0x[[:xdigit:]]+[[:space:]]*$' | head -n 1)
if [ -n "$worst" ]; then say D8 FAIL "$worst"; else say D8 PASS "没有内核崩溃或内存耗尽"; fi
gpu=$(n 'YUDI_RENDER_ABANDONED\|kgsl.*fault\|kgsl.*hang' "$k")
if [ "$gpu" = 0 ]; then say D9 PASS "没有 GPU 故障"; else say D9 LOOK "GPU 相关告警 $gpu 条"; fi
solo=$(last '^YUDI_SOLO_READY ' "$b.solo.log")
if [ -n "$solo" ]; then
    kb=${solo##*after_kb=}
    if [ "${kb:-0}" -ge 600000 ] 2>/dev/null; then say D10 PASS "$solo"; else say D10 LOOK "宿主内存偏少：$solo"; fi
else say D10 NONE "没有独占模式记录"; fi
# D11: four small and four big cores, as XNU sees them
if grep -q 'YUDI_AMP E=0-3 P=4-7' "$k"; then
    e=$(n 'processor_init\] processor .* of type 0' "$k") p=$(n 'processor_init\] processor .* of type 1' "$k")
    if [ "$e" = 4 ] && [ "$p" = 4 ]; then say D11 PASS "大小核分组 4+4"; else say D11 FAIL "大小核分组为 $e+$p"; fi
else say D11 NONE "没有启用大小核分组"; fi
# D12: the memory for sound
if grep -q 'XnuShm: 65536 bytes shared' "$k"; then say D12 PASS "声音共享内存已就绪"
elif grep -q 'optional REC audio unavailable' "$k"; then say D12 FAIL "宿主没有分配到声音共享内存"
else say D12 NONE "没有启用声音"; fi
# D13: two taps of a finger wake the panel
if grep -q '^YUDI_TOUCH_WAKE on' "$b.power.log" 2>/dev/null; then say D13 PASS "双击唤醒已打开，唤醒 $(n '^YUDI_KEY_TOUCH wake' "$b.power.log") 次"
elif grep -q '^YUDI_TOUCH_WAKE_UNAVAILABLE' "$b.power.log" 2>/dev/null; then say D13 FAIL "$(grep '^YUDI_TOUCH_WAKE_UNAVAILABLE' "$b.power.log" | head -n 1)"
else say D13 NONE "旧版程序，没有双击唤醒"; fi
# D14: macOS has the Bluetooth controller
if grep -q '^YUDI_BT_READY macos' "$root/tmp/yudi-bt/radio.log" 2>/dev/null; then
    if grep -q 'XnuBluetooth: controller ready' "$k"; then say D14 PASS "蓝牙芯片已交给 macOS"; else say D14 FAIL "macOS 没有接手蓝牙芯片"; fi
else say D14 NONE "蓝牙由橙狐控制"; fi
# D15: the touchpad's fingers go to Apple's driver
if grep -q '^YUDI_TRACKPAD_NATIVE' "$native"; then
    if grep -q 'XnuInput: trackpad started' "$k"; then say D15 PASS "触控板交给 macOS 识别手势"; else say D15 FAIL "macOS 没有建立触控板"; fi
elif grep -q '^YUDI_TRACKPAD_CLASSIC' "$native"; then say D15 NONE "触控板沿用旧手势"
else say D15 NONE "没有发现触控板"; fi
# D16: USB
if grep -q '^YUDI_USB_TAKEN' "$b.usb.log" 2>/dev/null; then
    if grep -q 'XnuUsb: controller started' "$k"; then say D16 PASS "已接给 macOS $(n '^YUDI_USB_TAKEN' "$b.usb.log") 次，最近：$(last '^YUDI_USB_TAKEN' "$b.usb.log" | sed 's/^YUDI_USB_TAKEN //')"; else say D16 FAIL "macOS 没有 USB 控制器"; fi
elif grep -q '^YUDI_USB_READY' "$b.usb.log" 2>/dev/null; then say D16 NONE "没有插过设备"
else say D16 NONE "没有启用 USB"; fi
echo "YUDI_ACCEPT_DEVICE FAIL=$fails"
[ "$fails" = 0 ]
