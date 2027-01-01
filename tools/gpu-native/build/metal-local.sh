#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Reproduce the REC macOS plugin with pre-fetched, local inputs.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../../.."
: "${SDK:?MacOSX26.1.sdk}" "${PREFIX:?ld64 956.6 toolchain}" "${SIGN:?rcodesign 0.29}" "${GLSLANG:?glslang bin directory}"
test "$#" = 3 || test "$#" = 4 || { echo 'usage: metal-local.sh NEW_OUTPUT TURNIPMETAL INPUTS [BASE_BUILD]' >&2; exit 2; }
SDK=$(realpath "$SDK")
PREFIX=$(realpath "$PREFIX")
SIGN=$(realpath "$SIGN")
GLSLANG=$(realpath "$GLSLANG")
T=$(realpath "$2")
inputs=$(realpath "$3")
base=
if [[ $# = 4 ]]; then base=$(realpath "$4/metal/out"); fi
test -d "$inputs/git/verified"
test "$(git -C "$T" rev-parse HEAD)" = 9800a18bd7751120d14d04333ea1735c7b4d87b3
git -C "$inputs/git/verified" cat-file -e '410402205e4a54f6b596f30afbfa48903b2a574b^{commit}'
test "$(sha256sum "$SDK/SDKSettings.json" | cut -d' ' -f1)" = 5129596158c8ed65953feb9f40eac98e74c8e4fcf5acb5629a0642f3f65663ff
test "$(sha256sum "$PREFIX/bin/arm64-apple-darwin20.0.0-ld" | cut -d' ' -f1)" = a0752a108b884d599874e9e5781739f56cc60896af069bad0fe17bffba7b9e17
mkdir -m700 "$1"
D=$(realpath "$1")
M="$D/metal"
mkdir -p "$M/inputs/git"
git clone -q --no-checkout --no-hardlinks "$T" "$M/TurnipMetal"
git -C "$M/TurnipMetal" checkout -q --detach 9800a18bd7751120d14d04333ea1735c7b4d87b3
git -C "$M/TurnipMetal" apply "$PWD/tools/gpu-native/turnipmetal/a730.patch"
patch="$PWD/tools/gpu-native/turnipmetal/local-compiler.patch"
test -s "$patch"
git -C "$M/TurnipMetal" apply --check "$patch"
git -C "$M/TurnipMetal" apply --numstat "$patch" | awk -F '\t' '
  $3 !~ /^driver\/[[:alnum:]_.\/-]+$/ {bad=1}
  END {exit (bad || !NR)}'
git -C "$M/TurnipMetal" apply "$patch"
if [[ "${YUDI_STAGE_CACHE:-1}" == 1 ]]; then
    cache="$PWD/tools/gpu-native/turnipmetal/cache"
    git -C "$M/TurnipMetal" apply "$cache/stage-cache.patch"
    cp "$cache/StageCache.h" "$M/TurnipMetal/driver/"
fi
packet="$PWD/tools/gpu-native/turnipmetal/a730-packets.patch"
test "$(git -C "$M/TurnipMetal" apply --numstat "$packet" | cut -f3-)" = backend/record.cc
git -C "$M/TurnipMetal" apply "$packet"
layout="$PWD/tools/gpu-native/turnipmetal/linear-scanout.patch"
test "$(git -C "$M/TurnipMetal" apply --numstat "$layout" | cut -f3-)" = driver/Texture.mm
git -C "$M/TurnipMetal" apply "$layout"
ln -s "$inputs/git/verified" "$M/inputs/git/verified"
for p in cmake llvm third-party; do
    f=$p-21.1.8.src.tar.xz
    test -s "$inputs/$f"
    ln -s "$inputs/$f" "$M/inputs/$f"
done
P=$(realpath "$(command -v python3)")
PYROOT=$(python3 -c 'import sys; assert sys.version_info[:2]==(3,11);print(sys.base_prefix)')
mkdir -p "$M/out"/{backend,compiler,tmp} "$M/inputs/cache"
export LC_ALL=C.UTF-8
function metal_sandbox {
 bwrap \
   --die-with-parent --unshare-net \
   --ro-bind /usr /usr \
   --ro-bind /bin /bin \
   --ro-bind /lib /lib \
   --ro-bind /lib64 /lib64 \
   --ro-bind /etc /etc \
   --ro-bind "$HOME/.local" "$HOME/.local" \
   --ro-bind "$PREFIX" "$PREFIX" \
   --ro-bind "$SIGN" "$SIGN" \
   --ro-bind "$PYROOT" "$PYROOT" --dev /dev --proc /proc --tmpfs /tmp --tmpfs /opt --dir /opt/apple-toolchain/bin --symlink "$PREFIX/bin/arm64-apple-darwin20.0.0-ld" /opt/apple-toolchain/bin/aarch64-apple-darwin-ld --symlink "$SIGN" /opt/apple-toolchain/bin/rcodesign \
   --ro-bind "$GLSLANG" /glslang \
   --ro-bind "$SDK" /macos-sdk \
   --ro-bind "$M/TurnipMetal" /project --bind "$M/out" /build --bind "$M/inputs/cache" /cache --chdir /build \
   --setenv PATH "/glslang:/opt/apple-toolchain/bin:/usr/lib/llvm-21/bin:/usr/bin:/bin" \
   --setenv MACOS_SDK /macos-sdk \
   --setenv TOOLCHAIN 'llvm-21.1.8 ld64-956.6 sdk-5129596158c8ed65' \
   --setenv PYTHONDONTWRITEBYTECODE 1 \
   --setenv PYTHONHASHSEED 1 \
   --setenv ZERO_AR_DATE 1 \
   --setenv TMPDIR /build/tmp \
   --setenv CCACHE_DIR /cache \
   --setenv CCACHE_MAXSIZE 6G \
   --setenv JOBS "${JOBS:-8}" "$P" -B "$@"
}
if [[ -n "$base" ]]; then
    # Driver-only changes can reuse the locked A730 components.
    mkdir -p "$M/out/backend"/{driver,mesa}
    cp "$base/backend/driver/libadreno.a" "$M/out/backend/driver/"
    cp "$base/compiler/libMetalCompiler.dylib" "$M/out/compiler/"
    cp -a "$base/backend/mesa/include" "$M/out/backend/mesa/"
    (cd "$M/out"
     sha256sum -c <<'DIGEST'
f3757aac1e84df5f596bb84a97f2f2cc08ea771feebbbd023899df143d267632  compiler/libMetalCompiler.dylib
DIGEST
     cd backend/mesa/include
     test -z "$(find . -type l -print -quit)"
     sum=$(find . -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum | sha256sum)
     test "${sum%% *}" = 0065eebc432a9579c45e0a83c3685d503352c4604386c5624110b4863fa7294f)
    backend_sha=$(sha256sum "$M/out/backend/driver/libadreno.a" | cut -d' ' -f1)
    if [[ "$backend_sha" = 7e40c08b7ee8c61f73b28500b611663aa3da833bc61f4304c1d5f4bd20097ad7 ]]; then
        # This archive already contains the A730 timestamp correction.
        test "$(sha256sum "$packet" | cut -d' ' -f1)" = 977bf3888e5fbe288146f950fbb1e8722fdbb28997077dd98a90a4eb62a1dbb2
    else
    test "$backend_sha" = 8f1ee92743f4b05e9d542f057e48146c0ae3b553ac11df8650507c54630dd857
    # One driver-side translation unit changed. Re-create the Mesa source from
    # the pinned tree and replay its original Darwin compile command. The old
    # archive, generated headers and compile database stay untouched.
    cp -a "$base/backend/build-driver" "$M/out/backend/"
    cp "$base/backend/builtin_shaders.h" "$M/out/backend/"
    python3 -IB - "$M" <<'PY'
import sys,runpy
from pathlib import Path
m=Path(sys.argv[1])
d=runpy.run_path(str(m/'TurnipMetal/tools/metal_backend.py'))
d['prepare'](m/'inputs/git/verified', m/'out/backend/mesa')
PY
    metal_sandbox - <<'PY'
from pathlib import Path
import sys,hashlib,json,os,shlex,subprocess as sp
os.chdir('/build/backend/build-driver')
ar='/usr/lib/llvm-21/bin/llvm-ar'
lib=Path('../driver/libadreno.a')
db=Path('compile_commands.json').read_bytes()
if hashlib.sha256(db).hexdigest()!='6afade7cf3166f4340fe8ab3e346f94f334742fba283461a29c44545b6aa469b':
    sys.exit('different Mesa flags, use a clean build')
src='../mesa/src/freedreno/vulkan/darwin/backend/record.cc'
[unit]=[v for v in json.loads(db) if v['file']==src]
assert Path(src).read_bytes()==Path('/project/backend/record.cc').read_bytes()
obj=Path(unit['output'])
def member(): return sp.check_output([ar,'p',lib,obj.name])
original=member()
assert original==obj.read_bytes()
sp.run(shlex.split(unit['command']),check=True)
assert obj.read_bytes()!=original
sp.run([ar,'rcsD',lib,obj],check=True)
assert member()==obj.read_bytes()
print('backend archive',hashlib.sha256(lib.read_bytes()).hexdigest())
PY
    fi
else
python3 -IB - "$M" <<'PY'
import sys,runpy
from pathlib import Path
m=Path(sys.argv[1])
d=runpy.run_path(str(m/'TurnipMetal/tools/metal_backend.py'))
store=m/'out/backend/store'
d['fetch'](store,m/'inputs/git/verified')
d['prepare'](store,m/'out/backend/mesa')
runpy.run_path(str(m/'TurnipMetal/tools/build'))['unpack_llvm'](m/'inputs',m/'out/compiler/llvm')
PY
JOBS=6 metal_sandbox /project/tools/metal_backend.py >"$D/backend.log" 2>&1 || { tail -20 "$D/backend.log"|cut -c1-142;exit 2; };tail -3 "$D/backend.log"
JOBS=8 metal_sandbox /project/tools/metal_compiler.py >"$D/compiler.log" 2>&1 || { grep -m4 -E 'error:|error |ld: |ERROR:' "$D/compiler.log"|cut -c1-168 || tail -6 "$D/compiler.log"|cut -c1-119;exit 2; };tail -2 "$D/compiler.log"
fi
JOBS=12 metal_sandbox /project/tools/metal_driver.py --vulkan /build/backend/mesa/include --backend /build/backend/driver/libadreno.a --compiler /build/compiler/libMetalCompiler.dylib --output /build >"$D/driver.log" 2>&1 || { head -13 "$D/driver.log"|cut -c1-167;exit 2; }
tail -3 "$D/driver.log"|cut -c1-131
if [[ -z "$base" ]]; then
JOBS=10 metal_sandbox /project/tools/metal_programs.py /build/programs >"$D/programs.log" 2>&1 || { head -9 "$D/programs.log"|cut -c1-148;exit 3; }
tail -2 "$D/programs.log"
fi
python3 -IB - "$D" "$SDK" <<'PY'
from pathlib import Path
import sys,runpy,json,tarfile,gzip,hashlib,subprocess as sp
d,sdk=map(Path,sys.argv[1:]);p=d/'metal/TurnipMetal';dest=d/'metal/out';bundle=dest/'TurnipMetal.bundle'
fn=runpy.run_path(str(p/'tools/build'))
pin=runpy.run_path(str(p/'tools/metal_backend.py'))['PIN']
lock=fn['record'](bundle,pin,sdk,'bwrap-llvm21.1.8-ld64-956.6')
lock.update(yudi_patch=fn['digest'](Path('tools/gpu-native/turnipmetal/a730.patch')))
import re
lock['chips']=re.findall(r'chipID\s*=\s*(0x[0-9a-f]+)',(p/'shader_abi.h').read_text())
assert lock['chips']==['0x07030002'],lock['chips']
lock.update(local_compiler_patch=fn['digest'](Path('tools/gpu-native/turnipmetal/local-compiler.patch')))
lock.update(packet_patch=fn['digest'](Path('tools/gpu-native/turnipmetal/a730-packets.patch')))
lock.update(linear_patch=fn['digest'](Path('tools/gpu-native/turnipmetal/linear-scanout.patch')))
if (p/'driver/StageCache.h').is_file():
    cache=Path('tools/gpu-native/turnipmetal/cache')
    lock.update(stage_patch=fn['digest'](cache/'stage-cache.patch'),
                stage_header=fn['digest'](p/'driver/StageCache.h'))
assert len(lock['files'])==5
(dest/'TurnipMetal.json').write_text(json.dumps(lock,indent=2,sort_keys=True)+'\n')
print('record',lock['gpu_abi'],lock['turnipmetal'],lock['chips'])
with (d/'metal.tgz').open('xb') as b,gzip.GzipFile(fileobj=b,filename='',mtime=0,mode='wb') as gz,tarfile.open(fileobj=gz,mode='w',format=tarfile.USTAR_FORMAT) as t:
 for path in sorted(bundle.rglob('*')):
    if path.is_dir():continue
    assert path.is_file() and not path.is_symlink()
    info=t.gettarinfo(str(path),arcname=str(path.relative_to(dest)))
    info.mtime=0;info.uid=info.gid=0;info.uname='root';info.gname='wheel';info.mode=0o755 if info.mode&0o111 else 0o644
    with path.open('rb') as f:t.addfile(info,f)
expected=json.loads(Path('tools/gpu-native/launch/metal-lock.json').read_text())
if lock!=expected['build'] or fn['digest'](d/'metal.tgz')!=expected['archive']:
    print('CANDIDATE_ONLY: different build, not approved for packaging')
    if __import__('os').environ.get('YUDI_METAL_CANDIDATE') != '1':
        sys.exit('Review signing receipts before changing any pins.')
print('archive',fn['digest'](d/'metal.tgz'))
PY
