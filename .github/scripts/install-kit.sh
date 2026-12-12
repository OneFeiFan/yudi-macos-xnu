#!/usr/bin/env bash
# Fresh builds on dispatch, pinned builds plus the network job on candidate pushes.
set -euo pipefail
source_dir=$(realpath "$1")
mkdir "$2"
dest=$(realpath "$2")
parts=(yudi-fki-5.10.272-Image yudi-device-kit yudi-fki-5.10.272-modules yudi-guest-kernel-arm64e)
for name in "${parts[@]}"; do
    (cd "$source_dir/$name" && sha256sum --strict --quiet -c SHA256SUMS)
done
image="$source_dir/yudi-fki-5.10.272-Image"
mods="$source_dir/yudi-fki-5.10.272-modules"
cmp "$mods/KERNEL-REVISION" "$image/KERNEL-REVISION"
if [[ "$GITHUB_EVENT_NAME" = push ]]; then
    paired="$source_dir/paired-modules"
    (cd "$paired" && sha256sum --strict --quiet -c SHA256SUMS)
    cmp "$paired/SOURCE-REVISION" "$image/SOURCE-REVISION"
    for f in KERNEL-REVISION Module.symvers kernel.config xnu.ko.versions yudi_dma16.ko.versions yudi_scanout.ko.versions; do
        cmp "$paired/$f" "$mods/$f"
    done
else
    cmp "$mods/SOURCE-REVISION" "$image/SOURCE-REVISION"
fi
cp -R "$image/." "$dest/android/"
cp -R "$source_dir/yudi-device-kit/." "$dest/"
cp -R "$source_dir/yudi-fki-5.10.272-modules/." "$dest/modules/"
# Four imports are provided by the other kit modules, not vmlinux.
LC_ALL=C readelf -sW "$mods"/yudi_{dma16,scanout}.ko | \
  awk '$7=="ABS" && $8~/^__crc_/ {print "0x" substr($2,length($2)-7),substr($8,7)}' > "$dest/modules/peers.versions"
test -s "$dest/modules/peers.versions"
cp -R "$source_dir/yudi-guest-kernel-arm64e/." "$dest/kernel/"
if [[ "$GITHUB_EVENT_NAME" = push ]]; then
    cp .github/kit-inputs.json "$dest/INPUTS.json"
else
    for part in "$dest" "$dest/modules" "$dest/kernel"; do
        test "$(cat "$part/SOURCE-REVISION")" = "$GITHUB_SHA"
    done
fi
# Overlay updated, portable launcher templates on the checked binaries.
cp docs/DEVICE-KIT.md "$dest/README.md"
if [[ -d "$source_dir/network" ]]; then
    cp -R "$source_dir/network" "$dest/"
    sh -n "$dest/network/runtime.sh"
    readelf -h "$dest/network/xnu-net" | grep -q AArch64
    test -s "$dest/network/ld-linux-aarch64.so.1"
elif [[ "${GITHUB_ACTIONS:-}" == true ]]; then
    echo 'Missing guest networking build' >&2
    exit 1
fi
cp tools/installer/{yudi.py,android_boot.py,select-kit.sh} "$dest/"
sh -n "$dest/select-kit.sh"
cp tools/prepare-kit.py "$dest/prepare.py"
cp tools/disk_layout.py "$dest/disk_layout.py"
python3 -B tests/test_disk_layout.py
cp tools/device-launch/stage-kit.sh "$dest/stage-kit.sh"
cp tools/device-launch/install-kit-guest.sh "$dest/install-kit-guest.sh"
sh -n "$dest/install-kit-guest.sh"
sh -n "$dest/stage-kit.sh"
cp tools/assemble-kernel.py "$dest/kernel/"
cp tools/get-stock-kc.py "$dest/kernel/"
# Render the installer from this revision, keeping the exact signed payload.
python3 - "$dest/guest/release" <<'PY'
import json, sys
from pathlib import Path
folder = Path(sys.argv[1])
m = json.loads((folder / 'MANIFEST.json').read_text())
script = Path('tools/guest-install.sh.in').read_text()
for name, key in [('PAYLOAD_BLOCKS', 'hostdisk_payload_blocks'), ('PAYLOAD_SHA256', 'hostdisk_payload_sha256'),
                  ('XNU_MAIN_SHA256', 'guest_metal_sha256'), ('M2V_SHA256', 'rust_runtime_sha256'),
                  ('VULKAN_SHA256', 'vulkan_loader_sha256'), ('BACKUP_TAG', 'backup_tag')]:
    script = script.replace('@@' + name + '@@', str(m[key] or ''))
if '@@' in script:
    raise SystemExit('Unrendered guest installer')
(folder / 'guest-install.sh').write_text(script)
PY
sh -n "$dest/guest/release/guest-install.sh"
mkdir "$dest/device-launch"
cp tools/device-launch/{bind-candidate.py,start.sh,boot-probe.sh,host-runtime.sh,bridge-runtime.sh,watch-iosurface-import.sh,pool-watch.sh} "$dest/device-launch/"
cd "$dest"
jq -n --arg s "$GITHUB_SHA" --arg c "$(cat SOURCE-REVISION)" --arg m "$(cat modules/SOURCE-REVISION)" \
    --arg k "$(cat kernel/SOURCE-REVISION)" --arg f "$(cat modules/KERNEL-REVISION)" --arg i "$(cat android/SOURCE-REVISION)" \
    '{installer:$s, components:$c, modules:$m, kernel:$k, fki:$f, image:$i}' > REVISIONS.json
if [[ -f INPUTS.json ]]; then
    jq -e --slurpfile inputs INPUTS.json 'to_entries | all(.key=="installer" or .key=="fki" or ($inputs[0][.key].source==.value))' REVISIONS.json
fi
printf '%s/%s/actions/runs/%s\n' "$GITHUB_SERVER_URL" "$GITHUB_REPOSITORY" "$GITHUB_RUN_ID" > INSTALLER-URL
sums() { find . -type f ! -path './SHA256SUMS' -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS; }
(cd kernel && sums)
(cd modules && sums)
(cd guest/release && sums)
sums
python3 -B prepare.py --check
