#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Fetch digest-pinned public Tart layers into the Linux assembler's cache.

Runs on Windows and Linux, with Python 3.10+ and no registry login.
"""
import argparse
import concurrent.futures
import http.client
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

IMAGE = runpy.run_path(str(Path(__file__).resolve().with_name("assemble_image.py")))
REPO = IMAGE["OCI_REPOSITORY"].removeprefix("ghcr.io/")
read_manifest = IMAGE["read_manifest"]
verify_layer = IMAGE["verify_layer"]
TOKEN = "https://ghcr.io/token?service=ghcr.io&scope=repository:" + REPO + ":pull"
BLOCK = 1024 * 1024
SOURCES = {"ghcr": "ghcr.io", "nju": "ghcr.nju.edu.cn"}


class PublicBlobRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Only the public registry ever gets the short-lived anonymous pull token.
        target = urllib.parse.urlsplit(newurl)
        if (target.scheme != "https" or target.hostname != "pkg-containers.githubusercontent.com"
                or target.username or target.password or target.port not in (None, 443)):
            raise ValueError("unexpected registry redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("unexpected mirror redirect")


def fetch(source, digest, offset, timeout):
    host = SOURCES[source]
    request = urllib.request.Request(
        f"https://{host}/v2/{REPO}/blobs/sha256:{digest}",
        headers={"Accept-Encoding": "identity"},
    )
    if source == "ghcr":
        opener = urllib.request.build_opener(PublicBlobRedirect)
        with opener.open(TOKEN, timeout=timeout) as response:
            token = json.loads(response.read(16384))["token"]
        request.add_unredirected_header("Authorization", "Bearer " + token)
    else:
        opener = urllib.request.build_opener(NoRedirect)
    if offset:
        request.add_header("Range", f"bytes={offset}-")
    return opener.open(request, timeout=timeout)

def append_response(response, part, offset, size):
    if response.headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ValueError("unexpected blob encoding")
    if response.status == 206:
        if response.headers.get("Content-Range") != f"bytes {offset}-{size-1}/{size}":
            raise ValueError("wrong partial response range")
    elif response.status == 200:
        if offset:
            raise ValueError("server ignored Range; retained partial download")
    else:
        raise ValueError("unexpected blob status")
    remaining = size - offset
    length = response.headers.get("Content-Length")
    if length is not None and int(length) != remaining:
        raise ValueError("wrong blob length")
    with part.open("ab" if offset else "wb") as out:
        while remaining:
            chunk = response.read(min(BLOCK, remaining))
            if not chunk:
                raise ConnectionError("truncated blob")
            out.write(chunk)
            remaining -= len(chunk)


def layer(directory, row, source, retries, timeout):
    n, size, digest, _ = row
    dest = directory / f"{n:02d}.bin"
    part = dest.with_suffix(".bin.part")
    for path in (dest, part):
        if os.path.lexists(path) and (path.is_symlink() or not path.is_file()):
            raise ValueError(f"layer {n:02d}: expected regular files")
    if dest.exists():
        verify_layer(dest, n, size, digest)
        return
    for attempt in range(retries + 1):
        offset = part.stat().st_size if part.exists() else 0
        if offset > size:
            raise ValueError(f"layer {n:02d}: oversized partial file")
        if offset == size:
            break
        try:
            with fetch(source, digest, offset, timeout) as response:
                append_response(response, part, offset, size)
            break
        except (OSError, http.client.HTTPException) as exc:
            status = getattr(exc, "code", None)
            err = f"HTTP {status}" if status else type(exc).__name__
            if attempt == retries or status in (403, 404):
                raise ValueError(f"layer {n:02d}: {err}, retained partial download") from None
            if isinstance(exc, OSError) and exc.errno in (13, 28, 30):
                raise
            print(f"layer {n:02d}: {err}, retry {attempt+1}/{retries}", flush=True)
            time.sleep(min(2 ** attempt, 30))
    verify_layer(part, n, size, digest)
    os.link(part, dest)  # Publish without replacing anything in another process.
    part.unlink()
    print(f"layer {n:02d}: SHA-256 verified ({size:,} bytes)", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=Path)
    parser.add_argument("--source", choices=SOURCES, default="ghcr", help="public registry or mirror")
    parser.add_argument("--jobs", type=int, choices=range(1, 9), default=3)
    parser.add_argument("--retries", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=60)
    options = parser.parse_args()
    if options.timeout < 1 or not 0 <= options.retries <= 20:
        parser.error("need a positive timeout and 0..20 retries")
    layers = read_manifest()
    directory = options.inputs.resolve() / "layers"
    directory.mkdir(parents=True, exist_ok=True)
    if directory.resolve() != directory:
        parser.error("layers must be a real directory beneath the input directory")
    lock = directory / ".public-download.lock"
    lock.touch(exist_ok=False)
    try:
        missing = 0
        for n, size, _, _ in layers:
            dest = directory / f"{n:02d}.bin"
            part = dest.with_suffix(".bin.part")
            for path in (dest, part):
                if os.path.lexists(path) and (path.is_symlink() or not path.is_file()):
                    raise ValueError(f"layer {n:02d}: expected regular files")
            if not dest.exists():
                offset = part.stat().st_size if part.exists() else 0
                if offset > size:
                    raise ValueError(f"layer {n:02d}: oversized partial file")
                missing += size - offset
        if shutil.disk_usage(directory).free < missing:
            parser.error(f"cache needs {missing:,} more bytes")
        with concurrent.futures.ThreadPoolExecutor(options.jobs) as pool:
            jobs = [pool.submit(layer, directory, row, options.source, options.retries, options.timeout)
                    for row in layers]
            try:
                for task in concurrent.futures.as_completed(jobs):
                    task.result()
            finally:
                for job in jobs:
                    job.cancel()
    finally:
        lock.unlink()
    print(f"Verified {len(layers)} public layers", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as exc:
        sys.exit(f"fetch-layers: {exc}")
