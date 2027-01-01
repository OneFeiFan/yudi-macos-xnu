#!/system/bin/sh
# SPDX-License-Identifier: MIT
# What the built-in speakers need, as this tablet has it. Only reads: loads no
# module, opens no sound device and sets no control. Run it as root in Android
# while music plays, and once in OrangeFox. The difference is what is missing.
# usage: sh speaker-probe.sh [new output folder]
set -u
umask 077
root=${YUDI_PROBE_ROOT:-}
out=${1:-$root/data/local/tmp/yudi-speaker-$(date +%H%M%S)}
[ ! -e "$out" ] && [ ! -L "$out" ] && mkdir -p "$out/files" || { echo "输出目录已存在或不能建立：$out" >&2; exit 1; }
mnt=
cleanup() { [ -z "$mnt" ] || { umount "$mnt" 2>/dev/null; rmdir "$mnt" 2>/dev/null; }; }
trap cleanup EXIT
trap 'exit 1' HUP INT TERM
report=$out/report.txt
say() { echo "$*" >> "$report"; }
show() { [ -r "$1" ] && { say "== ${1#"$root"}"; head -c 65536 "$1" >> "$report" 2>/dev/null; say; }; }

if [ "$(getprop init.svc.recovery)" = running ] || [ "$(getprop ro.bootmode)" = recovery ]; then where=recovery; else where=android; fi
slot=$(getprop ro.boot.slot_suffix)
say "where=$where build=$(getprop ro.build.version.incremental) kernel=$(uname -r) slot=$slot"

for f in "$root"/proc/asound/cards "$root"/proc/asound/pcm "$root"/proc/asound/devices; do show "$f"; done
playing=0
for d in "$root"/proc/asound/card*/pcm*p/sub*; do
    [ -r "$d/status" ] || continue
    grep -q 'state: RUNNING' "$d/status" || continue
    playing=$((playing+1))
    show "$d/status"; show "$d/hw_params"; show "$d/../info"
done

say "== amplifiers"
for d in "$root"/sys/bus/i2c/devices/* "$root"/sys/bus/spi/devices/*; do
    n=$(cat "$d/name" 2>/dev/null || cat "$d/modalias" 2>/dev/null) || continue
    case "$n" in *cs35*|*aw88*|*tas2*|*tfa98*|*fs1*|*wsa*) ;; *) continue ;; esac
    if [ -e "$d/driver" ]; then driver=$(basename "$(readlink "$d/driver")"); else driver=none; fi
    say "${d##*/} name=$n driver=$driver"
done
say "== remoteproc"
for d in "$root"/sys/class/remoteproc/*; do
    [ -r "$d/state" ] && say "$(cat "$d/name" 2>/dev/null) $(cat "$d/state")"
done
say "== modules"
awk '$1~/snd|cs35|q6|spf|gpr|adsp|audio|swr|wcd|wsa|lpass|machine/{print $1}' "$root/proc/modules" 2>/dev/null | sort >> "$report"

# The routes and amplifier settings of this release. They belong to the vendor:
# keep them private, they are for reading only.
collect() {
    base=$1 from=$2
    for dir in etc etc/audio etc/audio/sku_cape etc/audio/sku_taro etc/acdbdata firmware; do
        [ -d "$base/$dir" ] || continue
        for f in "$base/$dir"/*; do
            [ -f "$f" ] && [ ! -L "$f" ] || continue
            case "${f##*/}" in
                mixer_paths*|audio_platform*|resourcemanager*|card-defs*|usecaseKv*|sound_trigger_mixer*) keep=1 ;;
                cs35*|*.acdb|*.qwsp|*workspaceFile*) keep=0 ;;
                *) continue ;;
            esac
            sum=$(sha256sum "$f"); sum=${sum%% *}
            say "$from/${f#"$base"/} bytes=$(wc -c < "$f" | tr -d ' ') sha256=$sum"
            [ "$keep" = 0 ] || cp "$f" "$out/files/$from-$(echo "${f#"$base"/}" | tr / -)"
        done
    done
}
say "== files"
for part in vendor odm; do
    if [ "$where" = android ]; then collect "$root/$part" "$part"; continue; fi
    case "$slot" in _a|_b) ;; *) say "$part no-slot"; continue ;; esac
    dev=$root/dev/block/mapper/$part$slot
    [ -e "$dev" ] || { say "$part missing"; continue; }
    mnt=$out/mnt
    mkdir -p "$mnt"
    done=0
    for type in erofs ext4; do
        mount -r -t "$type" "$dev" "$mnt" 2>/dev/null || continue
        collect "$mnt" "$part"; done=1
        umount "$mnt"
        break
    done
    [ "$done" = 1 ] || say "$part unreadable"
    rmdir "$mnt"; mnt=
done

mixer=
for t in "$root/vendor/bin/tinymix" "$root/system/bin/tinymix"; do [ -x "$t" ] && { mixer=$t; break; }; done
if [ -n "$mixer" ]; then
    for c in "$root"/proc/asound/card[0-9]*; do
        n=${c##*card}
        "$mixer" -D "$n" > "$out/mixer-$n.txt" 2>/dev/null || "$mixer" -D "$n" contents > "$out/mixer-$n.txt" 2>/dev/null || rm -f "$out/mixer-$n.txt"
    done
fi
echo "YUDI_SPEAKER_PROBE where=$where playing=$playing mixer=$([ -n "$mixer" ] && echo 1 || echo 0) out=$out"
[ "$where" != android ] || [ "$playing" -gt 0 ] || echo "提示：没有正在播放的声音，请放着音乐再运行一次" >&2
