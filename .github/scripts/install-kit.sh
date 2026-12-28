#!/usr/bin/env bash
# Fresh builds on dispatch, pinned builds plus the network job on candidate pushes.
set -euo pipefail
source_dir=$(realpath "$1")
mkdir "$2"
dest=$(realpath "$2")
parts=(yudi-device-kit yudi-fki-5.10.272-modules yudi-guest-kernel-arm64e)
for name in "${parts[@]}"; do
    (cd "$source_dir/$name" && sha256sum --strict --quiet -c SHA256SUMS)
done
mods="$source_dir/yudi-fki-5.10.272-modules"
test "$(cat "$mods/KERNEL-REVISION")" = 82bdfaa2874b02ff07b61e857a7db7f73cc58c2d
# Gate both historical builds and fresh external module builds against the same ABI.
awk 'NR==FNR {a[$2]=$1; next} $2 in a && a[$2]==$1 {delete a[$2]} END {exit(length(a)>0)}' \
    .github/abi/yudi-5.10.272.symvers "$mods/Module.symvers"
cp -R "$source_dir/yudi-device-kit/." "$dest/"
cp -R "$source_dir/yudi-fki-5.10.272-modules/." "$dest/modules/"
# Peer exports depend on the selected memory profile.
LC_ALL=C readelf -sW "$mods"/yudi_{dma16,scanout}.ko | \
  awk '$7=="ABS" && $8~/^__crc_/ {print "0x" substr($2,length($2)-7),substr($8,7)}' > "$dest/modules/peers.versions"
test -s "$dest/modules/peers.versions"
cp -R "$source_dir/yudi-guest-kernel-arm64e/." "$dest/kernel/"
if [[ "$GITHUB_EVENT_NAME" = push && "$GITHUB_REF" = refs/heads/main ]]; then
    cp .github/kit-inputs.json "$dest/INPUTS.json"
else
    for part in "$dest" "$dest/modules" "$dest/kernel"; do
        test "$(cat "$part/SOURCE-REVISION")" = "$GITHUB_SHA"
    done
fi
# Overlay updated, portable launcher templates on the checked binaries.
cp docs/DEVICE-KIT.md "$dest/README.md"
cp docs/UPGRADE.md "$dest/"
if [[ -d "$source_dir/network" ]]; then
    cp -R "$source_dir/network" "$dest/"
    sh -n "$dest/network/runtime.sh"
    readelf -h "$dest/network/xnu-net" | grep -q AArch64
    test -s "$dest/network/ld-linux-aarch64.so.1"
elif [[ "${GITHUB_ACTIONS:-}" == true ]]; then
    echo 'Missing guest networking build' >&2
    exit 1
fi
cp tools/installer/{yudi.py,guest_pair.py,kernel_release.py,updates.py,runtime_update.py,select-kit.sh,update-slot.sh,stop-guest.sh} "$dest/"
# Always bundle the module from this installer commit, even for pinned graphics.
python3 -B tools/build.py module --output "$dest/components/yudi-macos-magisk.zip"
sh -n "$dest/update-slot.sh"
sh -n "$dest/stop-guest.sh"
sh -n "$dest/select-kit.sh"
cp tools/prepare-kit.py "$dest/prepare.py"
cp tools/disk_layout.py "$dest/disk_layout.py"
python3 -B tests/test_disk_layout.py
cp tools/device-launch/stage-kit.sh "$dest/stage-kit.sh"
cp tools/device-launch/install-kit-guest.sh "$dest/install-kit-guest.sh"
sh -n "$dest/install-kit-guest.sh"
sh -n "$dest/stage-kit.sh"
cp tools/assemble-kernel.py "$dest/kernel/"
cp tools/get-stock-kc.py tools/build-guest-trustcache.py "$dest/kernel/"
if [[ "$GITHUB_EVENT_NAME" == local-offline ]]; then
    # Only the private local assembler provides this directory. Never ship it.
    test "${GITHUB_ACTIONS:-}" != true
    test "$(uname -m)" = x86_64
    install -m755 "$source_dir/offline/lzfse-linux-x86_64" "$dest/kernel/"
    cp "$source_dir/offline/LZFSE-LICENSE" "$dest/kernel/"
    python3 -IB - "$source_dir/offline" "$dest" <<'PYLOCAL'
from pathlib import Path
import runpy, sys, tempfile
inputs, kit = map(Path, sys.argv[1:])
recipe = runpy.run_path(str(kit / 'guest_pair.py'))
with tempfile.TemporaryDirectory() as tmp:
    output = Path(tmp)
    recipe['generate'](kit, recipe['stock'](inputs, True), output)
    for name in ('trustcache.bin', 'trustcache-manifest.json'):
        if (output / name).read_bytes() != (inputs / name).read_bytes():
            raise SystemExit('Offline guest pair differs from the verified input: ' + name)
    (kit / 'guest/release/trustcache-manifest.json').write_bytes((output / 'trustcache-manifest.json').read_bytes())
