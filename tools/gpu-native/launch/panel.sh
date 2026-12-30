#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Collect both KMS scanout slots. Flip log entries may be sampled, so do
# not infer which of the two was visible without bracketing the operation.
set -eu
umask 077
sample=$1
p=$(cat /tmp/yudi-recovery-live/native.pid)
case "$p" in ''|*[!0-9]*) exit 2 ;; esac
root=/data/adb/yudi-native
revision=$(sed -n 's/^revision=//p' "$root/active.conf")
exe=$root/releases/$revision/rec/yudi-native-display
test "$(readlink -f "/proc/$p/exe")" = "$exe"
reader=$(dirname "$0")/panel-reader
log=$(readlink "/proc/$p/fd/1")
test "$log" = "$2.native.log"
tail -n 3 "$log" > "$sample/panel-before.log"
count=0
for info in /proc/"$p"/fdinfo/*; do
    grep -Eq '^size:[[:space:]]+21430272$' "$info" 2>/dev/null || continue
    grep -Eq '^exp_name:[[:space:]]+system$' "$info" || continue
    test "$(readlink -f "/proc/$p/exe")" = "$exe"
    fd=${info##*/}
    timeout 3 "$reader" "$p" "$fd" > "$sample/panel-$fd.rgbx.part"
    test "$(stat -c %s "$sample/panel-$fd.rgbx.part")" = 21430272
    mv "$sample/panel-$fd.rgbx.part" "$sample/panel-$fd.rgbx"
    count=$((count+1))
done
tail -n 3 "$log" > "$sample/panel-after.log"
test "$count" = 2 && test "$(readlink -f "/proc/$p/exe")" = "$exe"
