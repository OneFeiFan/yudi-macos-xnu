#!/usr/bin/env python3
"""Download a verified yudi installation kit via an authenticated GitHub CLI."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import zipfile


def api(repo, path, *, out=subprocess.PIPE):
    return subprocess.run(['gh', 'api', 'repos/' + repo + '/actions/' + path],
                          check=True, stdout=out).stdout


def check(ok, message):
    if not ok:
        raise ValueError(message)


def extract(archive, directory, expected):
    h = hashlib.sha256()
    with archive.open('rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    check('sha256:' + h.hexdigest() == expected, 'GitHub artifact SHA-256 mismatch')
    with zipfile.ZipFile(archive) as z:
        seen = set()
        total = 0
        for info in z.infolist():
            name = Path(info.filename)
            total += info.file_size
            check(not name.is_absolute() and '..' not in name.parts and name not in seen and
                  not stat.S_ISLNK(info.external_attr >> 16) and total < 1 << 30, 'Unsafe or unexpected archive')
            seen.add(name)
        check({Path('yudi.py'), Path('SHA256SUMS'), Path('REVISIONS.json')} <= seen, 'Wrong installer version')
        z.extractall(directory)
    for row in (directory/'SHA256SUMS').read_text().splitlines():
        digest, _, name = row.partition('  ')
        check(Path(name) in seen and (directory/name).is_file(), 'Unlisted file path')
        check(hashlib.sha256((directory/name).read_bytes()).hexdigest() == digest, 'Failed checksum: ' + name)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--repo', default='OneFeiFan/yudi-macos-xnu')
    p.add_argument('--branch', default='main')
    p.add_argument('--graphics', choices=('legacy', 'b13'), default='legacy')
    p.add_argument('--run', type=int)
    p.add_argument('--output', type=Path, default=Path('yudi-kit'))
    args = p.parse_args()
    os.umask(0o077)
    check(shutil.which('gh'), 'Install and authenticate gh, or download yudi-install-kit from GitHub Actions')
    check(not args.output.exists() and not args.output.is_symlink(), 'Choose a new output folder')
    check(re.fullmatch('[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+', args.repo) and
          re.fullmatch('[A-Za-z0-9_./-]+', args.branch), 'Invalid repo or branch')
    run_id = args.run
    if not run_id:
        path = 'workflows/install-kit.yml/runs?status=success&branch=' + args.branch + '&per_page=50'
        runs = json.loads(api(args.repo, path))['workflow_runs']
        run_id = next((r['id'] for r in runs if r['event'] in ('push', 'workflow_dispatch')
                       and (r.get('display_title') == 'Yudi install kit · b13') == (args.graphics == 'b13')), None)
    check(run_id, 'No successful installation kit run for this branch')
    run = json.loads(api(args.repo, f'runs/{run_id}'))
    check(run['conclusion'] == 'success' and run['head_branch'] == args.branch and
          run['path'] == '.github/workflows/install-kit.yml' and run['event'] in ('push', 'workflow_dispatch')
          and run['head_repository']['full_name'].lower() == args.repo.lower(), 'Wrong workflow, repository or branch')
    assets = json.loads(api(args.repo, f'runs/{run_id}/artifacts?per_page=100'))['artifacts']
    found = [a for a in assets if a['name'] == 'yudi-install-kit' and not a['expired']]
    check(len(found) == 1, 'Missing or expired installer. Run Build yudi installation kit on the desired revision.')
    asset = found[0]
    check(asset['size_in_bytes'] < 1 << 30 and asset.get('digest'), 'Missing digest or unexpected artifact size')
    with tempfile.TemporaryDirectory(dir=args.output.parent) as temp:
        folder = Path(temp)
        package = folder/'kit.zip'
        with package.open('xb') as output:
            api(args.repo, 'artifacts/' + str(asset['id']) + '/zip', out=output)
        extract(package, folder/'kit', asset['digest'])
        check(json.loads((folder/'kit/REVISIONS.json').read_text())['installer'] == run['head_sha'],
              'Installer revision mismatch')
        manifest = json.loads((folder/'kit/guest/release/MANIFEST.json').read_text())
        check(manifest.get('graphics', 'legacy') == args.graphics, 'Unexpected graphics profile')
        (folder/'kit').rename(args.output)
    print('Verified', run['html_url'], asset['digest'], args.output)


if __name__ == '__main__':
    main()
