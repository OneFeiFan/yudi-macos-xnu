#!/usr/bin/env python3
"""Emit a local, checksum-checked benchmark fixture for the yudi console helper."""
import argparse
import base64
import hashlib
from pathlib import Path
import re
import textwrap
import zlib

p = argparse.ArgumentParser()
p.add_argument("run", type=str)
p.add_argument("file", nargs="+", type=Path)
args = p.parse_args()
if not re.fullmatch("[a-z0-9-]{1,32}", args.run):
    p.error("use a new lowercase run id")
print('(\nset -eu')
print('v=/private/var/tmp/yudi-glmark-' + args.run)
print('umask 022; mkdir -m 755 "$v"')
for path in args.file:
    if not re.fullmatch("[a-z0-9_.-]+", path.name):
        p.error("invalid filename")
    data = path.read_bytes()
    sha = hashlib.sha256(data).hexdigest()
    code = ('d=Zlib::Inflate.inflate(STDIN.read.unpack1("m"));'
            'abort "YD_GLM bad checksum" unless Digest::SHA256.hexdigest(d)==ARGV[1];'
            'File.open(ARGV[0],"wx",0644){|f|f.write(d)}')
    print(f"""/usr/bin/ruby -rzlib -rdigest -e '{code}' "$v/{path.name}" {sha} <<'GLEND'""")
    print('\n'.join(textwrap.wrap(base64.b64encode(zlib.compress(data,9)).decode(),160)))
    print('GLEND')
print('echo YD_GLM_READY "$v"\n)')
