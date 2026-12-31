#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Last step of the kernel collection for the native Wi-Fi station.

cpu-core/preboot.py relinks everything against the Preboot kernel, but it names
the sixth desktop's station, audit and collection. This is the same recipe on
the output of link.py. With --nfs Apple's own NFS client stays in the
collection as well, for the shared Android folder. With --gpu the collection is
for the native GPU path, see tools/gpu-native. No device access.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import struct

HERE = Path(__file__).resolve().parent
PREBOOT = HERE.parents[1]/'cpu-core/preboot.py'
# OSBundleLibraries of the first names the second. It is refused without it.
NFS = ('com.apple.filesystems.nfs', 'com.apple.kext.triggers')


def linked(folder):
    """The digest of link.py's collection, checked against its own lock."""
    lock = json.loads((folder/'desktop.lock.json').read_text())
    kc = sha256((folder/'guest/kc.bin').read_bytes()).hexdigest()
    receipt = sha256((folder/'guest/menu.json').read_bytes()).hexdigest()
    if (kc, receipt) != (lock['kc_sha256'], lock['receipt_sha256']):
        raise ValueError('not an intact link.py result')
    return kc


def check_layout(image, sections):
    """Check the final fileset against the standalone kernel, before signing off on either."""
    kernel = 'com.apple.kernel'

    def spans(name):
        # LINKEDIT is intentionally shared. A retained kext must own its own code.
        return [s for s in image.macho(name)['segments']
                if s['size'] and s['name'] not in ('__LINKEDIT', '__LINKINFO')]

    resident = spans(kernel)
    errors = []
    for name in sorted(set(image.entries) - {kernel}):
        for ext in spans(name):
            for seg in resident:
                for key, size in (('va', 'size'), ('fileoff', 'filesize')):
                    start = max(ext[key], seg[key])
                    end = min(ext[key] + ext[size], seg[key] + seg[size])
                    if start < end:
                        errors.append(f"{name} {ext['name']} overlaps kernel {seg['name']} "
                                      f"at {key} {start:#x}..{end:#x}")
                        break
    for name in (b'__text', b'__cstring'):
        addr, expected = sections[name]
        off = image.file_offset(addr, len(expected))
        if not expected or image.data[off:off+len(expected)] != expected:
            errors.append('standalone kernel differs in '+name.decode())
    if errors:
        raise ValueError('invalid kernel collection: '+'; '.join(errors))


def check_kernel(image, kernel):
    """Read executable sections directly, without loading the old trace kit."""
    data = kernel.read_bytes()
    magic, arch, subtype, kind, count = struct.unpack_from('<5I', data)
    if (magic, arch, subtype & 0xffffff, kind) != (0xfeedfacf, 0x100000c, 2, 2):
        raise ValueError('expected an arm64e kernel')
    offset, sections = 32, {}
    for _ in range(count):
        cmd, size = struct.unpack_from('<II', data, offset)
        if size < 8 or offset+size > len(data):
            raise ValueError('invalid kernel command')
        if cmd == 25:
            for i in range(struct.unpack_from('<I', data, offset+64)[0]):
                name, seg, va, n, pos = struct.unpack_from('<16s16sQQI', data, offset+72+i*80)
                if seg.rstrip(b'\0') == b'__TEXT_EXEC':
                    if pos+n > len(data):
                        raise ValueError('truncated executable section')
                    sections[name.rstrip(b'\0')] = va, data[pos:pos+n]
        offset += size
    check_layout(image, sections)


def recipe(previous, nfs, turnip=None):
    text = PREBOOT.read_text()
    start = text.index("PREVIOUS = '")
    swaps = [(text[start:text.index('\n', start)], f'PREVIOUS = {previous!r}'),
             ("wifi/'queue/segments/stage.py'", "wifi/'native/stage.py'"),
             ("wifi/'queue/segments/audit.py'", "wifi/'native/audit.py'")]
    kept = "set(G['PARSER']((work/'network/test.kc').read_bytes()).entries)"
    expected = kept
    if nfs:
        swaps.append(("'--keep',*meta['keep'],", f"'--keep',*meta['keep'],*{NFS!r},"))
        expected += f'|set({NFS!r})'
    check = "        runpy.run_path(str(wifi/'native/audit.py'))"
    swaps.append((check, '        check_kernel(parsed, k)\n'+check))
    names = {'check_kernel': check_kernel}
    if nfs:
        adapter = HERE/'nfs-layout.py'
        names.update(layout=runpy.run_path(str(adapter)), adapter=adapter)
        swaps.extend([("'scripts/kc-build.py',STOCK,k,kc", "adapter,STOCK,k,kc"),
                      ('        check_kernel(parsed, k)\n',
                       "        check_kernel(parsed, k)\n        layout['verify'](G['PARSER'](STOCK.read_bytes()), parsed)\n")])
    if turnip:
        names['GPU'] = runpy.run_path(str(HERE.parents[2]/'gpu-native/build/collection.py'))
        swaps += [("K['compile_files'](work,overlay,[UNIT])", "K['compile_files'](work,overlay,[UNIT,GPU['unit'](K['SOURCE'],overlay,apply)])"),
                  ("{'vfs_syscalls.o'}", "{'vfs_syscalls.o','machine_routines_common.o'}"),
                  ("    os.utime(vfs['vfs_syscalls.o'],", "    for unit in vfs.values(): os.utime(unit,"),
                  ("        drivers=G['specs'](work/'network',meta)\n",
                   f"        drivers,display=GPU['drivers'](G['specs'](work/'network',meta),{str(turnip)!r},work/'gpu',TREE,NET)\n"),
                  ("        G['VERIFY'](KIT,", "        GPU['expect'](G['VERIFY'])(KIT,"),
                  ("installed=False)\n        k.rename", "gpu=True,display=display,installed=False)\n        k.rename")]
        expected = f"GPU['entries']({expected})"
    swaps.append((f'set(parsed.entries)=={kept}', f'set(parsed.entries)=={expected}'))
    for old, new in swaps:
        if text.count(old) != 1:
            raise ValueError('review preboot.py: '+old)
        text = text.replace(old, new)
    scope = {'__name__': 'native-pair', '__file__': str(PREBOOT), **names}
    exec(compile(text, str(PREBOOT), 'exec'), scope)
    return scope


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('linked', type=Path, help='output of link.py')
    parser.add_argument('output', type=Path, help='new directory under out/')
    parser.add_argument('--nfs', required=True, action='store_true', help='keep the NFS client for the shared Android folder')
    parser.add_argument('--gpu', required=True, type=Path, metavar='TURNIPMETAL', help='the native GPU path, with this checkout of TurnipMetal 9800a18')
    args = parser.parse_args()
    recipe(linked(args.linked.resolve()), args.nfs, args.gpu and args.gpu.resolve())['build'](args.output.resolve())
