#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Brings up the tablet's own sound card in OrangeFox, with the drivers and the
# firmware of its own vendor partitions. Plays nothing, sets no control and
# writes to no partition. A restart undoes all of it.
#   sh card.sh           load what is missing and report
#   sh card.sh status    report only
# Run it after unlocking and before macOS. The report is /tmp/yudi-card/report.txt.
set -u
root=${YUDI_CARD_ROOT:-}
work=$root/tmp/yudi-card
report=$work/report.txt
fw=$root/lib/firmware
# What Android loads for the card, last the machine driver. It waits without a
# word for every codec that the device tree names, used or not: stub is for the
# unconnected ports, hdmi for DisplayPort. Bluetooth's is in the recovery.
MODULES='pinctrl_lpi_dlkm audio_prm_dlkm audio_pkt_dlkm q6_dlkm swr_dlkm swr_ctrl_dlkm swr_dmic_dlkm swr_haptics_dlkm
wcd_core_dlkm wcd9xxx_dlkm stub_dlkm hdmi_dlkm wsa881x_dlkm wsa883x_dlkm lpass_cdc_dlkm lpass_cdc_wsa2_macro_dlkm
lpass_cdc_wsa_macro_dlkm lpass_cdc_va_macro_dlkm lpass_cdc_rx_macro_dlkm lpass_cdc_tx_macro_dlkm wcd938x_dlkm
wcd938x_slave_dlkm wcd937x_dlkm wcd937x_slave_dlkm cs35l43_dlkm machine_dlkm'
MAPPER='libjson.so libqmi_cci.so libqmi_common_so.so libqmi_encdec.so libqmi_csi.so'
fail() { echo "YUDI_CARD_FAIL $*" >&2; exit 1; }
id() { echo "$1" | tr - _; }
loaded() { grep -q "^$(id "$1") " "$root/proc/modules"; }
amps() {
    n=0
    for d in "$root"/sys/bus/i2c/devices/*; do
        [ "$(cat "$d/name" 2>/dev/null)" = cs35l43 ] && [ -e "$d/driver" ] && n=$((n+1))
    done
    echo "$n"
}
card() { sed -n 's/^ *[0-9]* \[.*\]: \([^ ]*\).*/\1/p' "$root/proc/asound/cards" 2>/dev/null | grep -v '^---' | head -n 1; }
adsp() {
    for r in "$root"/sys/class/remoteproc/*; do
        case "$(cat "$r/name" 2>/dev/null)" in *adsp*) cat "$r/state" 2>/dev/null; return ;; esac
    done
}

status() {
    mkdir -p "$work" || return 1
    c=$(card) a=$(amps) p=$(grep -c . "$root/proc/asound/pcm" 2>/dev/null)
    {
        echo "card=${c:-none} pcm=${p:-0} amps=$a adsp=$(adsp) mapper=$(pidof pd-mapper >/dev/null 2>&1 && echo yes || echo no) kernel=$(uname -r) build=$(getprop ro.build.version.incremental)"
        echo "== missing modules"
        for m in $MODULES; do loaded "$m" || echo "$m"; done
        echo "== pcm"; cat "$root/proc/asound/pcm" 2>/dev/null
        echo "== waiting for something"; cat "$root/sys/kernel/debug/devices_deferred" 2>/dev/null
        echo "== kernel"
        dmesg 2>/dev/null | grep -i -E 'cs35l43|waipio|asoc|audio_prm|spf_core|apm is|gpr|lpi|lpass|swr|wcd|wsa|pdr|servreg|snd_' | tail -n 150
    } > "$report"
    if [ -n "$c" ] && [ "$a" = 8 ]; then echo "YUDI_CARD_READY card=$c pcm=${p:-0} amps=$a  $report"; return 0; fi
    echo "YUDI_CARD_WAITING card=${c:-none} pcm=${p:-0} amps=$a  $report"
    return 1
}

# One module after all that modules.dep has before it, nearest last.
insert() {
    loaded "$1" && return 0
    line=$(grep "/$1\.ko:" "$dlkm/modules.dep") || fail "module=$1 not on this tablet"
    order=
    for d in ${line#*:}; do d=${d##*/}; order="${d%.ko} $order"; done
    for d in $order "$1"; do
        loaded "$d" && continue
        [ -f "$dlkm/$d.ko" ] || fail "module=$1 needs $d"
        insmod "$dlkm/$d.ko" || fail "module=$d refused"
        echo "YUDI_CARD_MODULE $d"
    done
}

