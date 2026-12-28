#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project the optional FKI range allocator onto a fresh pinned ACK export."""
from hashlib import sha256
from pathlib import Path
import json
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
COMMIT = '82bdfaa2874b02ff07b61e857a7db7f73cc58c2d'
TREE = '184047967221470b04117d2280283edbbb1ad917'
LOCK = {
    'drivers/fki/fki_main.c': 'a9f41bc2bff0283188fed283e8efa2b94ccb3d32804222df9063eeac31f61f60',
    'include/linux/fki.h': '330b6818570fd95d6bde479689138784dd6d3a7655ff82ae0d04fd0a7ce594c3',
    'android/abi_gki_aarch64_fki': '8f6929644c39adb3ab01bbd74002d7d146913272dfa4579809e675f1e492c470',
    'mm/page_alloc.c': 'b932b5fa05965a8570526f6439c859cb8a09c7311046469918aa812b9c11cd51',
    'mm/page_isolation.c': '8435ec2753a357c04aff1bef95e058a500925de23aecdfb2d367e780f43e256e',
}
PROTO = 'int fki_contig_fill(fki_u64 start, fki_u64 limit, fki_u64 reserve, struct fki_region *r);\n'


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def prepare(root):
    root = root.resolve(strict=True)
    check(root.is_relative_to(ROOT/'out') and root.name == 'src', 'need fresh out/.../src')
    base = root/'common'
    check((root/'SOURCE-REVISION').read_text().strip() == COMMIT and
          (root/'source-tree').read_text().strip() == TREE, 'wrong FKI source')
    check(not (base/'.git').exists() and (base/'.scmversion').is_file() and
          not (root.parent/'out').exists(), 'need an unused prepared export')
    new = base/'drivers/fki/fki_fill.h'
    check(not new.is_symlink() and not new.exists(), 'header already present')
    for name, expected in LOCK.items():
        f = base/name
        check(f.resolve()==f and f.stat().st_nlink==1 and digest(f)==expected, name)
    changes = [
        ('include/linux/fki.h', 'void fki_contig_free(struct fki_region *r);\n', PROTO),
        ('drivers/fki/fki_main.c', 'EXPORT_SYMBOL(fki_contig_free);\n', '\n#include "fki_fill.h"\n'),
        ('android/abi_gki_aarch64_fki', '  fki_contig_alloc\n', '  fki_contig_fill\n')
    ]
    result = {}
    for name, anchor, extra in changes:
        f = base/name
        text = f.read_text()
        check(text.count(anchor)==1, name)
        result[f] = text.replace(anchor,anchor+extra)
    result[new] = (HERE/'fki_fill.h').read_text()
    for f, value in result.items():
        f.write_text(value)
    return dict(commit=COMMIT,tree=TREE,inputs=LOCK,project=digest(Path(__file__)),
                changes={str(f.relative_to(base)):digest(f) for f in result})


if __name__=='__main__':
    print(json.dumps(prepare(Path(sys.argv[1])),indent=2,sort_keys=True))
