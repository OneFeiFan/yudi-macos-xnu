#!/usr/bin/env python3
"""Package or fetch a matched yudi runtime. Never executes downloaded code."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
from urllib.request import Request, urlopen
import zipfile

KIT = Path(__file__).resolve().parent
REPO = 'OneFeiFan/yudi-macos-xnu'
TAG = r'runtime-v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?'
GROUPS = ('host', 'modules', 'guest', 'network', 'kernel', 'anland', 'components', 'installer')


def require(ok, error):
    if not ok:
        raise ValueError(error)


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def group(path):
    first = path.partition('/')[0]
    return first if first in GROUPS else 'installer'


def catalog(root):
    result = {}
    for line in (root/'SHA256SUMS').read_text().splitlines():
        h, sep, name = line.partition('  ')
        name = name.removeprefix('./')
        require(sep and re.fullmatch('[a-f0-9]{64}', h) and name not in result
                and safe(name) and name != 'SHA256SUMS', 'Invalid kit checksum table')
        result[name] = h
    result['SHA256SUMS'] = sha(root/'SHA256SUMS')
    return result


def safe(name):
    return (isinstance(name, str) and re.fullmatch(r'[a-zA-Z0-9_@+.-]+(?:/[a-zA-Z0-9_@+.-]+)*', name)
            and not {'.', '..'}.intersection(name.split('/')))


def verify(root, files, rev):
    require(catalog(root) == files, 'Missing or unlisted files in kit manifest')
    for name, h in files.items():
        f = root/name
        require(f.is_file() and f.resolve() == f.absolute() and sha(f) == h, 'Checksum mismatch: '+name)
    require(json.loads((root/'REVISIONS.json').read_bytes())['installer'] == rev, 'Unexpected installer version')


def graphics(root):
    path = root/'guest/release/MANIFEST.json'
    profile = json.loads(path.read_bytes()).get('graphics', 'legacy') if path.is_file() else 'legacy'
    require(profile in ('legacy', 'b13'), 'Unexpected graphics profile')
    return profile


def pack(root, dest):
    files = catalog(root)
    rev = json.loads((root/'REVISIONS.json').read_text())['installer']
    require(re.fullmatch('[a-f0-9]{40}', rev), 'Bad installer revision')
    verify(root, files, rev)
    kernel = root/'kernel/kernel.json'
    if kernel.is_file():
        require(json.loads(kernel.read_bytes()).get('memory_profile', 'contiguous') == 'contiguous',
                'Experimental FKI kits cannot be published as standard runtime updates')
    dest.mkdir(mode=0o700)
    for name in files:
        require(Path(name).name not in ('kc.bin','trustcache.bin','mac.img','work.img','boot.img','Image')
                and not name.endswith(('.keystore','.jks','.yudi-inputs.zip')), 'Personal inputs in release')
    for part in ('all', *GROUPS):
        path = dest/('yudi-install-kit.zip' if part == 'all' else 'yudi-'+part+'.zip')
        with zipfile.ZipFile(path, 'x', zipfile.ZIP_DEFLATED, compresslevel=3) as z:
            for name in sorted(files):
                if part == 'all' or group(name) == part:
                    z.writestr(zipfile.ZipInfo(name), (root/name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    shutil.copyfile(root/'components/yudi-macos-magisk.zip', dest/'yudi-macos-magisk.zip')
    meta = dict(schema=1, device='yudi', build='26B123', revision=rev, graphics=graphics(root), files=files,
                parts={g:sha(dest/('yudi-'+g+'.zip')) for g in GROUPS})
    (dest/f'yudi-runtime-26B123-{rev}.json').write_text(json.dumps(meta, sort_keys=True)+'\n')


def rebuild(meta, prior, dest, download):
    rev, files = meta['revision'], meta['files']
    require((meta['schema'], meta['device'], meta['build']) == (1, 'yudi', '26B123') and
            re.fullmatch('[0-9a-f]{40}', rev) and set(meta['parts']) == set(GROUPS), 'Incompatible runtime')
    require(isinstance(files, dict) and 0 < len(files) <= 2500 and
            all(safe(p) and re.fullmatch('[0-9a-f]{64}', h) for p,h in files.items()), 'Unsafe file list')
    require(not dest.exists() and not dest.is_symlink() and not dest.resolve().is_relative_to(prior.resolve()),
            'Select a new folder outside the current kit')
    with tempfile.TemporaryDirectory(dir=dest.parent) as t:
        target = Path(t)/'release'
        target.mkdir(mode=0o700)
        total = 0
        for g in GROUPS:
            names = sorted(k for k in files if group(k) == g)
            if all((prior/n).is_file() and (prior/n).resolve() == (prior/n).absolute()
                   and sha(prior/n) == files[n] for n in names):
                for n in names:
                    (target/n).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(prior/n, target/n)
                print('YUDI_REUSED',g)
                continue
            file = 'yudi-'+g+'.zip'
            path = download(file, Path(t)/file)
            require(sha(path) == meta['parts'][g], 'Component checksum mismatch: '+g)
            with zipfile.ZipFile(path) as z:
                require(sorted(z.namelist()) == names, 'Component file list differs: '+g)
                for n in names:
                    total += z.getinfo(n).file_size
                    require(total < 1 << 30, 'Oversized update')
                    (target/n).parent.mkdir(parents=True, exist_ok=True)
                    with z.open(n) as src, (target/n).open('xb') as dst:
                        shutil.copyfileobj(src, dst)
            print('YUDI_FETCHED',g,path.stat().st_size)
        verify(target, files, rev)
        require(graphics(target) == meta.get('graphics', 'legacy'), 'Graphics profile mismatch')
        target.rename(dest)
    print('YUDI_UPDATE_READY',rev,dest)


def read(url, limit, dest=None):
    with urlopen(Request(url,headers={'User-Agent':'yudi-updater'}), timeout=90) as r:
        require(r.geturl().startswith('https://'), 'Insecure download')
        if dest is None:
            data = r.read(limit+1)
            require(len(data) <= limit, 'Oversized metadata')
            return json.loads(data)
        with dest.open('xb') as f:
            for block in iter(lambda:r.read(1<<20), b''):
                require(f.tell()+len(block) <= limit, 'Oversized component')
                f.write(block)


def fetch(tag, dest, prior=KIT):
    require(re.fullmatch(TAG,tag), 'Use a runtime-vX.Y.Z release tag')
    info = read(f'https://api.github.com/repos/{REPO}/releases/tags/{tag}', 2<<20)
    require(info['tag_name']==tag and not info['draft'], 'Wrong or draft release')
    assets = {a['name']:a for a in info['assets'] if a['state']=='uploaded'}
    match = [n for n in assets if re.fullmatch(r'yudi-runtime-26B123-[a-f0-9]{40}\.json', n)]
    require(len(match)==1, 'No compatible yudi runtime manifest')
    def download(name, out):
        asset = assets[name]
        url = f'https://github.com/{REPO}/releases/download/{tag}/{name}'
        require(asset['browser_download_url']==url and
                0 < asset['size'] <= (1<<20 if name.endswith('.json') else 300<<20), 'Unexpected release asset')
        read(url,asset['size'],out)
        require(out.stat().st_size==asset['size'] and asset.get('digest')=='sha256:'+sha(out),
                'Missing or wrong GitHub digest: '+name)
        return out
    with tempfile.TemporaryDirectory() as tmp:
        meta=json.loads(download(match[0],Path(tmp)/'index.json').read_bytes())
    require(match[0]=='yudi-runtime-26B123-'+meta['revision']+'.json', 'Wrong release identity')
    profile = 'b13' if re.search(r'-b13(?:[.]|$)', tag) else 'legacy'
    require(meta.get('graphics', 'legacy') == profile, 'Unexpected release graphics profile')
    rebuild(meta,prior,dest,download)


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('pack','fetch'))
    parser.add_argument('--kit',type=Path,default=KIT)
    parser.add_argument('--tag')
    parser.add_argument('--output',type=Path,required=True)
    a=parser.parse_args()
    try:
        if a.action=='pack':
            pack(a.kit.resolve(),a.output)
        else:
            fetch(a.tag or '',a.output,a.kit.resolve())
    except (ValueError, OSError, KeyError, TypeError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