PYLOCAL
else
    # Build Apple's BSD-licensed decoder on the runner. Never ship the original KC.
    lzfse_rev=e634ca58b4821d9f3d560cdc6df5dec02ffc93fd
    decoder=$(mktemp -d)
    trap 'rm -rf -- "$decoder"' EXIT
    curl --fail --silent --show-error --location --proto '=https' --retry 3 --max-time 90 \
        "https://codeload.github.com/lzfse/lzfse/tar.gz/$lzfse_rev" -o "$decoder/source.tar.gz"
    echo "ca98aa6644d44500e3315858daa747ce15bd06d49e3edb12a5458e5525e8ebdb  $decoder/source.tar.gz" | sha256sum -c -
    tar -xzf "$decoder/source.tar.gz" -C "$decoder"
    src="$decoder/lzfse-$lzfse_rev"
    test "$(uname -m)" = x86_64
    cc -O2 -DNDEBUG "$src"/src/*.c -o "$dest/kernel/lzfse-linux-x86_64"
    cp "$src/LICENSE" "$dest/kernel/LZFSE-LICENSE"
    # Rebuild the exact selected guest pair in disposable storage.
    # Only public metadata and the installer recipe are included in the ZIP.
    python3 -I -B "$dest/guest_pair.py"
fi
test -s "$dest/guest/release/trustcache-manifest.json"
test -z "$(find "$dest" -type f \( -name trustcache.bin -o -name 'StaticTrustCache*.bin' -o -name kc.bin \) -print -quit)"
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
cp tools/device-launch/{bind-candidate.py,start.sh,boot-probe.sh,fki-budget.sh,host-runtime.sh,bridge-runtime.sh,capture-startup-kernel.sh,watch-iosurface-import.sh,pool-watch.sh} "$dest/device-launch/"
# Only the B13 loans kit can accept an independent recovery pair.
if [[ $(jq -r '.memory_profile // "contiguous"' "$dest/kernel/kernel.json") == fki-loans-v1 ]]; then
    python3 -B tools/boot-menu/package-pair.py "$dest/rec"
    # Ship the optional one-shot meter. Preparing a default kit never enables it.
    if [[ ${GITHUB_ACTIONS:-} == true || ${YUDI_REC_CACHE_BUILD:-0} == 1 ]]; then
        bash "$dest/rec/tools/boot-menu/memory/build.sh" "$dest/rec-memory"
    fi
    python3 -B tools/boot-menu/locale/pack.py "$dest/Yudi-Start.zip"
    # Local historical rebuilds may predate these outputs. Never quietly
    # publish an incomplete Actions artifact or consume only one half.
    if [[ ${GITHUB_ACTIONS:-} == true || -e "$source_dir/rec-host" || -e "$source_dir/rec-station" || -e "$source_dir/rec-wlan-module" || -e "$source_dir/rec-files" || -e "$source_dir/rec-onboard" ]]; then
        python3 -B tools/boot-menu/rec-radio.py pair "$source_dir/rec-host" \
            "$source_dir/rec-station" "$dest" "$dest/rec-radio"
        if [[ ${GITHUB_ACTIONS:-} == true || -e "$source_dir/rec-wlan-module" || -e "$source_dir/rec-files" || -e "$source_dir/rec-onboard" ]]; then
            python3 -IB tools/boot-menu/rec-wlan.py pair "$source_dir/rec-wlan-module" \
                "$source_dir/rec-station" "$dest" "$dest/rec-wlan"
            if [[ ${GITHUB_ACTIONS:-} == true || -e "$source_dir/rec-files" || -e "$source_dir/rec-onboard" ]]; then
                python3 -IB tools/boot-menu/rec-files.py "$dest" --build "$source_dir/rec-files"
                if [[ ${GITHUB_ACTIONS:-} == true || -e "$source_dir/rec-onboard" ]]; then
                    python3 -IB tools/boot-menu/files/onboard/kit.py "$dest" --build "$source_dir/rec-onboard"
                fi
            fi
        fi
    fi
fi
cd "$dest"
jq -n --arg s "$GITHUB_SHA" --arg c "$(cat SOURCE-REVISION)" --arg m "$(cat modules/SOURCE-REVISION)" \
    --arg k "$(cat kernel/SOURCE-REVISION)" --arg f "$(cat modules/KERNEL-REVISION)" \
    '{installer:$s, components:$c, modules:$m, kernel:$k, fki:$f}' > REVISIONS.json
if [[ -f INPUTS.json ]]; then
    jq -e --slurpfile inputs INPUTS.json 'to_entries | all(.key=="installer" or .key=="fki" or ($inputs[0][.key].source==.value))' REVISIONS.json
fi
if [[ "$GITHUB_EVENT_NAME" == local-offline ]]; then
    printf 'Local Git tree %s (offline, not an Actions release)\n' "$GITHUB_SHA" > INSTALLER-URL
else
    printf '%s/%s/actions/runs/%s\n' "$GITHUB_SERVER_URL" "$GITHUB_REPOSITORY" "$GITHUB_RUN_ID" > INSTALLER-URL
fi
sums() { find . -type f ! -path './SHA256SUMS' -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS; }
(cd kernel && sums)
(cd modules && sums)
(cd guest/release && sums)
sums
python3 -B prepare.py --check
