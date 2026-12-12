#!/system/bin/sh
# Stage an installer-generated tar, verify it, never select it as active.
set -eu
umask 077
fail() { echo "STAGE_FAILED $*" >&2; exit 1; }
test "$(id -u)" = 0 || fail 'root required'
test "$(getprop ro.product.device)" = yudi || fail 'device mismatch'
test "$(uname -r)" = 5.10.272 || fail 'FKI kernel release mismatch'
grep -qw fki_file_sync /proc/kallsyms || fail 'FKI sync export not found'
test "$#" = 3 || test "$#" = 4 || fail 'usage: stage-kit.sh DIR LAUNCHER_SHA256 ARCHIVE_SHA256'
dir=$1
sha=$2
case "$sha" in *[!a-f0-9]*) fail 'invalid SHA-256';; esac
test "${#sha}" = 64 || fail 'invalid SHA-256 length'
rev=kit-$(printf '%.16s' "$sha")
archive=$dir/$rev.tar.gz
test -f "$archive" && test ! -L "$archive" || fail 'missing regular archive'
test "$(sha256sum "$archive" | cut -d ' ' -f1)" = "$3" || fail 'private archive checksum'
root=/data/adb/yudi-macos
mkdir -p "$root/releases"
test "$(stat -c '%u:%g:%a' "$root")" = 0:0:700 || fail 'expected private Magisk runtime root'
test "$(readlink -f "$root/releases")" = "$root/releases" || fail 'unexpected release parent'
target=$root/releases/$rev
test ! -e "$target" && test ! -L "$target" || fail 'release already exists'
tmp=$(mktemp -d "$root/releases/.stage-XXXXXXXX")
tar -xzf "$archive" -C "$tmp"
if test "$#" = 4; then
    old=$4
    case "$old" in *[!a-f0-9]*) fail 'bad source revision';; esac
    test "${#old}" = 64
    prior=$root/releases/kit-$(printf %.16s "$old")
    test "$(readlink -f "$prior")" = "$prior"
    test "$(sha256sum "$prior/start.sh"|cut -d ' ' -f1)" = "$old"
    test -f "$tmp/COPY-FROM" && test ! -L "$tmp/COPY-FROM" || fail 'missing delta table'
    while IFS= read -r name; do
        case "/$name/" in *[!a-zA-Z0-9./_@+-]*|*/../*|*/./*|*//*) fail 'bad delta member';; esac
        test "$(readlink -f "$prior/$name")" = "$prior/$name"
        test -f "$prior/$name"
        test ! -e "$tmp/$name" && test ! -L "$tmp/$name" || fail 'unexpected existing delta file'
        test "$(readlink -f "$tmp/$name")" = "$tmp/$name"
        cp -p "$prior/$name" "$tmp/$name"
    done <"$tmp/COPY-FROM"
    rm "$tmp/COPY-FROM"
fi
chown -R 0:0 "$tmp"
test "$(sha256sum "$tmp/start.sh" | cut -d ' ' -f1)" = "$sha" || fail 'launcher checksum'
chmod 700 "$tmp" "$tmp/start.sh"
test "$(stat -c '%u:%g:%a' "$tmp")" = 0:0:700 || fail 'release ownership'
sh "$tmp/start.sh" --check
mv -n "$tmp" "$target"
test ! -d "$tmp" || fail 'release name collision'
echo "YUDI_KIT_STAGED $target"
