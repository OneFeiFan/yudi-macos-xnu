#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Optional Finder-side update. The bound REC package and its first-download ZIP are read-only."""
import argparse
from hashlib import sha256
import io
from pathlib import Path
import runpy
import subprocess
import zipfile

FILES=Path(__file__).resolve().parent.parent
PLAIN='4821cb6e85d19639a91ae6561f11321acad241214b5d534335df34f9c984fd3c'
DESKTOP='e979e982187bf4ebb7dc768ee3de40f729b17b286ba503b5ff6e6134fc050621'
SOURCE='e9c26c465425e92c910a13d28979f17fd54316f1a2b43711c2b3842366ce7a64'
CLIENT='Yudi-Exchange/choose.pl'


def edit(data,old,new):
    if data.count(old)!=1:
        raise ValueError('unrecognized sender anchor')
    return data.replace(old,new)


def sender(source: str) -> str:
    """Keep receiving and on-wire bytes unchanged. Recheck the approved source on send."""
    if sha256(source.encode()).hexdigest()!=SOURCE:
        raise ValueError('review new Finder source')
    s=edit(source,'my ($in, $out, $size) = @_;','my ($in, $out, $size, $seal) = @_;')
    # REC requires exactly Content-Length before EOF. Withhold the last
    # block until the source is checked: closing early cannot commit a prefix.
    key='        put($out, $buf) if defined $out;'
    s=edit(s,key,'''        if ($seal && $size == $n) {
            at_end($in);
            $seal->($hash->clone->hexdigest);
        }
'''+key)
    key='    my ($source, $hash, $size) = (undef, \'\', 0);'
    s=edit(s,key+'\n    if ($send) {',key+'''
    my ($parent, $same_source);
    if ($send) {
        sysopen($parent, '.', O_RDONLY) or die;
        $same_source = sub {
            chosen_dir($parent, $path, $leaf);
            chosen_file($source, $leaf, $size);
        };''')
    key="    my $method = $send ? 'PUT' : 'GET';"
    s=edit(s,key,r'''    if ($send) {
        # Includes empty documents, for which the header is the entire request.
        eval { $same_source->(); 1 } or die "source-changed\n";
    }
'''+key)
    key='        die unless copy_exact($source, $socket, $size) eq $hash;'
    s=edit(s,key,r'''        copy_exact($source, $socket, $size, sub {
            my ($sent) = @_;
            eval { die unless $sent eq $hash; $same_source->(); 1 }
                or die "source-changed\n";
        });''')
    key="        die unless $status eq '201 Created' && $bytes == 0 && $digest eq $hash;\n        at_end($socket);"
    s=edit(s,key,key+r'''
        # A valid reply covers only the transmitted bytes. Editors can save
        # by atomic rename or by overwriting the same inode at the same size.
        eval {
            sysseek($source, 0, SEEK_SET) or die;
            die unless copy_exact($source, undef, $size) eq $hash;
            at_end($source);
            $same_source->();
            1;
        } or die "sent-snapshot\n";''')
    key=r'''        return 6 if $reason eq "exists\n";'''
    s=edit(s,key,key+r'''
        return 7 if $reason eq "source-changed\n";
        return 8 if $reason eq "sent-snapshot\n";''')
    key='    print $ok ? "FILE4 confirmed\\n"'
    s=edit(s,key,r'''    if ($reason eq "sent-snapshot\n") {
        print "FILE4 snapshot\n";
        return 8;
    }
'''+key)
    key="    my $note = $rc == 5 ?"
    return edit(s,key,'''    my $note = $rc == 8 ? '平板已收到先前版本。源文件已更新、移动或无法再次核实。请保留原件，核对两端后再决定是否另发。' :
        $rc == 7 ? '源文件在发送期间发生变化，未送完。请先保存文档，再重新选择。' :
        $rc == 5 ?''')


def project(raw: bytes) -> bytes:
    if sha256(raw).hexdigest() not in (PLAIN,DESKTOP):
        raise ValueError('expected the approved ordinary or desktop Finder ZIP')
    output=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src,zipfile.ZipFile(output,'w') as dst:
        for item in src.infolist():
            body=src.read(item)
            if item.filename==CLIENT:
                body=sender(body.decode()).encode()
            dst.writestr(item,body)
    return output.getvalue()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out',type=Path)
    parser.add_argument('--archive',type=Path,help='existing read-only desktop or ordinary ZIP')
    args=parser.parse_args()
    before=(args.archive.read_bytes() if args.archive else
            runpy.run_path(str(FILES.parent/'rec-files.py'))['finder']())
    data=project(before)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        client=z.read(CLIENT)
        subprocess.run(['/usr/bin/perl','-c','-'],input=client,check=True)
    with args.out.open('xb') as dst:
        dst.write(data)
    for name,body in [('base',before),('client',client),('zip',data)]:
        print(name,sha256(body).hexdigest())


if __name__=='__main__':
    main()
