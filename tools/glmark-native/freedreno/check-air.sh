#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Offline replay of our two CGL probe stages. Not a hardware acceptance test.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
air=$(realpath "${1:?path to pinned metal2vulkan-air}")
log=$(realpath "${2:?complete CGL probe stderr with YUDI_CGL_IR_TRACE=1}")
out=$(realpath -m "${3:?new local scratch directory}")
fingerprint=$(cd "$air"; find src -name '*.rs' -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum)
test "${fingerprint%% *}" = 84529a0ac86cee3e10bb0ed1682c13e870b6fe09640174ae40e233efa4bb172b
mkdir -m700 "$out"
cd "$out"
python3 -B - "$log" <<'PY'
from pathlib import Path
import sys
s=Path(sys.argv[1]).read_text()
for i in (0,1):
    tag=f'XCM GLIR dump-start stage={i}\n'
    end=f'XCM GLIR dump-end stage={i}'
    if tag not in s or end not in s.split(tag,1)[1]:
        raise ValueError(f'missing complete shader stage {i}')
    Path(f'probe{i}.ll').write_text(s.split(tag,1)[1].split(end,1)[0])
PY
cp -a "$air/src" .
mkdir -p src/bin
cp "$src/check-air.rs" src/bin/
cat > Cargo.toml <<'END'
[package]
name="metal2vulkan-air"
version="0.2.0"
edition="2021"
[dependencies]
sha2={version="=0.11.3",default-features=false}
[features]
serde=[]
END
cp "$src/check-air.lock" Cargo.lock
cargo +1.100.0 build --locked --offline -j 3 --bin check-air
"${CXX:-c++}" -std=c++17 -O2 -I"$src" -x c++ -o normalize - <<'END'
#include "gld-metadata.h"
#include <iostream>
#include <iterator>
int main() {
    std::string s{std::istreambuf_iterator<char>{std::cin},{}};
    if (!xcmGLMetadata(s)) return 1;
    std::cout << s;
}
END
for i in 0 1; do
    ./normalize <"probe$i.ll" >"norm$i.ll"
    llvm-as-14 "norm$i.ll"
done
target/debug/check-air norm0.bc norm1.bc
