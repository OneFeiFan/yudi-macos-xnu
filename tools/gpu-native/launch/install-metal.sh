#!/bin/sh
# SPDX-License-Identifier: MIT
# Run in the guest from a verified, private migration directory. The previous
# driver must be inactive. Do not replace the system's or a third-party bundle.
set -eu
umask 077
[ "$#" = 4 ] || exit 2
archive=$1
expected=$2
compiler=$3
previous=$4
for sha in "$archive" "$expected" "$compiler"; do
    case "$sha" in *[!a-f0-9]*) exit 2 ;; esac
    test "${#sha}" = 64
done
test "$(id -u)" = 0
test "$(sw_vers -buildVersion)" = 26B123
d=/Library/GPUBundles
f=TurnipMetal.bundle
dest="$d/$f"
source=$(pwd -P)
case "$source" in /private/var/tmp/yudi-metal.*) ;; *) exit 2 ;; esac
test "$(stat -f '%u:%Lp' "$source")" = 0:700
test -d "$d" && test ! -L "$d" || exit 1
test "$(stat -f %d "$d")" = "$(stat -f %d .)"
test ! -e "$f"; test ! -L "$f"
test ! -L "$dest"
test -f metal.tgz; test ! -L metal.tgz
check() { printf '%s  %s\n' "$1" "$2" | /usr/bin/shasum -a 256 -c; }
verify() {
    test -d "$1" && test ! -L "$1" || return 1
    /usr/bin/codesign --verify --deep --strict "$1" || return 1
    check "$2" "$1/Contents/MacOS/TurnipMetal" || return 1
    check "$3" "$1/Contents/Resources/libAdrenoCompiler.dylib"
}
check "$archive" metal.tgz
tar -xzf metal.tgz
verify "$f" "$expected" "$compiler"
chown -R root:wheel "$f"
chmod -R a+rX,go-w "$f"
test ! -e previous; test ! -L previous
test ! -e rejected; test ! -L rejected
if [ "$previous" = absent ]; then
    test ! -e "$dest"
else
    case "$previous" in *[!a-f0-9]*) exit 2 ;; esac
    test "${#previous}" = 64
    test "$previous" != "$expected"
    verify "$dest" "$previous" "$compiler"
    mkdir previous
fi
restore() {
    code=$?
    trap - EXIT HUP INT TERM
    if [ "$code" != 0 ]; then
        if [ ! -e "$f" ] && [ -d "$dest" ] && [ ! -L "$dest" ]; then
            mkdir rejected && mv -n "$dest" "rejected/$f"
        fi
        if [ -d "previous/$f" ] && [ ! -e "$dest" ] && [ ! -L "$dest" ]; then
            mv -n "previous/$f" "$dest"
        fi
        echo "METAL_INSTALL_FAILED $source" >&2
    fi
    exit "$code"
}
trap restore EXIT
trap 'exit 1' HUP INT TERM
if [ "$previous" != absent ]; then
    mv -n "$dest" "previous/$f"
    test ! -e "$dest"; test -d "previous/$f"
fi
mv -n "$f" "$dest"
test ! -e "$f"
sync
verify "$dest" "$expected" "$compiler"
trap - EXIT HUP INT TERM
echo "METAL_INSTALLED $expected $compiler"
if [ "$previous" != absent ]; then echo "METAL_SAVED $source/previous/$f"; fi
