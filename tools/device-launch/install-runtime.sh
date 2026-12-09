#!/system/bin/sh
# Install a yudi host runtime release on the device.
#
# Usage: install-runtime.sh BUNDLE_TARBALL REVISION [MODULE_DIR]
#
# BUNDLE_TARBALL is yudi-host-runtime-linux-arm64.tar.gz: bin/, lib/, share/
# and the launch scripts. REVISION names the release directory. MODULE_DIR,
# when given, is an already-unpacked Magisk module (module.prop, launch.sh,
# action.sh, skip_mount) installed to /data/adb/modules/yudi.macos.launcher.
set -eu
tarball=${1:?bundle tarball}
revision=${2:?revision}
module_dir=${3:-}
case "$revision" in ''|.*|*[!A-Za-z0-9._-]*) echo "Invalid revision" >&2; exit 2 ;; esac
runtime=/data/adb/yudi-macos
target=$runtime/releases/$revision
mod=/data/adb/modules/yudi.macos.launcher

mkdir -p "$runtime/releases"
rm -rf "$target"
mkdir -p "$target"
tar -xzf "$tarball" -C "$target"
# A tar entry for "." carries the archive owner; the entries must belong to
# root for launch.sh to accept the release.
chown -R 0:0 "$target" "$runtime/releases"
chmod 700 "$runtime" "$target"
chmod 700 "$target"/*.sh

digest=$(sha256sum "$target/start.sh" | cut -d ' ' -f 1)
printf 'revision=%s\nlauncher_sha256=%s\n' "$revision" "$digest" > "$runtime/active.conf.new"
if [ -f "$runtime/active.conf" ]; then
    cp -p "$runtime/active.conf" "$runtime/active.conf.before-$revision"
fi
mv "$runtime/active.conf.new" "$runtime/active.conf"
chmod 600 "$runtime/active.conf"

if [ -n "$module_dir" ]; then
    rm -rf "$mod"
    mkdir -p "$mod"
    cp -R "$module_dir"/. "$mod"/
    chown -R 0:0 "$mod"
    chmod 755 "$mod/launch.sh" "$mod/action.sh"
fi

sh "$mod/launch.sh" --check "$runtime"
echo "INSTALL_OK revision=$revision"
