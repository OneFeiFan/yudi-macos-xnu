#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Offline only. Build a parallel FILE-9 helper, preserving all existing inputs.
set -euo pipefail
[[ $# == 3 ]] || { echo "usage: build.sh STATION IMAGE_DIR NEW_OUTPUT" >&2; exit 2; }
d=$(cd "$(dirname "$0")" && pwd -P)
s=$(realpath -e "$1")
f=$d/../../files
t=$d/../../../../tests
(cd "$s/run" && sha256sum --strict --quiet -c ../RUN.sha256)
python3 -IB "$d/stage.py" "$2" "$3"
b=$(realpath -e "$3")
export TMPDIR="$b"
src=$b/sources
mkdir "$b/user"
cp "$s/run"/{ld-linux-aarch64.so.1,libc.so.6,libcrypto.so.3} "$b/user/"
chmod 755 "$b/user/ld-linux-aarch64.so.1"
cc() {
  nice -n 15 aarch64-linux-gnu-gcc -std=gnu11 -O2 -Wall -Wextra -Werror \
    -fPIE -pie -fstack-protector-strong -Wl,-z,noexecstack,-z,relro,-z,now \
    -I"$src" -I"$f" -I"$s/sys/usr/include/aarch64-linux-gnu" -I"$s/sys/usr/include" \
    -L"$s/link" -Wl,-rpath-link,"$s/run" "$@"
}
cc "$src/authorize.c" "$s/run/libcrypto.so.3" -o "$b/user/yudi-file-picked"
for prog in xnu-net flow; do
  input="$src/xnu_net.c"
  if [[ $prog == flow ]]; then input="$t/fox_files_flow.c"; fi
  cc -DYUDI_REC_RESOLVER -DYUDI_WIFI_ROUTE=1 -Wno-unused-parameter "$input" "$s/run/libslirp.so.0" -o "$b/$prog"
done
nice -n 15 c++ -std=c++17 -O2 -Wall -Wextra -Werror -I"$f" "-ffile-prefix-map=$t=tests" "$t/fox_files_pick.cpp" -o "$b/picker"
python3 -IB - "$b" <<'PY'
from pathlib import Path
import sys,zipfile,stat
root=Path(sys.argv[1])
with zipfile.ZipFile(root/'Yudi-Space.zip','x') as z:
    for p in sorted((root/'Yudi-Space').iterdir()):
        info=zipfile.ZipInfo('Yudi-Space/'+p.name)
        info.external_attr=(stat.S_IFREG|(0o755 if p.suffix=='.command' else 0o644))<<16
        z.writestr(info,p.read_bytes())
PY
(cd "$b" && sha256sum user/* sources/* flow picker xnu-net yudi-*.sh Yudi-Space/* Yudi-Space.zip > SHA256SUMS)
