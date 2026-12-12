#!/usr/bin/env bash
# Use fresh artifacts on dispatch, or the exact three reviewed archives on push.
set -euo pipefail
source_dir=$(realpath "$1")
mkdir "$2"
dest=$(realpath "$2")
parts=(yudi-device-kit yudi-fki-5.10.272-modules yudi-guest-kernel-arm64e)
for name in "${parts[@]}"; do
    (cd "$source_dir/$name" && sha256sum --strict --quiet -c SHA256SUMS)
done
cp -R "$source_dir/yudi-device-kit/." "$dest/"
cp -R "$source_dir/yudi-fki-5.10.272-modules/." "$dest/modules/"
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
    --arg k "$(cat kernel/SOURCE-REVISION)" --arg f "$(cat modules/KERNEL-REVISION)" \
    '{installer:$s, components:$c, modules:$m, kernel:$k, fki:$f}' > REVISIONS.json
if [[ -f INPUTS.json ]]; then
    jq -e --slurpfile inputs INPUTS.json 'to_entries | all(.key=="installer" or .key=="fki" or ($inputs[0][.key].source==.value))' REVISIONS.json
fi
printf '%s/%s/actions/runs/%s\n' "$GITHUB_SERVER_URL" "$GITHUB_REPOSITORY" "$GITHUB_RUN_ID" > INSTALLER-URL
sums() { find . -type f ! -path './SHA256SUMS' -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS; }
(cd kernel && sums)
(cd guest/release && sums)
sums
python3 -B prepare.py --check
