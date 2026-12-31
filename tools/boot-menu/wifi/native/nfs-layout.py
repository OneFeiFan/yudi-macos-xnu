#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Keep 26B123 NFS and triggers out of the fixed Preboot kernel's executable mapping.

The archived builder clears discarded entries first. At that boundary reserve
two holes *before* it places XNU and allocates the native drivers. Never edit
the original fileset, the installer, or the standalone kernel.
"""
from hashlib import sha256
import json
from pathlib import Path
import struct
import sys

HERE = Path(__file__).resolve().parent
STOCK = '01332067965f721b7e6984348510b717ff346d253d7639212dcd9f6c6161afaf'
# Positions relative to the fileset base. Both moves preserve page offsets.
DELTA = -0x1c00000
CODE = {'com.apple.filesystems.nfs': (0x2d58710, 0x9ff20),
        'com.apple.kext.triggers': (0x2e88aa0, 0x2cd4)}


def need(ok, reason):
    if not ok:
        raise ValueError('NFS layout: '+reason)


def moved(offset):
    return any(start <= offset < start+size for start, size in CODE.values())


def text(kc, name):
    seg, = (s for s in kc.macho(name)['segments'] if s['name'] == '__TEXT_EXEC')
    return seg


def page(pc, word):
    raw = ((word >> 29) & 3) | ((word >> 3) & 0x1ffffc)
    return (pc & ~4095) + (((raw ^ 0x100000)-0x100000) << 12)


def rebase_page(pc, word, delta):
    """ADRP still names the original data page after its instruction moves."""
    target = page(pc, word)
    need(delta % 4096 == 0, 'unaligned move')
    imm = (target-((pc+delta) & ~4095)) >> 12
    need(-(1 << 20) <= imm < (1 << 20), 'ADRP range')
    return (word & 0x9f00001f) | ((imm & 3) << 29) | ((imm & 0x1ffffc) << 3)


def relocate(kc, name):
    """All direct branches and ADR are local in these two pinned images."""
    seg = text(kc, name)
    off, size = CODE[name]
    need((seg['fileoff'], seg['va']-kc.base, seg['size'], seg['filesize']) ==
         (off, off, size, size), 'unexpected code range')
    data = bytearray(kc.data[off:off+size])
    static = [(s['va'] & ~4095, s['va']+s['size']) for s in kc.macho(name)['segments']
              if s['name'] in ('__TEXT', '__DATA', '__DATA_CONST')]
    changes = 0
    internal = 0
    for pos in range(0, size, 4):
        word, = struct.unpack_from('<I', data, pos)
        pc = seg['va']+pos
        if word & 0x9f000000 == 0x90000000:
            address = page(pc, word)
            if not (seg['va'] & ~4095) <= address < seg['va']+size:
                need(any(a <= address < b for a, b in static), 'unknown ADRP target')
                struct.pack_into('<I', data, pos, rebase_page(pc, word, DELTA))
                changes += 1
            else:
                internal += 1
        elif word & 0x7c000000 == 0x14000000:
            target = pc+(((word & 0x3ffffff) ^ 0x2000000)-0x2000000)*4
            need(seg['va'] <= target < seg['va']+size, 'external direct branch')
    # Include the partial first code page. The first two triggers callbacks
    # point to __text + 0x13c and + 0x4f0 via ADRP/ADD on that very page.
    expected = (1513+1011+851, 34) if name.endswith('.nfs') else (27+42+101, 9)
    need((changes, internal) == expected, 'ADRP targets disagree with the section audit')
    return data


def place(kc, image, keep):
    need(sha256(kc.data).hexdigest() == STOCK and set(CODE) <= keep, 'stock or keep set')
    metadata = bytearray(kc.data)
    window, = (s for s in kc.segments if s['name'] == '__TEXT_EXEC')
    for name, (off, size) in CODE.items():
        seg = text(kc, name)
        dest = off+DELTA
        need(window['fileoff'] <= dest and dest+size <= window['fileoff']+window['size'],
             'outside executable segment')
        for other in keep:
            st = text(kc, other)
            need(dest+size <= st['fileoff'] or dest >= st['fileoff']+st['size'], 'occupied by '+other)
        code = relocate(kc, name)
        image[dest:dest+size] = code
        image[off:off+size] = bytes(size)
        # The builder reads KC for allocation and exports, image for final
        # headers. Both views must agree before the uniform collection slide.
        offset = seg['command_offset']
        for buf in (metadata, image):
            struct.pack_into('<Q', buf, offset+24, kc.base+dest)
            struct.pack_into('<Q', buf, offset+40, dest)
            for sec in seg['sections']:
                at = sec['command_offset']
                struct.pack_into('<Q', buf, at+32, sec['va']+DELTA)
                struct.pack_into('<I', buf, at+48, sec['fileoff']+DELTA)
        table, nsyms, _, _ = kc.macho(name)['symtab']
        for index, (_, kind, section, _, value) in enumerate(kc.symbols(kc.macho(name))):
            if not kind & 0xe0 and kind & 14 == 14 and moved(value-kc.base):
                need(section in (3, 4) and index < nsyms, 'non-code symbol')
                for buf in (metadata, image):
                    struct.pack_into('<Q', buf, table+index*16+8, value+DELTA)
        print(f'NFS_PLACE {name} {off:#x} -> {dest:#x} size={size:#x}')
    kc.data = bytes(metadata)


def targets(kc):
    for site, raw, target, auth, diversity, addr_div, key in kc.chained_sites():
        need(not moved(site-kc.base), 'chain stored in moved code')
        if moved(target-kc.base):
            target += DELTA
        yield site, raw, target, auth, diversity, addr_div, key


def verify(stock, result):
    """Read back the final code, all relocated definitions and chained targets."""
    need(sha256(stock.data).hexdigest() == STOCK, 'unrecognized stock')
    shift = result.base-stock.base
    for name, (off, size) in CODE.items():
        seg = text(result, name)
        dest = off+DELTA
        need((seg['va']-result.base, seg['fileoff'], seg['size'], seg['filesize']) ==
             (dest, dest, size, size), 'wrong final range')
        for other in result.entries:
            if other == name:
                continue
            for s in result.macho(other)['segments']:
                if s['size'] and s['name'] != '__LINKEDIT':
                    need(seg['va']+size <= s['va'] or s['va']+s['size'] <= seg['va'],
                         'final overlap with '+other)
        need(result.data[dest:dest+size] == relocate(stock, name), 'code drift '+name)
        for a, b in zip(text(stock, name)['sections'], seg['sections'], strict=True):
            need((a['name'], a['size'], a['va']+shift+DELTA, a['fileoff']+DELTA) ==
                 (b['name'], b['size'], b['va'], b['fileoff']), 'section drift')
        for a, b in zip(stock.symbols(stock.macho(name)), result.symbols(result.macho(name)), strict=True):
            if a[1] & 14 == 14 and not a[1] & 0xe0:
                extra = DELTA if moved(a[4]-stock.base) else 0
                need(a[:4] == b[:4] and b[4] == a[4]+shift+extra, 'symbol drift')
    links = {site: (target, *flags) for site, _, target, *flags in result.chained_sites()
             if moved(target-result.base-DELTA)}
    surviving = [(s['va'], s['va']+s['size']) for name in set(stock.entries) & set(result.entries)
                 if name != 'com.apple.kernel' for s in stock.macho(name)['segments']
                 if s['name'] in ('__DATA', '__DATA_CONST')]
    expected = {site+shift: (target+shift+DELTA, *flags)
                for site, _, target, *flags in stock.chained_sites()
                if moved(target-stock.base) and any(a <= site < b for a, b in surviving)}
    need(expected and expected == links, 'chained code pointers')
    print(f'NFS_LAYOUT_OK segments=2 data_pages=3545 code_pages=43 chained_targets={len(links)}')


def main():
    root = Path.cwd()/'scripts'
    if sys.argv[1:2] == ['--native-k27']:
        import runpy
        cfg = runpy.run_path(str(HERE.parents[2]/'gpu-native/build/native-kc.py'))
        files = dict(cfg['TOOLS'])
        files['kc-build.py'] = cfg['MEASURED']
        sys.argv.pop(1)
    else:
        layout = json.loads((HERE.parents[1]/'rebuild/layout.json').read_text())
        files = {n: layout['installer']['kernel/scripts/'+n][-1]
                 for n in ('kc-build.py', 'fileset_kc.py', 'kc_reloc.py', 'kc_native.py')}
    for name, expected in files.items():
        need(sha256((root/name).read_bytes()).hexdigest() == expected, 'installer input '+name)
    path = root/'kc-build.py'
    source = path.read_text()
    # The original builder handles all other code, stand-ins and measurements.
    changes = [('    # 2. Place the kernel', '    place_nfs(kc, image, keep)\n    # 2. Place the kernel'),
               (' in kc.chained_sites():', ' in nfs_targets(kc):')]
    for before, after in changes:
        need(source.count(before) == 1, 'builder revision')
        source = source.replace(before, after)
    exec(compile(source, str(path), 'exec'), dict(__file__=str(path), __name__='__main__',
                                                 place_nfs=place, nfs_targets=targets))


if __name__ == '__main__':
    main()
