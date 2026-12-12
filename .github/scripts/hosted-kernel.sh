#!/usr/bin/env bash
set -euo pipefail
export DVM_ROOT=$PWD
export XNULINUX_SRC="$GITHUB_WORKSPACE/yudi/source/xnulinux"
export YUDI_KC_BUILD_ONLY=1
git config --global user.name 'CI build'
git config --global user.email 'ci@users.noreply.github.com'
mkdir -p out/kc
python3 -B "$GITHUB_WORKSPACE/yudi/tools/get-stock-kc.py" --fetch out/kc/kc27.bin
test -s out/kc/kc27.bin
python3 scripts/setup-env.py toolchain
python3 scripts/setup-env.py x12377
python3 scripts/setup-env.py sources --part kernel
bash "$XNULINUX_SRC/scripts/vm-xnu-rebuild.sh"
python3 "$GITHUB_WORKSPACE/yudi/.github/scripts/pack-kernel.py"
(cd dist && find . -type f ! -name SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)
