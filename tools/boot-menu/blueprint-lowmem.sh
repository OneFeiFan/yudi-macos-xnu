#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Apply only to copies in the isolated build directory.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd -P)
root=$(realpath -e "$here/../..")
input=$(realpath -e "$1")
dest=$(realpath -m "$2")
[[ $dest == "$root"/out/* && $dest != "$input"/* && ! -L "$dest/bootstrap" ]]
(
  cd "$input"
  sha256sum -c --quiet - <<'SUM'
b382d485bff92b61378fe010c904bf43a79c028bf1014f4f473693d8815f6cbd  bootstrap/command.go
32586b8523f2e254a8ee2222638fb2a41e30944fb5ae75caac71c3235fc38ca3  context.go
SUM
)
mkdir -p "$dest/bootstrap"
tmp=$(mktemp -d "$dest/.lowmem-XXXXXXXX")
trap 'rm -f "$tmp/context.go" "$tmp/bootstrap/command.go"; rmdir "$tmp/bootstrap" "$tmp"' EXIT
mkdir "$tmp/bootstrap"
cp "$input/bootstrap/command.go" "$tmp/bootstrap/"
cp "$input/context.go" "$tmp/"
GIT_CEILING_DIRECTORIES="$dest" git -C "$tmp" apply --no-index --whitespace=nowarn "$here/blueprint-lowmem.patch"
for f in bootstrap/command.go context.go; do
    if ! cmp -s "$tmp/$f" "$dest/$f"; then
        mv -fT "$tmp/$f" "$dest/$f"
    fi
done
