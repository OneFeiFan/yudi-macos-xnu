#!/usr/bin/env bash
set -euo pipefail
export DVM_ROOT=$PWD
export XNULINUX_SRC="$GITHUB_WORKSPACE/yudi/source/xnulinux"
export YUDI_KC_BUILD_ONLY=1
git config --global user.name 'CI build'
git config --global user.email 'ci@users.noreply.github.com'
python3 scripts/setup-env.py sources --part inputs
profile=configs/macos-27.2-26B123.json
python3 scripts/macos-inputs.py --profile "$profile" --output out/kc/metadata
python3 scripts/macos-fetch-member.py KernelCache --profile "$profile" \
  --inventory out/kc/metadata/identities.json --identity vma2macosap --output-dir out/kc
toolchains/ipsw/ipsw img4 im4p extract -o out/kc/kc27.bin out/kc/kernelcache.release.vma2
test -s out/kc/kc27.bin
python3 scripts/setup-env.py toolchain
python3 scripts/setup-env.py x12377
python3 scripts/setup-env.py sources --part kernel
bash "$XNULINUX_SRC/scripts/vm-xnu-rebuild.sh"
python3 "$GITHUB_WORKSPACE/yudi/.github/scripts/pack-kernel.py"
(cd dist && find . -type f ! -name SHA256SUMS -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > SHA256SUMS)
