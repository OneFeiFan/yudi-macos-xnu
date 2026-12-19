#!/usr/bin/env bash
# Assemble the assets needed to install one guest-metal build on the tablet
# without a computer:
#   yudi-payload.img          sector-padded hostdisk payload for xnu.ko
#   guest-install.sh          rendered guest-side transaction (hashes pinned)
#   MANIFEST.json             archive / payload / component identity
#   SHA256SUMS                checksums of the generated assets
#   yudi-on-device-tools.tar.gz  on-device and launcher scripts
#
# usage: prepare-release-assets.sh BUNDLE_TARBALL OUTPUT_DIRECTORY
set -euo pipefail

bundle=${1:?usage: prepare-release-assets.sh BUNDLE_TARBALL OUTPUT_DIRECTORY}
out=${2:?missing output directory}
root=$(cd "$(dirname "$0")/.." && pwd)

sha() {
    if command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$1" | awk '{print $1}'
    else
        sha256sum "$1" | awk '{print $1}'
    fi
}

mkdir -p "$out"
python3 "$root/tools/prepare-hostdisk-payload.py" --input "$bundle" \
    --output "$out/yudi-payload.img" | tee "$out/payload-meta.txt"
payload_sha=$(awk -F= '/^PAYLOAD_SHA256=/{print $2}' "$out/payload-meta.txt")
payload_blocks=$(awk -F= '/^PAYLOAD_BLOCKS=/{print $2}' "$out/payload-meta.txt")
archive_sha=$(sha "$bundle")

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
tar -xzf "$bundle" -C "$work"
bundle_dir="$work/XnuCpuMetal.bundle"
xnu_sha=$(sha "$bundle_dir/Contents/MacOS/XnuCpuMetal")
graphics=${YUDI_GRAPHICS:-legacy}
case "$graphics" in
    legacy) m2v_sha=$(sha "$bundle_dir/Contents/Frameworks/libxnu_m2v.dylib");;
    b13)
        test ! -e "$bundle_dir/Contents/Frameworks"
        m2v_sha=
        ;;
    *) echo "Unknown graphics profile" >&2; exit 2;;
esac
vulkan_sha=""
if [ -f "$bundle_dir/Contents/Frameworks/libvulkan.1.dylib" ]; then
    vulkan_sha=$(sha "$bundle_dir/Contents/Frameworks/libvulkan.1.dylib")
fi
backup_tag="bundle-${archive_sha:0:12}"

python3 "$root/tools/build-guest-trustcache.py" \
    --output "$out/guest-metal.trustcache" \
    --manifest "$out/guest-metal-trustcache.json" "$bundle_dir"


sed -e "s|@@PAYLOAD_BLOCKS@@|$payload_blocks|g" \
    -e "s|@@PAYLOAD_SHA256@@|$payload_sha|g" \
    -e "s|@@XNU_MAIN_SHA256@@|$xnu_sha|g" \
    -e "s|@@M2V_SHA256@@|$m2v_sha|g" \
    -e "s|@@VULKAN_SHA256@@|$vulkan_sha|g" \
    -e "s|@@BACKUP_TAG@@|$backup_tag|g" \
    "$root/tools/guest-install.sh.in" > "$out/guest-install.sh"
chmod +x "$out/guest-install.sh"
grep -q '@@' "$out/guest-install.sh" && { echo "unrendered placeholder" >&2; exit 1; }

python3 - "$out/MANIFEST.json" "$archive_sha" "$payload_sha" "$payload_blocks" \
    "$xnu_sha" "$m2v_sha" "$vulkan_sha" "$backup_tag" "$out/guest-metal-trustcache.json" "$graphics" "${GITHUB_SHA:-}" <<'PY'
import json, sys
path, archive, payload, blocks, xnu, m2v, vulkan, tag, trust_manifest, graphics, revision = sys.argv[1:]
trust = json.load(open(trust_manifest))
if graphics == 'b13' and [b['path'] for b in trust['binaries']] != ['Contents/MacOS/XnuCpuMetal']:
    raise SystemExit('B13 requires a standalone signed Metal plugin')
json.dump({
    "graphics": graphics,
    "graphics_source": revision,
    "bundle_archive_sha256": archive,
    "hostdisk_payload_sha256": payload,
    "hostdisk_payload_blocks": int(blocks),
    "guest_metal_sha256": xnu,
    "rust_runtime_sha256": m2v,
    "vulkan_loader_sha256": vulkan or None,
    "backup_tag": tag,
    "guest_metal_trustcache_sha256": trust["trustcache_sha256"],
    "guest_metal_trustcache_entries": trust["total_entries"],
    "guest_code_directories": trust["binaries"],
}, open(path, "w"), indent=2)
print(open(path).read())
PY

tar -czf "$out/yudi-on-device-tools.tar.gz" -C "$root" \
    tools/on-device tools/device-launch tools/guest-install.sh.in \
    tools/prepare-hostdisk-payload.py tools/build-guest-trustcache.py tools/guest-tests docs/INSTALL-ON-DEVICE.md

cd "$out"
sha256sum yudi-payload.img guest-install.sh MANIFEST.json \
    yudi-on-device-tools.tar.gz guest-metal.trustcache guest-metal-trustcache.json 2>/dev/null | tee SHA256SUMS || \
shasum -a 256 yudi-payload.img guest-install.sh MANIFEST.json \
    yudi-on-device-tools.tar.gz guest-metal.trustcache guest-metal-trustcache.json | tee SHA256SUMS
echo "PREPARE_RELEASE_ASSETS_OK $out"
