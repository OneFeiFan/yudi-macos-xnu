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
    args = parser.parse_args()
    try:
        apply_series(args.tree.resolve(), sorted(args.patches.resolve().glob('*.patch')))
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc))
