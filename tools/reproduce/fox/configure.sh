#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Optional, memory-intensive recipe refresh from the pinned Android sources.
# This does not run the recovery image build or overwrite the accepted recipe.
set -euo pipefail
umask 022
[[ $UID != 0 && $# == 3 ]] || {
    echo 'usage: bash configure.sh FOX16 DEVICE out/NEW' >&2
    exit 2
}
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(realpath -e "$here/../../..")
base=$(realpath -e "$1")
device=$(realpath -e "$2")
w=$(realpath -m "$3")
menu="$repo/tools/boot-menu"
[[ $w == "$repo"/out/* && $base != "$w"/* && $w != "$base"/* && ! -e $w && ! -L $3 ]]
[[ $w$base$device != *[!a-zA-Z0-9_./-]* ]]
export LC_ALL=C.UTF-8
mkdir -p "$(dirname "$w")"
mkdir -m 700 "$w"
mkdir "$w"/{layer,upper,src,objects,home,gits}
python3 -IB "$menu/recovery-kit.py" --base "$base" --device "$device" --output "$w/inputs"
python3 -IB "$menu/fox-inputs.py" "$base" "$w/ref-files"
# These two standalone resources were added during final packaging. Keep
# the graph generator's device input set at the original five scripts/binaries.
for name in yudi-select.sh yudi-storage.sh; do
    mv "$w/inputs/device/xiaomi/yudi/recovery/root/system/bin/$name" "$w/$name"
done
for entry in recovery:bootable/recovery device:device/xiaomi/yudi vold:system/vold; do
    name=${entry%:*}
    path=${entry#*:}
    rev=$(sed -n "s/^$name=//p" "$device/macos/REVISIONS")
    [[ $rev =~ ^[0-9a-f]{40}$ ]]
    project="$w/inputs/$path"
    git init --quiet --template= "$project"
    metadata="$project/.git"
    printf '%s\n' "$rev" > "$metadata/HEAD"
    cp "$metadata/HEAD" "$metadata/shallow"
    git -C "$base/$path" rev-parse --path-format=absolute --git-path objects > "$metadata/objects/info/alternates"
    git -C "$project" read-tree "$rev"
    [[ $(git -C "$project" rev-parse HEAD) == "$rev" ]]
done
blueprint="$base/build/blueprint"
echo "2b658731ffc5e0fc1e94339d4d1e0d707d882a400496381478b8bc8b60502a26  $blueprint/bootstrap/bootstrap.go" | sha256sum --quiet -c -
bash "$menu/blueprint-lowmem.sh" "$blueprint" "$w/blueprint"
sed 's/env -i \$env /env -i GOGC=25 GOMEMLIMIT=2688MiB GOMAXPROCS=2 $env /' \
    "$blueprint/bootstrap/bootstrap.go" > "$w/blueprint/bootstrap/bootstrap.go"
grep -Fq 'env -i GOGC=25 GOMEMLIMIT=2688MiB GOMAXPROCS=2 $env "$$BUILDER"' "$w/blueprint/bootstrap/bootstrap.go"
cp "$here"/{recipe.py,recipe.sha256,order.py} "$w/"
printf '%s\n' "${BUILD_HOSTNAME:-$(hostname)}" > "$w/host"
bash "$here/ninja.sh" "$base" "$w" --configure
cmp "$here/recipe.sha256" "$w/new-recipe/recipe.sha256"
