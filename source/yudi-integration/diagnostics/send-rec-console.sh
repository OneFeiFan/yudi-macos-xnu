#!/system/bin/sh
# SPDX-License-Identifier: MIT
# One acknowledged command per line. Caller holds the console lock and checks
# the live guest generation. No here-document or shell program on the serial tty.
set -eu
umask 077
[ "$#" = 2 ] || exit 2
console=$1
id=$2
case "$id" in ''|*[!A-Za-z0-9_-]*) exit 2 ;; esac
[ "${#id}" -le 48 ] || exit 2
t=$(mktemp -d "$(dirname "$console")/.gpu-send.XXXXXXXX")
trap 'rm -f "$t/job" "$t/job.gz" "$t/encoded" "$t/parts"; rmdir "$t"' EXIT
cat > "$t/job"
size=$(stat -c %s "$t/job")
[ "$size" -gt 0 ] && [ "$size" -le 65536 ] || exit 2
sum=$(sha256sum "$t/job" | cut -d' ' -f1)
gzip -c "$t/job" > "$t/job.gz"
base64 < "$t/job.gz" > "$t/encoded"
awk '
    {gsub(/[[:space:]]/, ""); buf=buf $0; while(length(buf)>=512){print substr(buf,1,512); buf=substr(buf,513)}}
    END {if(length(buf)) print buf; if(!NR) exit 1}' "$t/encoded" > "$t/parts"
sequence=0
send() {
    sequence=$((sequence+1))
    token="$id-${t##*.}-$sequence"
    # The full acknowledgement never occurs in the command echo.
    cmd="$1 && printf 'YUDI_DIAG_ACK %s\\n' '$token' >/dev/console"
    [ "${#cmd}" -le 840 ] || exit 2
    printf '%s\n' "$cmd" >> "$console"
    for j in $(seq 1 48); do
        sleep .1
        if dmesg | tail -n 320 | grep -Fq "fki: darwin console: YUDI_DIAG_ACK $token"; then return 0; fi
    done
    echo "REC diagnostic transfer unconfirmed at line $sequence" >&2
    exit 1
}
send 'yd=$(mktemp -d /private/var/tmp/yudi-diag.XXXXXXXX) && test -d "$yd"'
while IFS= read -r part; do
    case "$part" in ''|*[!A-Za-z0-9+/=]*) exit 2 ;; esac
    send "printf '%s\\n' '$part' >> \"\$yd/data\""
done < "$t/parts"
send "/usr/bin/base64 -D < \"\$yd/data\" > \"\$yd/job.gz\" && /usr/bin/gzip -dc \"\$yd/job.gz\" > \"\$yd/job\" && test \"\$(/usr/bin/shasum -a 256 \"\$yd/job\" | cut -d' ' -f1)\" = '$sum'"
send '/bin/sh "$yd/job" </dev/null && rm "$yd/data" "$yd/job.gz" "$yd/job" && rmdir "$yd" && unset yd'
