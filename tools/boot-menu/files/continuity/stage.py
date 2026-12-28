#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project only the Finder sender. The paired recovery still serves the previous ZIP."""
import argparse
from hashlib import sha256
import io
from pathlib import Path
import runpy
import zipfile

FILES=Path(__file__).resolve().parents[1]
BASE=runpy.run_path(str(FILES/'workday/stage.py'))
INPUT='789ef796ead9bf907c0a703c8bc2b89692ecf8520f0ec13e694289d2e5f0b55b'
CLIENT='1117531a232ac6afbd85913c9024756ece4357969c2fe4f96e2615ffccb54e5f'


def sender(source):
    if sha256(source.encode()).hexdigest()!=CLIENT:
        raise ValueError('expected workday sender')
    edit=BASE['edit']
    # A socket error cannot distinguish a lost 201 from an upload that never
    # reached REC. Arm immediately before the first potentially final write.
    marker='my ($stage, $inode, $published, $dialog);'
    s=edit(source,marker,marker+'\nour $awaiting_receipt;')
    marker='    local $SIG{PIPE} = \'IGNORE\';'
    s=edit(s,marker,marker+'\n    local $awaiting_receipt = 0;')
    marker="    my $method = $send ? 'PUT' : 'GET';"
    s=edit(s,marker,marker+'\n    $awaiting_receipt = 1 if $send && !$size;')
    marker='                or die "source-changed\\n";'
    s=edit(s,marker,marker+'\n            $awaiting_receipt = 1;')
    marker='        # A valid reply covers only the transmitted bytes.'
    s=edit(s,marker,'        $awaiting_receipt = 0;\n'+marker)
    marker='        return 8 if $reason eq "sent-snapshot\\n";'
    s=edit(s,marker,marker+'\n        return 9 if $awaiting_receipt;')
    marker='    my $note = $rc == 8 ?'
    return edit(s,marker,'''    my $note = $rc == 9 ? '发送后未收到完整确认。平板可能已保存副本。请保留原件，先检查平板收件目录，确认缺失后再重新授权发送。' :
        $rc == 8 ?''')


def project(raw):
    if sha256(raw).hexdigest()!=INPUT:
        raise ValueError('expected e7f4e3b6 six-member archive')
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as before, zipfile.ZipFile(output,'w') as after:
        for item in before.infolist():
            body=before.read(item)
            if item.filename==BASE['CLIENT']:
                body=sender(body.decode()).encode()
            after.writestr(item,body)
    return output.getvalue()


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('archive',type=Path)
    cli.add_argument('output',type=Path)
    args=cli.parse_args()
    result=project(args.archive.read_bytes())
    with args.output.open('xb') as out:
        out.write(result)
    print(sha256(result).hexdigest())
