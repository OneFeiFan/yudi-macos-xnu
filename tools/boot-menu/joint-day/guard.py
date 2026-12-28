#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild only the desktop runtime against the exact installed joint-day recovery."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil

HERE = Path(__file__).resolve().parent
PKG = runpy.run_path(str(HERE/'build.py'))
CACHE, KIT, MENU, require, sha = (PKG[k] for k in ('CACHE', 'KIT', 'MENU', 'require', 'sha'))
REC = '2150dc81f94d494bb4d0fd95113f69c0eb6aa9bc8e9c9a6fc7108a877343c078'
BEFORE = 'ca5ff38eec72bd141098fad871e4d7a058aaab27af6eb9192dc5e3d7599e5587'
INSTALLER = '5a0cdfece0f6d43483f5c117a8a12b61b8af72e1653fdae280344565f55d399e'
MEMORY = 'e299fe662b1dc82d2336f6077c08327219070cbe422f873d4f220850d733b4ad'
PROJECTION = '484eb34eeeafb3b80b234113dd611ad0154ced10cc4810cc4b2a421b5de5bcee'
# This is inserted in the final probe, immediately after yudi_fki_budget.
# Keep 4 GiB free at handoff, including at least 3 GiB outside free CMA.
# The 256 MiB transient allowance is separate. Do not count reclaimable file pages.
GUARD = """if [ "$1" = desktop ]; then
    rec_cma_kb=0
    while read -r key amount unit extra; do
        [ "$key" = CmaFree: ] || continue
        case "$amount" in ''|*[!0-9]*|?????????*) fail "bad CmaFree" ;; esac
        [ "$unit" = kB ] && [ -z "$extra" ] || fail "bad CmaFree unit"
        rec_cma_kb=$amount
        break
    done < /proc/meminfo || fail "read CmaFree"
    host_guard=$(( (rec_cma_kb + 1023) / 1024 + 3072 ))
    if [ "$host_guard" -lt 4096 ]; then host_guard=4096; fi
    rec_goal=$(( (free_kb / 1024 - host_guard - 256) / 256 * 256 ))
    if [ "$rec_goal" -gt 9216 ]; then rec_goal=9216; fi
    ram=$((rec_goal - {boot // (UNIT * M) * UNIT}))
    echo "FKI_REC_GUARD free_kb=$free_kb cma_kb=$rec_cma_kb host_guard_mb=$host_guard target_mb=$rec_goal"
    if [ "$ram" -lt "$ram_min" ]; then fail "insufficient free RAM for REC desktop"; fi
    echo "FKI_REC boot_bytes={boot} margin_mb=256 ram_mb=$ram"
fi
"""


HOME_INSTALLER = '1a51c5a6b10e052ab06f62ff986bb7eda658d4b2a0dfe6534c0df8ed9e93921e'


def apply(kit, reclaim=False, *, home=False):
    path = kit/MENU/'rec-memory.py'
    seal = kit/'SHA256SUMS'
    require(not home or reclaim, 'home requires the full reclaim policy')
    require(sha(seal) == (HOME_INSTALLER if home else INSTALLER) and sha(path) == MEMORY, 'unexpected desktop tuner')
    files = PKG['inventory'](kit)
    label = path.relative_to(kit).as_posix()
    def manifest():
        return ''.join(f'{v}  ./{k}\n' for k, v in sorted(files.items()))
    require(seal.read_text() == manifest(), 'installer inventory mismatch')
    code = path.read_text()
    start = code.index('    # Mirror proposed_ram')
    end = code.index('"""\n', code.index('    echo "FKI_REC boot_bytes=', start))
    code = code[:start]+'    return f"""'+GUARD+code[end:]
    compile(code, str(path), 'exec')
    path.write_text(code)
    files[label] = sha(path)
    delta = {label: files[label]}
    if reclaim:
        helper = 'device-launch/capture-startup-kernel.sh'
        require(files[helper] == '023c701d525416ba03ae14f6495f324de3192a1728980628be452e034b31cbaf',
                'unknown recovery kernel reader')
        capture = (kit/helper).read_text()
        anchor = "    printf 'KERNEL_CAPTURE lifetime=recovery"
        require(capture.count(anchor) == 1, 'unknown REC ready handshake')
        snippet = (HERE/'reclaim.sh').read_text()
        (kit/helper).write_text(capture.replace(anchor, snippet+anchor))
        files[helper] = delta[helper] = sha(kit/helper)
    seal.write_text(manifest())
    return delta


def build(args):
    base = args.joint
    require(PKG['ROOT']/'out' in args.output.parents and args.output.resolve() == args.output,
            'use a fresh destination below out/')
    with CACHE['fresh'](args.output) as dest:
        inputs, kit, image = dest.parent/'inputs', dest/'installer', dest/'image'
        require(sha(base/'image/recovery.img') == REC and sha(base/'installer/SHA256SUMS') == INSTALLER,
                'wrong installed pair')
        meta = CACHE['unpack'](args.cache, args.sha256, inputs)
        require(sha(inputs/'desktop/kc.bin') == CACHE['KC'], 'wrong desktop')
        shutil.copytree(base/'installer', kit)
        delta = apply(kit, args.reclaim)
        shutil.copytree(base/'image', image)
        projection = inputs/'projection'
        # Recreate the exact switch projection using the original transform.
        parent = dest.parent/'origin'
        KIT['materialize'](parent, inputs/'components')
        for path in (parent/'rec-files/Yudi-Exchange.zip', projection/PKG['BUNDLE']):
            shutil.copyfile(kit/'rec-files/Yudi-Exchange.zip', path)
        runpy.run_path(str(HERE/'selection.py'))['apply'](parent, projection)
        require(sha(projection/'switch.json') == PROJECTION, 'wrong switch')
        print('guard applied', delta, flush=True)
        result = PKG['runtime'](kit, inputs, image, dest/'prepared', meta['binding'])
        require(not result['launcher'].startswith(BEFORE[:16]) and sha(image/'recovery.img') == REC,
                'guarded launcher or recovery mismatch')
        if args.reclaim:
            require(not result['launcher'].startswith('ecafab151ef281b9'), 'unguarded reader')
        schema = 'joint-reclaim-v1' if args.reclaim else 'joint-guard-v1'
        result.update(schema=schema, previous=BEFORE, recovery=REC, boot=PKG['BOOT'],
                      installer=sha(kit/'SHA256SUMS'), installer_delta=delta, kc=CACHE['KC'],
                      paired=True, deployed=False, selector=PKG['SELECT'])
        PKG['write'](dest/'build.json', CACHE['encode'](result))
        print('sealed', result['launcher'], result['archive'])


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('cache', 'joint', 'output'):
        parser.add_argument('--'+name, type=lambda s: Path(s).absolute(), required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--reclaim', action='store_true')
    mode.add_argument('--offline-guard-only', dest='reclaim', action='store_false',
                      help='recreate failed RAM-only comparison for offline analysis')
    parser.add_argument('--sha256', required=True)
    build(parser.parse_args())
