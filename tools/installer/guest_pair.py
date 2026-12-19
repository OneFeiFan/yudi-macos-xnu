"""Reproduce only this Actions kit's hosted guest inputs. Apple files stay local."""
import hashlib
import json
import os
from pathlib import Path
import platform
import runpy
import subprocess
import sys
import shutil
import tarfile
import tempfile
from urllib.request import Request, urlopen
import zlib

# vma2macosap, macOS Customer / Erase, 26B123. StaticTrustCache only.
# BuildManifest SHA-256 0fbfae04175cde81ef36d273aa280d39ffe5a54eacba8494b45a59daca462510
# Firmware/141-12228-170.dmg.aea.trustcache (ZIP deflate stream).
URL = ('https://updates.cdn-apple.com/2026FallFCS/c9671975-52db-4fb5-9af2-00217169ba8d/'
       'UniversalMac_27.2_26B123_Restore.ipsw')
START, LENGTH, TOTAL = 24021050493, 398225, 25595669503
MEMBER_SHA384 = ('9a9d9d04072769b92e7b03ed78e89bda201f78f8c1edafed65d37332ce5faf5c'
                 '9f22726ef5978ec2ebbfb6db99cc3a57')
STATIC_SHA = 'd5cbc3bd37f3a60817b130dc9c31f1334774779acb73cd1ea43730450b48df31'
STATIC_SIZE = 443544
STOCK_KC = '01332067965f721b7e6984348510b717ff346d253d7639212dcd9f6c6161afaf'
ALLOWED = {'Contents/MacOS/XnuCpuMetal', 'Contents/Frameworks/libxnu_m2v.dylib',
           'Contents/Frameworks/libvulkan.1.dylib', 'Contents/Frameworks/libvulkan_virtio.dylib'}
MANIFEST = 'trustcache-manifest.json'
CACHE = 'trustcache.bin'


def check(value, reason):
    if not value:
        raise ValueError(reason)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def apple_member(start, length, size, expected):
    # The CDN supports byte ranges. Never read a response to a full-image GET.
    stream = zlib.decompressobj(-15)
    data = bytearray()
    while length:
        count = min(length, 16 << 20)
        end = start + count - 1
        req = Request(URL, headers={'Range': f'bytes={start}-{end}', 'Accept-Encoding': 'identity'})
        with urlopen(req, timeout=90) as response:
            check(response.status == 206 and response.geturl().startswith('https://') and
                  response.headers.get('Content-Range') == f'bytes {start}-{end}/{TOTAL}',
                  'Expected the exact Apple component range. Refusing the full IPSW.')
            block = response.read(count + 1)
        check(len(block) == count, 'Short or oversized Apple component range')
        try:
            data += stream.decompress(block, size + 1 - len(data))
        except zlib.error as error:
            raise ValueError('Damaged Apple component') from error
        check(len(data) <= size and not stream.unused_data, 'Oversized Apple component')
        length -= count
        start += count
    check(stream.eof and len(data) == size and hashlib.sha384(data).hexdigest() == expected,
          'Apple component digest mismatch')
    return data


def fetch_kc(kit, output):
    """Extract the pinned vma2 member with the small decoder built by Actions."""
    check(not output.exists() and not output.is_symlink(), 'Original KC already exists')
    check(json.loads((kit/'kernel/kernel.json').read_bytes())['stock_sha256'] == STOCK_KC,
          'Unknown stock kernel build')
    check(sys.platform == 'linux' and platform.machine() == 'x86_64',
          'Automatic KC extraction needs Linux x86_64 or WSL2 x86_64')
    member = apple_member(25572310617, 23190310, 23222533,
                          '1f686b08df055e0685c53a91712e34697edc43d3043b22ef15e34f1852d29b8f'
                          'a7737ba3b36155078fddb575bd28ceec')
    # The pinned IM4P contains one LZFSE stream followed by metadata.
    length = int.from_bytes(member[52:56], 'big')
    check(length == 23222277 and member[56:60] == b'bvx2' and member[52+length:56+length] == b'bvx$',
          'Unexpected KC container')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        src, target = Path(tmp)/'kernel.lzfse', Path(tmp)/'kc'
        src.write_bytes(member[56:56+length])
        decoder = Path(tmp)/'lzfse'
        shutil.copyfile(kit/'kernel/lzfse-linux-x86_64', decoder)
        decoder.chmod(0o700)
        subprocess.run([decoder, '-decode', '-i', src, '-o', target], check=True)
        check(digest(target) == STOCK_KC, 'Unpacked KC mismatch')
        target.chmod(0o600)
        os.link(target, output)


