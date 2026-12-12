#!/bin/bash
set -euo pipefail
test "$(uname -m)" = aarch64
src=$(dirname "$0")
out=$(realpath -m "$1")
mkdir -p "$out/licenses"
cc -O2 -Wall -Werror -D_FORTIFY_SOURCE=2 -fstack-protector-strong -fPIE -pie -Wl,-z,relro,-z,now \
  "$src/xnu_net.c" -o "$out/xnu-net" $(pkg-config --cflags --libs slirp)
python3 -B "$src/check_dhcp.py" "$out/xnu-net"
cp "$src/runtime.sh" "$out/"
ldd "$out/xnu-net" | awk '$2=="=>" && $3~/^\//{print $3} $1~/^\//{print $1}' |
while read -r lib; do
  cp -L "$lib" "$out/$(basename "$lib")"
  pkg=$(dpkg-query -S "$(readlink -f "$lib")" | head -1 | cut -d: -f1 || true)
  if test -z "$pkg"; then
    pkg=$(dpkg-query -S "*/$(basename "$lib")" | sed -n '1s/:.*//p')
  fi
  cp -L "/usr/share/doc/$pkg/copyright" "$out/licenses/$pkg.txt"
  dpkg-query -W -f='${Package} ${Version} ${source:Package} ${source:Version}\n' "$pkg" >> "$out/packages.txt"
done
test -s "$out/libslirp.so.0"
test -s "$out/ld-linux-aarch64.so.1"
"$out/ld-linux-aarch64.so.1" --library-path "$out" --list "$out/xnu-net"
