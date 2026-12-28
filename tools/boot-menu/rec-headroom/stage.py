#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Project the REC-only producer guard onto a fresh B13 host build input."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
GPU = Path('source/xnulinux/gpu')
MEMORY = GPU/'xnu-cpu-metal/src/m2v-vendor-local/crates/metal2vulkan-runtime/src/memory.rs'
BEFORE = 'c7a8dd6c048380c530c8ade0c174251c12293faded3c4ead497210132e4d4303'
REV = 'd9236a8a11d3b90a1aa27b54e2d74d3891c4d2e5'
READY = 'b78df557f7c4d2c57333d1c1948d1d67e84d1b7d9679cecb195393c6b3358b6c'
SIGNATURE = '    fn keep_ahead(&mut self, pool: (Holds, u32), bytes: u64) {\n'
GUARD = '''        // Only this producer queues without a waiter. Never cancel a queued job:
        // an arriving placement may already depend on it (see wait_for).
        if cfg!(target_os = "linux") && option_env!("YUDI_REC_DEFER_AHEAD") == Some("1") {
            return;
        }
'''


def project(data):
    if sha256(data).hexdigest() != BEFORE:
        raise ValueError('unreviewed B13 memory source')
    text = data.decode()
    for token in (SIGNATURE, 'Readying::start(making, pool, lacking.into(), None)',
                  'queue(making, &lacking, false)', 'queue(making, &[least], true)',
                  'Readying::start(making, pool, sizes, need)'):
        if text.count(token) != 1:
            raise ValueError('unexpected producer layout')
    return text.replace(SIGNATURE, SIGNATURE + GUARD).encode()


def stage(dest):
    if ROOT/'out' not in dest.parents or dest.resolve() != dest or os.path.lexists(dest):
        raise ValueError('choose a fresh path beneath out/')
    prepare = runpy.run_path(str(ROOT/'tools/gpu-b13/prepare.py'))
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        draft = Path(tmp)/'staged'
        prepare['prepare'](draft, loans=True)
        host = draft/GPU/'xnu-m2v-remote/build-host.sh'
        if ('rev='+REV) not in host.read_text().splitlines():
            raise ValueError('upstream revision changed')
        path = draft/MEMORY
        result = project(path.read_bytes())
        path.write_bytes(result)
        proof = dict(schema='rec-defer-ahead-v1', source=str(MEMORY), before=BEFORE,
                     after=sha256(result).hexdigest(), upstream=REV, ready=READY,
                     build_host=sha256(host.read_bytes()).hexdigest(), fki_loans=True,
                     compile_opt_in='YUDI_REC_DEFER_AHEAD=1', deployed=False)
        if os.path.lexists(dest):
            raise ValueError('destination appeared')
        draft.rename(dest)
    return proof


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('destination', type=Path)
    print(json.dumps(stage(parser.parse_args().destination.absolute()), sort_keys=True))
