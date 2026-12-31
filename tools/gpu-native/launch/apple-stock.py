#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Fetch only the original 26B123 static cache member. No REC or device inputs."""
import argparse
from hashlib import sha256, sha384
import os
from pathlib import Path
import tempfile
from urllib.request import Request, urlopen
import zlib

# vma2macosap Customer/Erase. BuildManifest SHA-256
# 0fbfae04175cde81ef36d273aa280d39ffe5a54eacba8494b45a59daca462510
# Firmware/141-12228-170.dmg.aea.trustcache, raw deflate stream in the IPSW.
URL = ('https://updates.cdn-apple.com/2026FallFCS/c9671975-52db-4fb5-9af2-00217169ba8d/'
       'UniversalMac_27.2_26B123_Restore.ipsw')
FIRST, LENGTH, TOTAL = 24021050493, 398225, 25595669503
MEMBER_SIZE = 443569
MEMBER_DIGEST = ('9a9d9d04072769b92e7b03ed78e89bda201f78f8c1edafed65d37332ce5faf5c'
                 '9f22726ef5978ec2ebbfb6db99cc3a57')
BASE_DIGEST = 'd5cbc3bd37f3a60817b130dc9c31f1334774779acb73cd1ea43730450b48df31'
BASE_COUNT = 18480


def payload(data):
    if len(data) != MEMBER_SIZE or sha384(data).hexdigest() != MEMBER_DIGEST:
        raise ValueError('Expected the original Apple 26B123 StaticTrustCache member')
    # Only this exact IM4P has a 25-byte prefix followed by the complete module.
    base = data[25:]
    if sha256(base).hexdigest() != BASE_DIGEST:
        raise ValueError('Incorrect Apple static cache payload')
    return base


def read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('Expected a regular Apple firmware file')
    with path.open('rb') as stream:
        return payload(stream.read(MEMBER_SIZE + 1))


def download():
    span = f'bytes={FIRST}-{FIRST + LENGTH - 1}'
    req = Request(URL, headers={'Range': span, 'Accept-Encoding': 'identity'})
    with urlopen(req, timeout=90) as response:
        if (response.status != 206 or not response.geturl().startswith('https://') or
                response.headers.get('Content-Range') != f'bytes {FIRST}-{FIRST + LENGTH - 1}/{TOTAL}'):
            raise ValueError('Refusing full IPSW or unexpected range')
        block = response.read(LENGTH + 1)
    if len(block) != LENGTH:
        raise ValueError('Incomplete or oversized IPSW range')
    stream = zlib.decompressobj(-15)
    data = stream.decompress(block, MEMBER_SIZE + 1)
    if not stream.eof or stream.unused_data or stream.unconsumed_tail:
        raise ValueError('Invalid compressed member')
    payload(data)
    return data


def obtain(path):
    if os.path.lexists(path):
        read(path)
        return
    data = download()
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        candidate = Path(tmp)/'member'
        candidate.write_bytes(data)
        os.link(candidate, path)


if __name__ == '__main__':
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    target = cli.parse_args().output
    obtain(target)
    print('APPLE_STATIC_26B123', BASE_COUNT, BASE_DIGEST)
