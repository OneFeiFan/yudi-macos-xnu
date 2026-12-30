#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Cross-build the standalone recovery's original file helpers and transfer archive."""
from hashlib import sha256
import io
from pathlib import Path
import runpy
import shutil
import stat
import subprocess as sp
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MENU = ROOT / 'tools/boot-menu'
FILES = MENU / 'files'
APP = 'YudiWiFiConfirm.app/Contents/'
EXE = APP + 'MacOS/YudiWiFiConfirm'
LIB = ('ld-linux-aarch64.so.1', 'libc.so.6', 'libcrypto.so.3')


def check(blob, digest):
    if sha256(blob).hexdigest() != digest:
        raise ValueError(f'expected {digest}, got {sha256(blob).hexdigest()}')
    return blob


def archive(client):
    # rec-files.py's six file layout, using freshly linked resources only.
    entries = {name: (FILES / name).read_bytes() for name in ('Exchange.command', 'choose.pl', 'README.md')}
    entries['LICENSE'] = (ROOT / 'LICENSE').read_bytes()
    entries[APP + 'Info.plist'] = (client / APP / 'Info.plist').read_bytes()
    entries[EXE] = check((client / EXE).read_bytes(),
                         'c65499782ef9d02d84fcabebda817802097e64c53034b2b8fc76421cbfbf258b')
    entries['README.md'] += (FILES / 'onboard/desktop.md').read_bytes()
    out = io.BytesIO()
    with zipfile.ZipFile(out, 'w') as z:
        for name, data in entries.items():
            item = zipfile.ZipInfo('Yudi-Exchange/' + name)
            mode = 0o755 if name in ('Exchange.command', EXE) else 0o644
            item.create_system = 3
            item.external_attr = (stat.S_IFREG | mode) << 16
            z.writestr(item, data, compress_type=zipfile.ZIP_STORED)
    data = out.getvalue()
    for name in ('workday', 'continuity'):
        data = runpy.run_path(str(FILES / name / 'stage.py'))['project'](data)
    return check(data, '5bae5974115ff0695cf0a16cf5fa63c2147cb55036e363017bd96641ab4185a5')


def controllers(work, data):
    # The same two pinned C projections as files/pick-stage.py and first/stage.py,
    # independent of their unrelated networking and installer inputs.
    base = work / 'picker'
    first = work / 'first'
    base.mkdir()
    first.mkdir()
    auth = (FILES / 'authorize.c').read_text().replace('pipe_end(4,O_WRONLY)', 'pipe_end(4,O_RDONLY)')
    body = (FILES / 'exchange.c').read_text()
    body = body[:body.index('    unsigned char rnd[8];')] + '''    char token[17] = {0};
    if (!wait_io(4,POLLIN) || read(4,token,16)!=16 ||
        strspn(token,"0123456789abcdef")!=16 || !issue_grant()) goto done;
''' + body[body.index('    close(4);'):]
    (base / 'authorize.c').write_bytes(check(auth.encode(), '77776ce2636cf3e66dadf340c4af14d9ce1a9d4c654d395e76939202a700b6d2'))
    (base / 'exchange.c').write_bytes(check(body.encode(), '91dddbdf2d975ff5b634fd3ea66ed123e0d6788c5206963b44e4a185fa8dc638'))
    marker = 'int main(int argc,char **argv) {'
    (first / 'authorize.c').write_text(auth.replace(marker, marker + '''
    if (argc==4 && !strcmp(argv[1],"first")) {
        first_only=true;
        argv[1]="send";
    }'''))
    marker = 'int main(int argc, char **argv) {'
    body = body.replace(marker, '#include "read-only.h"\n\n' + marker)
    marker = '    if (!request(receive, token, &bytes, hash)) goto done;'
    (first / 'exchange.c').write_text(body.replace(marker, '''    if (first_only) {
        if (!receive && first_download(file,token,hash,st.st_size)) rc=0;
        goto done;
    }
''' + marker))
    (first / 'archive.h').write_text(f'''#define FIRST_SIZE {len(data)}
#define FIRST_LENGTH "{len(data)}"
#define FIRST_SHA "{sha256(data).hexdigest()}"
''')
    return [('yudi-file-picked', base), ('yudi-file-first', first)]


def build(private, work, client):
    work.mkdir()
    dest = work / 'system/bin/yudi-files'
    dest.mkdir(parents=True)
    data = archive(client)
    (dest / 'Yudi-Exchange.zip').write_bytes(data)
    wifi = private / 'wifi'
    deps = wifi / 'deps'
    packages = ('libssl-dev_3.0.13-0ubuntu3.18_arm64.deb', 'libssl3t64_3.0.13-0ubuntu3.18_arm64.deb')
    for name in packages:
        deb = deps / name
        digest = sha256(deb.read_bytes()).hexdigest()
        if f'{digest}  pool/main/o/openssl/{name}' not in (MENU / 'wifi/ubuntu-arm64.sha256').read_text().splitlines():
            raise ValueError('unrecognized OpenSSL package ' + name)
        sp.run(['dpkg-deb', '-x', deb, work / 'sys'], check=True)
    for name in LIB[:2]:
        shutil.copyfile(wifi / 'network' / name, dest / name)
    shutil.copyfile(work / 'sys/usr/lib/aarch64-linux-gnu/libcrypto.so.3', dest / LIB[2])
    nonshared = Path(sp.check_output(['aarch64-linux-gnu-gcc', '-print-file-name=libc_nonshared.a'], text=True).strip())
    if not nonshared.is_absolute() or not nonshared.is_file():
        raise ValueError('missing cross libc_nonshared.a')
    (work / 'link').mkdir()
    (work / 'link/libc.so').write_text(f'GROUP ( "{dest}/libc.so.6" "{nonshared}" AS_NEEDED ( "{dest}/ld-linux-aarch64.so.1" ) )\n')
    for name, folder in controllers(work, data):
        sp.run(['aarch64-linux-gnu-gcc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror',
                '-fPIE', '-pie', '-fstack-protector-strong', '-Wl,-z,noexecstack,-z,relro,-z,now',
                '-I', folder, '-I', FILES / 'first', '-I', FILES,
                '-I', work / 'sys/usr/include/aarch64-linux-gnu', '-I', work / 'sys/usr/include',
                '-L', work / 'link', '-Wl,-rpath-link,' + str(dest),
                folder / 'authorize.c', dest / LIB[2], '-o', dest / name], check=True)
    sp.run(['bash', MENU / 'wifi/approve/scan/build.sh', dest.parent / 'yudi-wifi-offers'], check=True)


if __name__ == '__main__':
    build(*(Path(arg).resolve() for arg in sys.argv[1:]))
