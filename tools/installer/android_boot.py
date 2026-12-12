"""Prepare a yudi boot v4 input for the owner's device signing pipeline. Never flash."""
import hashlib
import json
from pathlib import Path
import struct
import tempfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def check(ok, reason):
    if not ok:
        raise ValueError(reason)


def aligned(n):
    return (n + 4095) & ~4095


def parts(data):
    check(data[:8] == b'ANDROID!' and len(data) >= 4096, 'Invalid Android boot header')
    kernel, ramdisk, _, header = struct.unpack_from('<IIII', data, 8)
    check(header == 1584 and struct.unpack_from('<I', data, 40)[0] == 4, 'Expected Android boot v4')
    signature = struct.unpack_from('<I', data, 1580)[0]
    pos = 4096 + aligned(kernel)
    check(kernel and ramdisk and pos + aligned(ramdisk) + signature <= len(data), 'Truncated boot template')
    flags = data[44:1580].split(b'\0', 1)[0].decode('ascii').split()
    for flag in ['mem=8G', 'fki.carve_mb=7424', 'fki.carve_shm_mb=1024', 'fki.carve_base=0x9A0000000']:
        check([x for x in flags if x.partition('=')[0] == flag.partition('=')[0]] == [flag],
              'Use the verified 16 GiB yudi launch profile: ' + flag)
    return data[4096:4096 + kernel], data[pos:pos + ramdisk], signature


def build(template, expected, image, state):
    data = template.read_bytes()
    check(digest(data) == expected, 'Template digest mismatch')
    _, ramdisk, _ = parts(data)
    kernel = image.read_bytes()
    check(kernel[56:60] == b'ARMd', 'Expected a plain ARM64 Linux Image')
    # Only the boot parameters and ramdisk carry over. Any previous signature
    # belongs to the old kernel and must NOT be presented as a signature of this one.
    header = bytearray(data[:1584])
    struct.pack_into('<I', header, 8, len(kernel))
    struct.pack_into('<I', header, 1580, 0)
    candidate = b''.join(x.ljust(aligned(len(x)), b'\0') for x in (header, kernel, ramdisk))
    check(len(candidate) <= len(data), 'Boot payload exceeds template size')
    check(parts(candidate) == (kernel, ramdisk, 0), 'Boot layout did not round trip')
    info = dict(template_sha256=expected, kernel_sha256=digest(kernel), ramdisk_sha256=digest(ramdisk),
                unsigned_sha256=digest(candidate), signed=False, tested=False)
    target = state/('boot-' + digest(candidate)[:16])
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            out = Path(tmp)/'result'
            out.mkdir(mode=0o700)
            (out/'boot-v4.for-signing').write_bytes(candidate)
            (out/'manifest.json').write_text(json.dumps(info, indent=2) + '\n')
            out.rename(target)
    check(json.loads((target/'manifest.json').read_text()) == info and
          digest((target/'boot-v4.for-signing').read_bytes()) == digest(candidate), 'Staged boot file changed')
    print('Unsigned boot input only. Do not flash. Use device-specific signing and verification:', target)
    return target
