# SPDX-License-Identifier: MIT
# macOS 26B123, only the local en2 DHCP path. Begin just before one user join.
# No packet bytes leave the guest. Keep filters and interface fixed.
marker=${marker:-YUDI_DHCP}
export LC_ALL=C
if ! /sbin/ifconfig en2 >/dev/null 2>&1; then
    echo "$marker en2_missing=1"
    exit 2
fi
observe() {
    /usr/bin/timeout -s INT 38 /usr/sbin/tcpdump -i en2 -p -n -s 1 -w /dev/null "ip and udp src port $2 and udp dst port $3" 2>&1 |
    (
        n=; d=
        while IFS= read -r line; do
            case "$line" in
                *"listening on en2"*) echo "$marker $1 ready=1";;
                *" packet captured"*|*" packets captured"*) n=${line%% *};;
                *" packet dropped by kernel"*|*" packets dropped by kernel"*) d=${line%% *};;
            esac
        done
        case "$n/$d" in /*|*/|*[!0-9/]*) echo "$marker $1 incomplete=1";;
            *) echo "$marker $1 count=$n drops=$d";; esac
    )
}
observe request 68 67 &
a=$!
observe reply 67 68 &
b=$!
for delay in 2 6 9 15; do
    /bin/sleep "$delay"
    addr=$(/usr/sbin/ipconfig getifaddr en2 2>/dev/null)
    case "$addr" in ''|169.254.*|0.*|127.*) valid=0;; *) valid=1;; esac
    rt=$(/sbin/route -n get default 2>/dev/null | /usr/bin/awk '/interface:/ && $2=="en2"{ok=1} END{print ok+0}')
    gw=$(/usr/sbin/ipconfig getoption en2 router 2>/dev/null | /usr/bin/awk '/^[0-9]+[.]/{ok=1} END{print ok+0}')
    echo "$marker valid=$valid route_en2=$rt router=$gw"
done
wait "$a"
wait "$b"
