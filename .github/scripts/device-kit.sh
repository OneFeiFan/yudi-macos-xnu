#!/usr/bin/env bash
# Combine only named artifacts from this workflow run. No device files are read.
set -euo pipefail
root=$(realpath "$1")
printf '%s\n' '# yudi 图形与应用子包' '' '完整安装请在 GitHub Actions 的 Build yudi installation kit 中下载 yudi-install-kit。本子包只含图形组件和应用，不包括内核模块、访客内核和设备绑定工具。' > "$root/README.md"
cd "$root"
for part in host guest guest/release; do
    (cd "$part" && sha256sum --strict -c SHA256SUMS)
done
test "$(tar xOf host/yudi-host-runtime-linux-arm64.tar.gz ./SOURCE-REVISION)" = "$GITHUB_SHA"
test -s components/anland-daemon-linux-arm64.tar.gz
gzip -t components/anland-daemon-linux-arm64.tar.gz
unzip -tq components/yudi-macos-magisk.zip
apk=(anland/*.apk)
test "${#apk[@]}" = 1
unzip -tq "${apk[0]}"
python3 - <<'PY'
import hashlib, json, pathlib
root = pathlib.Path("guest")
manifest = json.loads((root/"release/MANIFEST.json").read_text())
for name, key in [("XnuCpuMetal-arm64e.bundle.tar.gz", "bundle_archive_sha256"),
                  ("release/yudi-payload.img", "hostdisk_payload_sha256")]:
    with (root/name).open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != manifest[key]:
            raise SystemExit(f"Manifest mismatch: {name}")
PY
printf '%s\n' "$GITHUB_SHA" > SOURCE-REVISION
printf '%s/%s/actions/runs/%s\n' "$GITHUB_SERVER_URL" "$GITHUB_REPOSITORY" "$GITHUB_RUN_ID" > BUILD-URL
find . -type f ! -path './SHA256SUMS' -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS
sha256sum --strict --check SHA256SUMS
