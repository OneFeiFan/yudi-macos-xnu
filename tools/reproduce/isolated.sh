#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Run independent REC tool builds with no network, parent checkout or host out/.
set -euo pipefail
umask 077
[[ $# == 3 && ( $1 == host || $1 == wifi ) ]] || {
    echo "Usage: bash $0 host|wifi INPUT_ROOT NEW_OUTPUT_DIRECTORY" >&2; exit 2;
}
group=$1
root=$(realpath -e "$(dirname "$0")/../..")
base=$(realpath -e "$2")
[[ -n $3 && ! -e $3 && ! -L $3 ]] || { echo "Choose a new destination." >&2; exit 2; }
target=$(realpath -m "$3")
[[ $target == "$root"/out/* && $target/ != "$base/"* ]] || { echo "Expected a separate output under out/." >&2; exit 2; }
test -x "$base/tools/python/bin/python3"
test -d "$base/$group"
mounts=()
for d in tools source tests manifests vendor; do
    mounts+=(--ro-bind "$root/$d" "/project/$d")
done
if [[ $group == host ]]; then
    test -x "$base/tools/go/bin/go"
    mounts+=(--ro-bind "$base/tools/go" /tools/go)
fi
mkdir -p "$(dirname "$target")"
mkdir "$target"
bwrap --die-with-parent --unshare-net --unshare-pid --clearenv \
    --ro-bind /usr /usr --ro-bind /etc /etc --ro-bind /sys /sys \
    --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib --symlink usr/lib64 /lib64 \
    --dev /dev --proc /proc --tmpfs /tmp --dir /tmp/home --setenv HOME /tmp/home \
    --setenv PATH /tools/python/bin:/tools/go/bin:/usr/bin:/bin --setenv LC_ALL C.UTF-8 \
    --setenv GOMAXPROCS "${JOBS:-3}" --setenv GOTOOLCHAIN local --setenv GOPROXY off \
    --ro-bind "$base/tools/python" /tools/python --ro-bind "$base/$group" /inputs \
    "${mounts[@]}" --bind "$target" /project/out --chdir /project \
    python3 -IB "tools/reproduce/$group/build.py" /inputs out/files
test -s "$target/files/receipt.json"
echo "$group: $target/files/receipt.json"
