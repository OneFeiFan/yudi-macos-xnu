#!/system/bin/sh
# Run each stage independently. No simulated unlock, no automatic promotion.
set -eu
umask 077
t=/data/local/tmp/yudi-combo-ring-@TAG@
q=$t/diag
root=/data/local/tmp/xnu-native-e2e-test
reader=@READER@
case "$1" in
bind)
    test "$(id -u)" = 0 && test "$(getprop ro.product.device)" = yudi || exit 91
    (cd "$q" && sha256sum -c manifest >/dev/null)
    b=@DISK@.yudi/visible-ab/@SESSION@
    sh @RELEASE@/start.sh --check
    test ! -e "$root/first-fault/combo-ring-@TAG@"
    test -x "$reader" || { echo "missing $reader"; exit 92; }
    for f in host.pid bridge.pid insmod.pid host.log bridge.log frames.csv boot-id; do
        test -s "$b.$f" || { echo "missing $b.$f"; exit 92; }
    done
    grep -q 'multi-session endpoint ready' "$b.host.log" || exit 93
    grep -q 'presented=[1-9]' "$b.bridge.log" || exit 93
    for item in host:host.pid bridge:bridge.pid boot:boot-id; do
        file=$t/pre-${item%:*}
        if test -e "$file"; then cmp "$b.${item#*:}" "$file"; else cp "$b.${item#*:}" "$file"; fi
    done
    ;;
esac
. "$q/session.sh"
send() { sh "$q/collect-gpu-guest-incident.sh" console-send "$run"; }
guard() {
    test ! -e "$out/guest-fault" && test ! -e "$out/incident" && test ! -e "$out/finished" &&
    kill -0 "$(cat "$t/dmesg.pid")" && kill -0 "$(cat "$t/usage.pid")" || exit 42
}
case "$1" in
bind)
    grep -Fq ' @RELEASE@/lib/libxnu_m2v.so' "/proc/$hp/maps"
    test "$(sha256sum "$ringbin" | cut -d' ' -f1)" = "@HOST@"
    lib=@RELEASE@/lib/libxnu_m2v.so
    test "$(sha256sum "$lib" | cut -d' ' -f1)" = "@LIB@"
    test "$(sha256sum @RELEASE@/bin/display-bridge | cut -d' ' -f1)" = "@BRIDGE@"
    grep -Fq ' @RELEASE@/bin/display-bridge' "/proc/$bp/maps"
    sha256sum @RELEASE@/bin/display-bridge >"$t/loaded-bridge.sha256"
    ko=@RELEASE@/modules/xnu.ko
    test "$(sha256sum "$ko" | cut -d' ' -f1)" = "@MODULE@"
    ip=$(cat "$b.insmod.pid")
    case "$ip" in ''|0*|*[!0-9]*) exit 93;; esac
    tr '\000' '\n' <"/proc/$ip/cmdline" | grep -Fxq "$ko"
    printf 'insmod_pid=%s path=%s\n' "$ip" "$ko" >"$t/module-identity.log"
    sha256sum "$ko" >"$t/module.sha256"
    sha256sum "$ringbin" "$lib" > "$t/loaded-host.sha256"
    stat -c %s "$b.host.log" >"$t/host-start.bytes"
    echo "bound $s host=$hp bridge=$bp"
    ;;
arm)
    test ! -e "$out"
    sh "$q/arm-gpu-diagnostics.sh" "$run" "$s" 1800 > "$t/arm.log" 2>&1 || { cat "$t/arm.log"; exit 94; }
    cat "$t/arm.log" "$out/probes.log"
    grep -E 'anchor guest_epoch_s=|stream_ready source=' "$out/guest-events.log"
    sh "$cap" pixels "$run" preflight
    preflight
    head -1 "$out/pixel-preflight/before.csv"
    tail -1 "$out/pixel-preflight/after.csv"
    ;;
prepare)
    preflight
    test ! -e "$t/dmesg.pid"
    dumpsys SurfaceFlinger --list | grep -F 'SurfaceView' | grep -F "$c/" | grep -v '!handle' | head -1 > "$t/layer.name"
    test -s "$t/layer.name" || exit 95
    nohup setsid timeout 1900 dmesg -w > "$t/host-during.log" 2>&1 </dev/null & echo $! > "$t/dmesg.pid"
    nohup setsid sh "$q/usage.sh" > "$t/usage.err" 2>&1 </dev/null & echo $! > "$t/usage.pid"
    sleep 2
    guard
    grep -q '^[0-9]' "$t/usage.log" && test -s "$t/fd.log" || exit 95
    send < "$q/guest-prepare.sh"
    for step in $(seq 1 45);do
        guard
        if grep -qF "darwin console: YUDI_RUN_READY_$run" "$t/host-during.log"; then
            echo "guest preparation receipt $run"; exit 0
        fi
        grep -F 'darwin console: YUDI_PREP_MISSING' "$t/host-during.log" && exit 95
        sleep 1
    done
    echo 'no guest fixture receipt';exit 95
    ;;
finder)
    guard; sh "$q/finder.sh"
    ;;
240|90)
    guard; sh "$q/start-page.sh" "$1"
    ;;
status)
    guard; cat "$out/phase";tail -1 "$t/usage.log"; tail -1 "$t/fd.log"; tail -1 "$b.frames.csv"
    grep -aE 'darwin console: (YD_MET |YUDI_COMBO_PLAYBACK |WIN_)' "$t/host-during.log" |tail -6
    ;;
phase)
    guard; sh "$cap" phase "$run" "$2" "$3"
    ;;
fault)
    sh "$cap" guest-fault "$run" "$2"
    ;;
stop)
    sh "$cap" stop "$run"
    ;;
*) echo "usage: setup.sh bind|arm|prepare|finder|240|90|status|phase NAME active/idle|fault REASON|stop";exit 2;;
esac
