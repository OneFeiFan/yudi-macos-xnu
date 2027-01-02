#!/system/bin/sh
# SPDX-License-Identifier: MIT
# Hands what is plugged into the tablet to macOS: one device at a time, behind a
# hub too. macOS uses its own drivers for it, xnu-usb only carries the packets.
#   sh yudi-usb.sh start     until the module that runs macOS is gone
#   sh yudi-usb.sh status
# A device that macOS has is not there for OrangeFox. Eject a disk in macOS
# before pulling it out.
set -u
root=${YUDI_USB_ROOT:-}
here=$(cd "$(dirname "$0")" && pwd -P)
bus=$root/sys/bus/usb/devices
port=$root/sys/bus/platform/devices/a600000.ssusb/speed
wire=$root/dev/xnu-usb
program=${YUDI_USB_PROGRAM:-$here/xnu-usb}
get() { cat "$bus/$1/$2" 2>/dev/null; }

# The first device that is no hub.
pick() {
    for d in "$bus"/[0-9]*-[0-9]*; do
        n=${d##*/}
        case "$n" in *:*) continue ;; esac
        [ -s "$d/devnum" ] && [ "$(get "$n" bDeviceClass)" != 09 ] || continue
        echo "$n"
        return 0
    done
    return 1
}
say() {
    echo "YUDI_USB_$1 $2 $(get "$2" idVendor):$(get "$2" idProduct) speed=$(get "$2" speed) $(get "$2" product)"
}

case "${1:-}" in
    status) n=$(pick) && say SEEN "$n" || echo "YUDI_USB_EMPTY"; exit ;;
    start) ;;
    *) echo "用法：sh yudi-usb.sh start | status" >&2; exit 2 ;;
esac
i=0
while [ ! -e "$wire" ]; do
    i=$((i+1)); [ "$i" -lt 300 ] || { echo "YUDI_USB_UNAVAILABLE"; exit 1; }
    sleep 1
done
# It is run from the kit, which must not be held by it.
copy=$(mktemp "$root/tmp/xnu-usb.XXXXXX") && cp "$program" "$copy" && chmod 700 "$copy" || { echo "YUDI_USB_UNAVAILABLE program"; exit 1; }
child=
trap '[ -z "$child" ] || kill "$child" 2>/dev/null; rm -f "$copy"; exit 0' TERM INT HUP
echo "YUDI_USB_READY"
slow=
while [ -e "$wire" ]; do
    if ! n=$(pick); then slow=; sleep 1; continue; fi
    speed=$(get "$n" speed)
    if [ "${speed%%.*}" -gt 480 ] 2>/dev/null; then
        # Apple's controller for this is one of USB 2. Hold the port to that:
        # it takes effect when the plug goes in again.
        if [ "$slow" != "$n" ]; then
            slow=$n
            echo high > "$port" 2>/dev/null && say REPLUG "$n" || say TOO_FAST "$n"
        fi
        sleep 1
        continue
    fi
    say TAKEN "$n"
    "$copy" "$n" "$wire" > "$root/tmp/xnu-usb.log" 2>&1 &
    child=$!
    was=$(get "$n" devnum)
    # xnu-usb waits for the same port. Another device may come at another one.
    while kill -0 "$child" 2>/dev/null && [ -e "$wire" ] && [ "$(get "$n" devnum)" = "$was" ]; do sleep 1; done
    kill "$child" 2>/dev/null; wait "$child" 2>/dev/null
    child=
    echo "YUDI_USB_LEFT $n"
    sleep 1
done
rm -f "$copy"
echo "YUDI_USB_END"