def download_static():
    member = apple_member(START, LENGTH, STATIC_SIZE + 25, MEMBER_SHA384)
    # This exact, pinned IM4P contains a 25-byte prefix and one complete module.
    static = member[25:]
    check(hashlib.sha256(static).hexdigest() == STATIC_SHA, 'Wrong stock module')
    return static


def stock(state, offline):
    target = state/'StaticTrustCache-26B123.bin'
    if not target.exists():
        check(not offline, 'Missing stock StaticTrustCache. Run yudi.py inputs once online in this --state.')
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            raw = Path(tmp)/'module'
            raw.write_bytes(download_static())
            raw.chmod(0o600)
            os.link(raw, target)
    check(target.is_file() and not target.is_symlink() and target.stat().st_size == STATIC_SIZE
          and digest(target) == STATIC_SHA, 'Invalid cached stock StaticTrustCache')
    return target


def verify_guest(kit):
    guest = kit/'guest/release'
    meta = json.loads((guest/'MANIFEST.json').read_bytes())
    kernel = json.loads((kit/'kernel/kernel.json').read_bytes())
    check(kernel['stock_sha256'] == STOCK_KC, 'Stock guest version mismatch')
    records = meta['guest_code_directories']
    profile = meta.get('graphics', 'legacy')
    check(profile in ('legacy', 'b13'), 'Unknown graphics profile')
    allowed = {'Contents/MacOS/XnuCpuMetal'} if profile == 'b13' else ALLOWED
    check(len(records) == len(allowed) and {r['path'] for r in records} == allowed,
          'Unexpected guest component set')
    check(digest(guest/'yudi-payload.img') == meta['hostdisk_payload_sha256'] and
          digest(guest/'guest-metal.trustcache') == meta['guest_metal_trustcache_sha256'],
          'Guest payload or component digest mismatch')
    return meta


def generate(kit, base, out):
    """Use only the exact final binaries attested by this installation kit."""
    meta = verify_guest(kit)
    archive = kit/'guest/XnuCpuMetal-arm64e.bundle.tar.gz'
    check(digest(archive) == meta['bundle_archive_sha256'], 'Guest bundle digest mismatch')
    check(digest(base) == STATIC_SHA, 'Only the original 26B123 static module is accepted')
    build = runpy.run_path(str(kit/'kernel/build-guest-trustcache.py'))['build']
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        with tarfile.open(archive, 'r:gz') as tar:
            for entry in meta['guest_code_directories']:
                name = entry['path']
                item = tar.getmember('XnuCpuMetal.bundle/' + name)
                check(item.isreg() and 0 < item.size <= 128 << 20, 'Unexpected bundle member')
                dest = root/name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(item) as src, dest.open('xb') as dst:
                    shutil.copyfileobj(src, dst)
                check(digest(dest) == entry['sha256'], 'Wrong guest file: ' + name)
        result = build([root], out/CACHE, out/MANIFEST, base)
    check(result['binaries'] == meta['guest_code_directories'] and
          result['base_sha256'] == STATIC_SHA and result['base_entries'] == 18480 and
          result['added_entries'] == meta['guest_metal_trustcache_entries'] == len(meta['guest_code_directories']),
          'Guest signature inventory mismatch')
    return result


def prepare(kit, state, offline):
    receipt = kit/'guest/release'/MANIFEST
    key = digest(receipt)
    dest = state/('guest-pair-' + key)
    if not dest.exists():
        base = stock(state, offline)
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            folder = Path(tmp)/'pair'
            folder.mkdir(mode=0o700)
            generate(kit, base, folder)
            check((folder/MANIFEST).read_bytes() == receipt.read_bytes(), 'Local result differs from Actions')
            folder.rename(dest)
    check(dest.is_dir() and not dest.is_symlink() and
          all((dest/name).is_file() and not (dest/name).is_symlink() for name in (CACHE, MANIFEST)) and
          digest(dest/MANIFEST) == key and digest(dest/CACHE) == json.loads(receipt.read_bytes())['trustcache_sha256'],
          'Unexpected cached guest files. Preserve this directory and choose a fresh --state.')
    return dest


if __name__ == '__main__':
    # This file runs inside the assembled kit before the top-level checksums are written.
    # Only the manifest goes in the public ZIP, never an Apple cache or the system disk.
    os.umask(0o077)
    kit = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        result = generate(kit, stock(out, False), out)
        with (kit/'guest/release'/MANIFEST).open('xb') as f:
            f.write((out/MANIFEST).read_bytes())
        print('YUDI_GUEST_PAIR_VERIFIED', result['total_entries'], result['trustcache_sha256'])
