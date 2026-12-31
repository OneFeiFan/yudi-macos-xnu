#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the optional kernel against the measured KMI and native module."""
from hashlib import sha256
from pathlib import Path
import subprocess
import sys

# The ordinary desktop uses the paired DMA loan provider. The exclusive
# profile only builds the original scanout provider and shared-page import.
DMA_SHA = 'a8d6a494d43ed0194271440ac99e788c12231d26cd0c87709d0764f30e8a6c05'

def check(cond, name):
    if not cond:
        raise ValueError(name)

def digest(file):
    return sha256(file.read_bytes()).hexdigest()

def verify(base):
    # The only KMI difference permitted is one new public FKI entry.
    common = base/'out/common'
    config = (common/'.config').read_bytes()
    line = f'CONFIG_UNUSED_KSYMS_WHITELIST="{common.resolve()}/abi_symbollist.raw"'.encode()
    check(config.count(line)==1, 'unknown KMI list path')
    normalized = config.replace(line,b'CONFIG_UNUSED_KSYMS_WHITELIST="abi_symbollist.raw"')
    check(sha256(normalized).hexdigest()=='6bf04b2a70d8fa9d2dcea19cd9d5605c27d8a3bbdd394e2512f701a18d8ff18f','Kconfig drift')
    sym = (common/'Module.symvers').read_bytes().splitlines(keepends=True)
    extra = [s for s in sym if b'\tfki_fox_claim\t' in s]
    check(len(extra)==1 and extra[0].split()[2:]==[b'vmlinux',b'EXPORT_SYMBOL'], 'missing exclusive entry')
    rest = b''.join(s for s in sorted(sym) if s not in extra)
    check(sha256(rest).hexdigest()=='2d0271e29063e4110ffba3b9068859aeaa220562ef1f791253a9567ee1a806ea','unexpected symbol changes')
    subprocess.run(['sha256sum','--quiet','-c','kernel.sha256'],cwd=base,check=True)
    image = (base/'out/dist/Image').read_bytes()
    check(b'FKI_FOX1 early=' in image and b'FKI_FOX1 reserved_mib=' in image, 'missing FKI hooks')
    old = (b'carve_base', b'carve_mb', b'reserve_mb', b'mapped_carve_size', b'carve_shm_mb')
    check(b'fki.exclusive_mb\0' in image and
          all(b'fki.' + name + b'\0' not in image for name in old), 'legacy FKI kernel')
    size = int((base/'exclusive-mib').read_text())
    check((8192<=size<=10240 and size%256==0) or size==12608, 'unsupported pool')
    if size==12608:
        check(b'FKI_FOX1 before_vfs_kib=' in image,'missing compact host hook')
    # Built as "12608+": the pool may be larger than exclusive-mib says.
    check((base/'exclusive-lean').exists() == (b'FKI_FOX1 lean free_mib=' in image), 'lean profile mismatch')
    check(size==12608 or not (base/'exclusive-lean').exists(), 'lean profile needs the compact pool')
    return size

def module(file):
    imports=set(subprocess.check_output(['nm','-u',file],text=True).split())
    check('fki_fox_claim' in imports and 'fki_contig_free' in imports, 'module lacks acquire/release')
    check(not {'fki_contig_fill','fki_contig_alloc'} & imports,'unexpected dynamic fallback')
    check('yudi_import_guest_groups' in imports, 'missing shared display import')
    check(not {'yudi_export_guest_loan','yudi_older_borrower'} & imports and
          b'fki_loan' not in file.read_bytes(), 'unexpected guest loan support')
    check(digest(file.with_name('yudi_dma16.ko')) == DMA_SHA, 'wrong exclusive DMA provider')

if __name__=='__main__':
    verify(Path(sys.argv[1]))
    if len(sys.argv)>2:
        module(Path(sys.argv[2]))
