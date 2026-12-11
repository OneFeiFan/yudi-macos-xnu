#!/usr/bin/env python3
"""Build a reproducible v2 development trust cache for the hosted yudi guest.

Read CodeDirectory hashes from the final signed arm64e Mach-O files. The optional
base is copied entry for entry into a new cache. Existing inputs are never written.
"""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import uuid

HEADER = struct.Struct("<I16sI")
ENTRY = struct.Struct("<20sBBH")
HASHES = {1: "sha1", 2: "sha256", 3: "sha256", 4: "sha384"}


def code_hashes(path):
    data = path.read_bytes()
    if len(data) < 32:
        raise ValueError(f"{path}: truncated Mach-O header")
    magic, cpu, subtype, _, count, size = struct.unpack_from("<6I", data)
    if magic != 0xFEEDFACF or cpu != 0x0100000C or subtype & 0xFFFFFF != 2:
        raise ValueError(f"{path}: expected a thin arm64e Mach-O")
    end = 32 + size
    if end > len(data):
        raise ValueError(f"{path}: truncated load commands")
    at, signature = 32, None
    for _ in range(count):
        if at + 8 > end:
            raise ValueError(f"{path}: truncated load command")
        command, length = struct.unpack_from("<II", data, at)
        if length < 8 or at + length > end:
            raise ValueError(f"{path}: invalid load command")
        if command == 0x1D:
            if length != 16 or signature is not None:
                raise ValueError(f"{path}: invalid code signature command")
            offset, sig_size = struct.unpack_from("<II", data, at + 8)
            if offset < end or sig_size < 12 or offset + sig_size > len(data):
                raise ValueError(f"{path}: truncated code signature")
            signature = data[offset:offset + sig_size]
        at += length
    if at != end or signature is None:
        raise ValueError(f"{path}: missing code signature")
    magic, length, count = struct.unpack_from(">III", signature)
    if magic != 0xFADE0CC0 or length > len(signature) or 12 + count * 8 > length:
        raise ValueError(f"{path}: invalid signature superblob")
    entries = set()
    for index in range(count):
        slot, offset = struct.unpack_from(">II", signature, 12 + index * 8)
        if slot != 0 and not 0x1000 <= slot <= 0x1005:
            continue
        if offset < 12 + count * 8 or offset + 40 > length:
            raise ValueError(f"{path}: truncated CodeDirectory")
        magic, cd_size = struct.unpack_from(">II", signature, offset)
        if magic != 0xFADE0C02 or cd_size < 40 or offset + cd_size > length:
            raise ValueError(f"{path}: invalid CodeDirectory")
        directory = signature[offset:offset + cd_size]
        hash_size, hash_type = directory[36:38]
        if hash_type not in HASHES or hash_size != {1: 20, 2: 32, 3: 20, 4: 48}[hash_type]:
            raise ValueError(f"{path}: unsupported CodeDirectory hash")
        cdhash = hashlib.new(HASHES[hash_type], directory).digest()[:20]
        entries.add(ENTRY.pack(cdhash, hash_type, 0, 0))
    if not entries:
        raise ValueError(f"{path}: no CodeDirectory")
    return data, entries


def base_entries(path):
    data = path.read_bytes()
    if len(data) < HEADER.size:
        raise ValueError(f"{path}: truncated trust cache")
    version, _, count = HEADER.unpack_from(data)
    if version != 2 or len(data) != HEADER.size + count * ENTRY.size:
        raise ValueError(f"{path}: expected a complete v2 trust cache")
    entries = [data[i:i + ENTRY.size] for i in range(HEADER.size, len(data), ENTRY.size)]
    if entries != sorted(entries) or len(set(entries)) != len(entries):
        raise ValueError(f"{path}: trust cache entries must be unique and sorted")
    return data, set(entries)


def build(inputs, output, manifest, base=None):
    if output.resolve() == manifest.resolve():
        raise ValueError("The cache and manifest need separate output paths")
    if output.exists() or manifest.exists():
        raise ValueError("Choose unused output paths to preserve the previous version")
    original, entries = base_entries(base) if base else (None, set())
    base_count = len(entries)
    records = []
    for source in inputs:
        files = sorted(source.rglob("*")) if source.is_dir() else [source]
        found = False
        for path in files:
            if not path.is_file():
                continue
            if source.is_dir() and not path.resolve().is_relative_to(source.resolve()):
                raise ValueError(f"{path}: file resolves outside its input directory")
            with path.open("rb") as stream:
                magic = stream.read(4)
            if magic not in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca",
                             b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"):
                if not source.is_dir():
                    raise ValueError(f"{source}: expected a Mach-O file")
                continue
            data, additions = code_hashes(path)
            entries.update(additions)
            found = True
            records.append({
                "path": str(path.relative_to(source)) if source.is_dir() else path.name,
                "sha256": hashlib.sha256(data).hexdigest(),
                "code_directories": [{"cdhash": item[:20].hex(), "hash_type": item[20]}
                                     for item in sorted(additions)],
            })
        if not found:
            raise ValueError(f"{source}: no signed Mach-O inputs found")
    payload = b"".join(sorted(entries))
    identity = bytearray(hashlib.sha256(payload).digest()[:16])
    identity[6] = (identity[6] & 15) | 0x40
    identity[8] = (identity[8] & 63) | 0x80
    cache = HEADER.pack(2, bytes(identity), len(entries)) + payload
    result = {
        "format": 2, "purpose": "hosted yudi guest development",
        "uuid": str(uuid.UUID(bytes=bytes(identity))),
        "base_sha256": hashlib.sha256(original).hexdigest() if original is not None else None,
        "base_entries": base_count, "added_entries": len(entries) - base_count,
        "total_entries": len(entries), "trustcache_sha256": hashlib.sha256(cache).hexdigest(),
        "binaries": records,
    }
    encoded = json.dumps(result, indent=2) + "\n"
    # Exclusive creation prevents overwriting a previous release on a retry.
    created = []
    try:
        with output.open("xb") as stream:
            created.append(output)
            stream.write(cache)
        with manifest.open("x") as stream:
            created.append(manifest)
            stream.write(encoded)
    except OSError:
        for path in created:
            path.unlink(missing_ok=True)
        raise
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("inputs", nargs="+", type=Path)
    args = parser.parse_args()
    try:
        result = build(args.inputs, args.output, args.manifest, args.base)
    except (ValueError, OSError, struct.error) as error:
        parser.exit(1, f"{error}\n")
    print(f"TRUSTCACHE_READY entries={result['total_entries']} added={result['added_entries']} "
          f"sha256={result['trustcache_sha256']}")


if __name__ == "__main__":
    main()
