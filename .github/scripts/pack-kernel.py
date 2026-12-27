"""Export only source-built parts. Replay the final link outside the build tree."""
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
import tempfile

src = Path(os.environ['XNULINUX_SRC'])
root = Path.cwd()
dst = root / 'dist'
dst.mkdir()
drivers = 'XnuCPU XnuCpuMetal XnuDisk XnuDisplay XnuDrm XnuEAN XnuEthernet XnuInput'.split()


def copy(source, name):
    dest = dst / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)


# Keep the packer and the standalone assembler on the same streaming hash.
assembler = src.parents[1] / 'tools/assemble-kernel.py'
sha = runpy.run_path(str(assembler))['sha']


copy('out/k27/kernel-k27.macho', 'kernel-k27.macho')
copy('k27/segaddrs.json', 'k27/segaddrs.json')
for name in drivers:
    spec = src / 'kexts' / name / (name + '.json')
    copy(spec, 'drivers/' + name + '.json')
    index = Path(json.loads(spec.read_text())['objects'])
    objects = []
    for obj in json.loads(index.read_text()):
        obj = Path(obj).resolve()
        obj.relative_to((root / index.parent).resolve())
        rel = index.parent / obj.name
        copy(obj, rel)
        objects.append(str(rel))
    if not objects:
        raise SystemExit('No compiled objects for ' + name)
    (dst / index).write_text(json.dumps(objects) + '\n')
for script in ['kc-build.py', 'kc_reloc.py', 'kc_native.py', 'fileset_kc.py']:
    copy('scripts/' + script, 'scripts/' + script)
for patch in ['kc-compact-prelink.patch', 'kc-preserve-checks.patch']:
    subprocess.run(['git', 'apply', '--whitespace=error', src / 'scripts' / patch],
                   cwd=dst, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(root)), check=True)
copy(src / 'scripts/verify-hosted-kc.py', 'scripts/verify-hosted-kc.py')
copy(assembler, 'assemble-kernel.py')
disk = re.search(r'^DI_KEXTS="(com\.apple\.driver\.DiskImages[^"]*)"$',
                 Path('k27/try.sh').read_text(), re.M)
if not disk:
    raise SystemExit('Unknown DiskImages layout')
stock = root / 'out/kc/kc27.bin'
metadata = {
    'dvm': 'https://github.com/Droid-VM/macOS-DroidVM/tree/' + os.environ['DVM_REVISION'],
    'source': os.environ['GITHUB_SHA'],
    'stock_sha256': sha(stock),
    'result_sha256': sha(root / 'out/k27/kc-k27.bin'),
    'drivers': drivers,
    'keep': Path('configs/kc-keep.txt').read_text().splitlines() + disk[1].split(),
}
if os.environ.get('YUDI_FKI_EXTENTS') == '1':
    metadata['memory_profile'] = 'fki-loans-v1' if os.environ.get('YUDI_FKI_LOANS') == '1' else 'fki-extents-v1'
(dst / 'kernel.json').write_text(json.dumps(metadata, indent=2) + '\n')
(dst / 'SOURCE-REVISION').write_text(metadata['source'] + '\n')
with tempfile.TemporaryDirectory() as tmp:
    subprocess.run([sys.executable, '-B', dst / 'assemble-kernel.py', stock, Path(tmp) / 'kc.bin'],
                   cwd=tmp, check=True)
