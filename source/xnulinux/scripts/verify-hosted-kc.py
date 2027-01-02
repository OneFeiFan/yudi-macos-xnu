#!/usr/bin/env python3
"""Read-only offline checks for yudi's hosted and native GPU k27 fileset entries."""
import argparse
import hashlib
import hmac
import json
from pathlib import Path
import plistlib
import struct
import sys

DRIVERS = ('XnuCPU', 'XnuCpuMetal', 'XnuDisk', 'XnuDisplay',
           'XnuDrm', 'XnuEAN', 'XnuEthernet', 'XnuInput')

NATIVE = ('XnuCPU', 'XnuDisk', 'YudiGpu', 'XnuDisplay', 'XnuEAN', 'XnuInput', 'XnuEthernet', 'XnuShm', 'XnuBluetooth', 'XnuUsb')


def verify_memory_contract(kc, data, split, loans=False):
    markers = []
    services = 0
    for name, kind, _, _, value in kc.symbols(kc.macho('com.apple.kernel')):
        if kind & 0x0e != 0x0e:
            continue
        if name == '_linux64_fki_holes_v1':
            markers.append(value)
        elif name == '_yudi_guest_loan_kick':
            services += 1
    if (loans and not split) or services != int(loans):
        raise ValueError('Kernel collection and requested FKI loan mode disagree')
    if len(markers) != int(split):
        raise ValueError('Kernel collection and requested FKI memory mode disagree')
    if split:
        va = markers[0]
        if va & 7 or struct.unpack_from('<Q', data, kc.file_offset(va, 8))[0] != (1 << 64) - 1:
            raise ValueError('Invalid FKI memory handoff initializer')


def verify(dvm, kc_path, split=False, loans=False, *, native=False):
    sys.path.insert(0, str(dvm / 'scripts'))
    from fileset_kc import Kernelcache

    data = kc_path.read_bytes()
    kc = Kernelcache(data)
    if kc.subtype & 0xffffff != 2:
        raise ValueError('Expected an arm64e collection')
    verify_memory_contract(kc, data, split, loans)
    section = next(s['sections'][0] for s in kc.segments if s['name'] == '__PRELINK_INFO')
    start = kc.file_offset(section['va'], section['size'])
    xml = data[start:start + section['size']].split(b'\0', 1)[0]
    entries = plistlib.loads(xml)['_PrelinkInfoDictionary']
    bundles = []
    if native and set(kc.entries).intersection({'org.xnulinux.driver.XnuCpuMetal', 'org.xnulinux.driver.XnuDrm'}):
        raise ValueError('retired graphics present')
    for name in (NATIVE if native else DRIVERS):
        bundle = 'org.xnulinux.driver.' + name
        image = kc.macho(bundle)
        magic, cpu, subtype, kind = struct.unpack_from('<4I', data, image['header_at'])
        if (magic, cpu, subtype & 0xffffff, kind) != (0xfeedfacf, 0x100000c, 2, 11):
            raise ValueError('Unexpected architecture or image kind for ' + bundle)
        if not any(s['name'] == '__TEXT_EXEC' and s['filesize'] for s in image['segments']):
            raise ValueError('Missing code for ' + bundle)
        if sum(e.get('CFBundleIdentifier') == bundle for e in entries) != 1:
            raise ValueError('Missing or repeated prelink metadata for ' + bundle)
        bundles.append(bundle)

    sections = [s for seg in kc.macho('com.apple.kec.corecrypto')['segments'] for s in seg['sections']]
    code = next(s for s in sections if s['segment'] == '__TEXT_EXEC' and s['name'] == '__text')
    seal = next(s for s in sections if s['name'] == '__fips_hmacs')
    a = kc.file_offset(code['va'], code['size'])
    b = kc.file_offset(seal['va'], 32)
    if not hmac.compare_digest(hmac.digest(bytes(1), data[a:a + code['size']], 'sha256'), data[b:b + 32]):
        raise ValueError('corecrypto text measurement mismatch')
    return dict(kc_sha256=hashlib.sha256(data).hexdigest(), architecture='arm64e',
                driver_entries=bundles, vendor_corecrypto_text_measurement=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dvm', type=Path, default=Path.cwd())
    parser.add_argument('kc', type=Path)
    parser.add_argument('--fki-extents', action='store_true')
    parser.add_argument('--fki-loans', action='store_true')
    parser.add_argument('--native-gpu', action='store_true')
    args = parser.parse_args()
    print(json.dumps(verify(args.dvm.resolve(), args.kc, args.fki_extents, args.fki_loans,
                            native=args.native_gpu), indent=2))
