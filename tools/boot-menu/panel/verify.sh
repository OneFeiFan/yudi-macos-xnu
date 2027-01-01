# SPDX-License-Identifier: MIT
# Direct scanout. The REC owner forked the sole KMS consumer.
# Check the handshake, two distinct flip completions, explicit retirement,
# and the guest's publication for the first frame in this session.
panel_live() {
    [ -S "$work/display.sock" ] &&
        [ "$(cat "$work/native.pid")" = "$display" ] &&
        [ "$(readlink -f "/proc/$display/exe")" = "$release/rec/yudi-native-display" ] &&
        [ "$(awk '{sub(/^[0-9]+ [(].*[)] /,"");print $20}' "/proc/$display/stat")" = "$display_born" ] &&
        [ ! -e "$base.bridge.pid" ]
}
panel_pair() {
    grep -q '^YUDI_PANEL_KMS_ACTIVE .* format=XR24 src=1280x800 stride=5120 dst=2880x1800 ' "$base.native.log" || return 1
    grep -q '^YUDI_PANEL_STARTED$' "$base.native.log" || return 1
    head -n 3 "$base.frames.csv" | awk -F, '
        NR==1 && $1=="boottime_ns" && $13=="retired" { header=1; next }
        NF==13 && $1~/^[1-9][0-9]*$/ && $2~/^[1-9][0-9]*$/ &&
        $3=="panel" && $4=="0" && $5=="0" && $6~/^[012]$/ &&
        $7~/^[1-9][0-9]*$/ && $8~/^[0-9]+$/ && $9~/^[0-9]+$/ &&
        $10~/^[1-9][0-9]*$/ && $11~/^[0-9]+$/ && $12~/^[1-9][0-9]*$/ && $1+0>$12+0 {
            if (NR==2 && header && $13=="0") {
                seq=$2; sid=$7; seed=$8; slot=$6; done=$1; fb=$10; fp=$9
            }
            if (NR==3 && seq && $13==seq && $2!=seq && $6!=slot && $7!=sid &&
                $10!=fb && $12+0>done+0) {
                print seq,sid,seed,slot,fp,$2,$10,$12,$1; ok=1
            }
        }
        END { if (!ok) exit 1 }'
}
verify_panel() {
    [ "$(cat "$base.boot-id")" = "$boot" ] || exit 1
    grep -Fq 'event=launcher_ready' "$base.launcher.status" || exit 1
    grep -Eq '^yudi-gpu: chip 07030002, 192 GiB at 0x1000000000,' "$base.host.log" || exit 1
    for tick in $(seq 1 60); do
        live || exit 1
        if pair=$(panel_pair); then
            set -- $pair
            [ "$#" = 9 ] || exit 1
            fp=$(printf '%08x' "$5")
            if grep -q "YUDI_PANEL_READY sid=$2 seed=$3 serial=$1 slot=$4 fp=$fp .* copies=0$" "$base.kernel.log" &&
                grep -q '^YUDI_PANEL_CACHE .* async=1$' "$base.native.log" &&
                grep -q "^YUDI_PANEL_FLIP serial=$6 .* fb=$7 done_ns=$9 retired=$1 flips=2$" "$base.native.log"; then
                live || exit 1
                printf 'YUDI_PANEL_PRESENTED session=%s serial=%s acquired_ns=%s done_ns=%s\n' "$tag" "$6" "$8" "$9"
                exit 0
            fi
        fi
        sleep 2
    done
    echo "YUDI_FOX_NO_FRAME session=$tag"
    exit 1
}
panel_presented() {
    pair_times=$(awk -v tag="$tag" '
        $1=="YUDI_PANEL_PRESENTED" && $2=="session=" tag &&
        $3~/^serial=[1-9][0-9]*$/ && $4~/^acquired_ns=[1-9][0-9]*$/ && $5~/^done_ns=[1-9][0-9]*$/ {
            print substr($4,13),substr($5,9); exit
        }' "$base.panel.log")
    set -- $pair_times
    [ "$#" = 2 ] || return 1
    sent=$1
    done_ns=$2
    live && kill -0 "$display" 2>/dev/null
}
