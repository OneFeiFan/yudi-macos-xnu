#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project the exact failed-launcher guard without invalidating previous REC recipes."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[1]
SELECT = '46aee03d7130217e0cd962a45448259a410e29b7cc555665aa11dc44bf8a5ec4'
HEADER = '40db096a8712c1cf75de98825f1365b50e83df6e4320a5b3f2c59294df83d202'
PICKER = 'c3cb4d996f58ce3aec5e57f75bd1ee8b3eab7986137dfa28048f432ebfccf7da'
# Only one confirmed pre-frame failure. A halt/space/battery error does not qualify.
FAILED = '710b9aac16e6eaa88a93775f1b760ecde04a64bfab18d4614c76cfe77dbafc6f'
CURRENT = 'b547db4849179a974e1cc46b176a16ea4eef61d9e19491cf801e260e0f58a611'
OLD = '1b570cd7e1852319133b60e639b8b272e988671f7821412a50148b41bad6889f'


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def edit(text, old, new):
    if text.count(old) != 1:
        raise ValueError('unexpected selector anchor')
    return text.replace(old,new)


def header(source: str) -> str:
    if digest(source) not in (HEADER,PICKER):
        raise ValueError('review changed OrangeFox header')
    key = 'inline bool stage('
    source = edit(source,key,'''inline bool blocked_launcher(const std::string& sha) {
    return sha == "'''+FAILED+'''";
}

'''+key)
    source = edit(source,'if (!active_digest(data, sha))',
                  'if (!active_digest(data, sha) || blocked_launcher(sha))')
    return edit(source,'return current.size() == 64 && previous.size() == 64 &&',
                '''return current.size() == 64 && previous.size() == 64 &&
            !blocked_launcher(previous) &&''')


def selector(script: str) -> str:
    if digest(script) != SELECT:
        raise ValueError('review changed selection helper')
    s = edit(script,'reviewed=\n','''reviewed=
failed='''+FAILED+'''
persist() {
    # REC ships Toybox fsync. Never use a system-wide sync fallback.
    if [ "$rec" = 1 ] || command -v fsync >/dev/null 2>&1; then
        fsync "$1" || {
            echo "YUDI_SELECTION_UNCONFIRMED check-active-and-history" >&2
            exit 1
        }
    fi
}
permit_target() {
    if [ "$1" = "$failed" ]; then
        echo "YUDI_SELECTION_REFUSED known-failed-launcher" >&2
        exit 1
    fi
}
''')
    s = edit(s,'    3:restore-reviewed)', '''    4:restore-past-failed)
        mode=rescue
        test "$2" = '''+CURRENT+'''
        test "$3" = "$failed"
        test "$4" = '''+OLD+'''
        reviewed=$4 ;;
    3:restore-reviewed)''')
    key = '    if [ "$mode" = restore ]; then\n'
    s = edit(s,key,key+'        permit_target "$old"\n')
    s = edit(s,'    else\n        # The previous kit may need',
             '    elif [ "$old" != "$failed" ]; then\n        # The previous kit may need')
    s = edit(s,'        sh "$release/start.sh" --check\n    fi\n    # An interrupted',
             '''        if [ "$sha" != "$failed" ]; then sh "$release/start.sh" --check; fi
    fi
    # An interrupted''')
    # Write the rollback data before publishing the default. Flush the
    # runtime directory before discarding any previous selection record.
    key = '    mv "$tmp/new" "$active"'
    s = edit(s,key,'''    if [ -f "$active" ]; then
        persist "$slot/before.conf"
    else
        persist "$slot/no-default"
    fi
    persist "$slot"
    persist "$r"
    persist "$tmp/new"
'''+key)
    key = '        mv "$slot" "$tmp/restored"'
    if s.count(key) != 2:
        raise ValueError('unexpected recovery cleanup')
    s = s.replace(key,'        persist "$r"\n'+key)
    key = 'if ! sh "$check" --check "$r"; then'
    s = edit(s,key,'persist "$r"\n'+key)
    key = '    if test "$mode" = select; then mv "$slot" "$tmp/failed"; fi'
    s = edit(s,key,'    persist "$r"\n'+key)
    # Last-mile check covers Android's unreviewed restore too. Never promote
    # the blocked selection, even if before.conf changed after GUI review.
    key = '    mv "$tmp/saved" "$active"\n'
    s = edit(s,key,'''    if [ "$rec" = 1 ]; then cmp -s "$tmp/bound" "$tmp/saved"; fi
    target=$(sed -n 's/^launcher_sha256=//p' "$tmp/saved")
    permit_target "$target"
    persist "$tmp/saved"
'''+key)
    s = edit(s,'case "$mode" in\nselect)\n',
             'case "$mode" in\n'+(HERE/'rescue.sh.in').read_text()+
             'select)\n    permit_target "$sha"\n')
    return s


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out',type=Path)
    parser.add_argument('--installer',type=Path)
    args = parser.parse_args()
    if args.installer:
        kit = args.installer
        base = (kit/'select-kit.sh').read_text()
        if (kit/'rec/tools/installer/select-kit.sh').read_text()!=base:
            raise ValueError('installer selection scripts differ')
        gui = (kit/'rec/tools/boot-menu/yudi-once.hpp').read_text()
    else:
        base = (TOOLS/'installer/select-kit.sh').read_text()
        gui = (HERE.parent/'yudi-once.hpp').read_text()
    files = {'select-kit.sh':selector(base), 'yudi-once.hpp':header(gui)}
    subprocess.run(['sh','-n'],input=files['select-kit.sh'],text=True,check=True)
    args.out.mkdir(mode=0o700)
    for name,body in files.items():
        (args.out/name).write_text(body)
    print(json.dumps({k:digest(v) for k,v in files.items()},sort_keys=True))


if __name__=='__main__':
    main()
