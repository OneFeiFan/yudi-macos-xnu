#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Stage the k27 patch series before updating a prepared source directory."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


def patch_in(root, patch, *options):
    # DVM can live in another repository or have an empty Git index.
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.parent))
    for key in ('GIT_DIR', 'GIT_INDEX_FILE', 'GIT_WORK_TREE', 'GIT_PREFIX'):
        env.pop(key, None)
    return subprocess.run(['git', 'apply', *options, str(patch)], cwd=root,
                          env=env, capture_output=True, text=True)


def apply_series(tree, series):
    files = set()
    for patch in series:
        for line in patch.read_text().splitlines():
            if not line.startswith(('+++ b/', '--- a/')):
                continue
            path = Path(line[6:].split('\t')[0])
            if path.is_absolute() or '..' in path.parts or (tree / path).resolve() != tree / path:
                raise ValueError(f'Unexpected patch path: {path}')
            files.add(path)
    if not files or not (tree / 'bsd/kern/kern_exec.c').is_file():
        raise ValueError('Expected k27 sources and a nonempty patch series')

    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp).resolve()
        for path in files:
            if (tree / path).is_file():
                (stage / path).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(tree / path, stage / path)

        # Reverse a contiguous installed prefix only in the scratch copy.
        # Replay it there too, so matching the final hunk alone never counts.
        prefix = 0
        for count in range(len(series), 0, -1):
            if patch_in(stage, series[count - 1], '--reverse', '--check').returncode == 0:
                prefix = count
                break
        for patch in reversed(series[:prefix]):
            result = patch_in(stage, patch, '--reverse')
            if result.returncode:
                raise ValueError(f'Inconsistent existing series at {patch.name}: {result.stderr}')
        for patch in series:
            result = patch_in(stage, patch, '--whitespace=error')
            if result.returncode:
                raise ValueError(f'Cannot apply {patch.name}: {result.stderr}')

        # No deletes in the yudi series. A failed checkout never implies a new file.
        if any(not (stage / path).is_file() for path in files):
            raise ValueError('Unexpected deletion in k27 patch series')
        # Reversing only today's hunks can leave retired code in an incremental tree.
        # Check the staged result before publishing any of the changed files.
        for name in ('kern_descrip.c', 'kern_exec.c', 'kern_mman.c'):
            source = stage / 'bsd/kern' / name
            if source.is_file() and b'linux64_amfi_off' in source.read_bytes():
                raise ValueError(f'Retired signing override in {name}. Use a clean k27 source tree.')
        changes = 0
        for path in sorted(files):
            dest = tree / path
            source = stage / path
            if dest.exists() and dest.read_bytes() == source.read_bytes():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=dest.parent) as target:
                candidate = Path(target) / 'updated'
                shutil.copy2(source, candidate)
                os.replace(candidate, dest)
            changes += 1
        print(f'k27: {prefix} existing patches, {len(series)} total, {changes} files updated')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tree', type=Path)
    parser.add_argument('patches', type=Path)
    parser.add_argument('--fki-extents', action='store_true',
                        help='Append the experimental linux64 disjoint RAM patch')
    args = parser.parse_args()
    try:
        tree = args.tree.resolve()
        patches = args.patches.resolve()
        series = sorted(patches.glob('*.patch'))
        arm = tree / 'osfmk/arm64/arm_vm_init.c'
        loans = os.environ.get("YUDI_FKI_LOANS", "0")
        if loans not in ("0", "1") or (loans == "1" and not args.fki_extents):
            raise ValueError("YUDI_FKI_LOANS=1 requires --fki-extents")
        guest = tree / "osfmk/vm/vm_resident.c"
        if loans != "1" and guest.is_file() and b"linux64/guest-service.h" in guest.read_bytes():
            raise ValueError("Loan peer installed. Use a clean tree to disable it.")
        if args.fki_extents:
            memory = patches.parent / 'fki-memory'
            series.extend([memory / '0001-linux64-exclude-unowned-ranges.patch',
                           memory / '0002-linux64-host-pages-in-holes.patch'])
            if loans == "1":
                series.append(memory / "guest-service.patch")
        elif arm.is_file() and b'linux64_fki_holes_v1' in arm.read_bytes():
            raise ValueError('FKI extents source detected. Use a clean standard build tree.')
        apply_series(tree, series)
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc))
