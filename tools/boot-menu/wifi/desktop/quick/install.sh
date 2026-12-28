#!/bin/sh
# SPDX-License-Identifier: MIT
# Run inside the test guest. Takes a build directory containing the .app.
# Refuse to merge/replace another build or change any system trust setting.
set -eu
umask 077
[ "$#" -eq 1 ] && [ "$(uname -s)" = Darwin ] && [ "$(id -u)" = 0 ] || {
    echo 'usage on the test Mac: sudo sh install.sh BUILD_DIR' >&2
    exit 2
}
PATH=/usr/bin:/bin:/usr/sbin:/sbin
export PATH
name=YudiWiFiConfirm
dest=/Applications/$name.app
[ ! -e "$dest" ] && [ ! -L "$dest" ] || { echo 'Existing app left in place' >&2; exit 1; }
tmp=$(mktemp -d /Applications/.yudi-wifi.XXXXXXXX)
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
stage=$tmp/$name.app
src=$(cd "$1/$name.app/Contents" && pwd -P)
mkdir -p "$stage/Contents/MacOS"
cd "$stage/Contents"
copy_checked() {
    [ -f "$src/$1" ] && [ ! -L "$src/$1" ]
    cat "$src/$1" > "$1"
    [ "$(shasum -a 256 "$1" | awk '{print $1}')" = "$2" ] || { echo "Wrong $1" >&2; exit 1; }
}
copy_checked Info.plist ce8702f064589e7d526c14ca8eec4c7acb0690ef37a8bf98bd8a3ea716e60b5c
copy_checked MacOS/$name 5ec2821cf35a42eec81980aa062f95db055e209ffad3f4a47aff659a1d83c532
chmod 755 MacOS/$name
codesign --force --sign - --timestamp=none "$stage"
chmod 755 "$stage" . MacOS _CodeSignature
chmod 644 Info.plist _CodeSignature/CodeResources
codesign --verify --deep --strict "$stage"
cd /
[ ! -e "$dest" ] && [ ! -L "$dest" ]
mv -n "$stage" "$dest"
test ! -d "$stage"
codesign --verify --deep --strict "$dest"