# In a mount namespace of its own, so that nothing stays mounted.
inside() {
    slot=$(getprop ro.boot.slot_suffix)
    case "$slot" in _a|_b) ;; *) fail "slot=$slot" ;; esac
    mnt=$(mktemp -d "$root/tmp/yudi-card.XXXXXX") || fail "temporary folder"
    mkdir "$mnt/v" "$mnt/m"
    trap 'umount "$mnt/v" 2>/dev/null; umount "$mnt/m" 2>/dev/null; rmdir "$mnt/v" "$mnt/m" "$mnt" 2>/dev/null' EXIT
    mount -r -t erofs -o nodev,nosuid "$root/dev/block/mapper/vendor$slot" "$mnt/v" || fail "vendor"
    mount -r -t erofs -o noexec,nodev,nosuid "$root/dev/block/mapper/vendor_dlkm$slot" "$mnt/m" || fail "vendor_dlkm"
    dlkm=$mnt/m/lib/modules
    [ -s "$dlkm/modules.dep" ] || fail "modules.dep"
    # The amplifiers ask for these once their processor is switched on.
    for f in cs35l43-dsp1-spk-prot.wmfw TLH TLL TRH TRL BLH BLL BRH BRL; do
        case "$f" in *.wmfw) ;; *) f=$f-cs35l43-dsp1-spk-prot.bin ;; esac
        [ -s "$mnt/v/firmware/$f" ] || fail "firmware=$f"
        [ -e "$fw/$f" ] || cp "$mnt/v/firmware/$f" "$fw/$f" || fail "firmware=$f"
    done
    # Tells the drivers that the audio part of the ADSP is up. Stock recovery
    # has no sound and runs none.
    if ! pidof pd-mapper >/dev/null 2>&1; then
        for f in $MAPPER; do cp "$mnt/v/lib64/$f" "$work/$f" || fail "mapper=$f"; done
        cp "$mnt/v/bin/pd-mapper" "$work/pd-mapper" && chmod 700 "$work/pd-mapper" || fail "mapper"
        LD_LIBRARY_PATH=$work:/system/lib64:/vendor/lib64 setsid "$work/pd-mapper" > "$work/mapper.log" 2>&1 < /dev/null &
        sleep 1
        pidof pd-mapper >/dev/null 2>&1 || fail "mapper does not stay: $(tail -n 1 "$work/mapper.log")"
        echo "YUDI_CARD_MAPPER"
    fi
    for m in $MODULES; do insert "$m"; done
}

case "${1:-}" in
    status) status; exit ;;
    --inside) inside; exit ;;
    '') ;;
    *) echo "用法：sh card.sh [status]" >&2; exit 2 ;;
esac
[ "$(getprop init.svc.recovery)" = running ] || [ "$(getprop ro.bootmode)" = recovery ] || fail "only in OrangeFox"
[ ! -d "$root/sys/module/xnu" ] || fail "macOS is running"
[ "$(cat "$root/sys/module/firmware_class/parameters/path")" = /lib/firmware ] || fail "firmware path"
[ "$(adsp)" = running ] || fail "adsp=$(adsp)"
mkdir -p "$work" && chmod 700 "$work" || fail "work folder"
unshare -m sh -c 'mount -o rprivate -t none none / && exec sh "$0" --inside' "$0" || { status; exit 1; }
# The card comes when the last codec has answered.
i=0
while [ "$i" -lt 20 ]; do
    [ -n "$(card)" ] && [ "$(amps)" = 8 ] && break
    i=$((i+1)); sleep 1
done
status
