#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Public upstream assets only. Independent of the builder's umask.
set -euo pipefail
dir=$(cd "$(dirname "$0")" && pwd)
cd "${1:?build directory}"
test -f glmark2 && test -f upstream/data/shaders/terrain.vert
test -z "$(find upstream/data ! -type d ! -type f -print -quit)"
(cd upstream && find data -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum) >data.sha256
test "$(wc -l <data.sha256)" = 136
install -m 755 "$dir/run-glmark2.sh" run-glmark2.sh
members=(glmark2 data.sha256 run-glmark2.sh)
if [[ ${2:-} == --window ]]; then
    test -f glmark2-window
    members+=(glmark2-window)
fi
tar --format=ustar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
    --mode='u=rwX,go=rX' -cf - "${members[@]}" -C upstream data COPYING COPYING.SGI |gzip -n >glmark2-cgl.tar.gz
sha256sum "${members[@]}" glmark2-cgl.tar.gz
