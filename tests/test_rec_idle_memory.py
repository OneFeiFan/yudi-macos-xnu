# SPDX-License-Identifier: MIT
"""Run only on synthetic, disposable work disks. Never issue adb commands."""
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

MEM = Path(__file__).resolve().parents[1] / "tools/boot-menu/memory"


class Idle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.disk = self.root / 'work.img'
        self.disk.write_bytes(b'not a real disk\n')
        self.disk.chmod(0o600)

    def compile(self, name, source):
        sp.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                '-I', str(MEM), '-x', 'c', '-', '-o', name],
               cwd=self.root, input=source, text=True, check=True)

    def test_resident(self):
        self.compile("residency", '#include "residency.c"\n')
        disk = self.disk
        exe = self.root / 'residency'
        result = sp.check_output([exe, disk], text=True)
        self.assertRegex(result, r'size_bytes=16 resident_kib=\d+ changed=0')
        link = self.root / 'alias'
        link.symlink_to(disk)
        self.assertEqual(sp.run([exe, link]).returncode, 3)
        link.unlink()
        os.link(disk, link)
        self.assertEqual(sp.run([exe, disk]).returncode, 3)

    def test_identity_and_exclusion(self):
        self.compile("cache-test", r'''
#define main release_command
#include "release-idle.c"
#undef main
#include <assert.h>
int main(void) {
    const char *key = "/data/local/tmp/yudi-kit-0123456789abcdef0123/work.img";
    assert(safe_name(key));
    assert(!safe_name("/data/local/tmp/yudi-kit-0123456789abcdef0123/mac2.img"));
    assert(!safe_name("/data/local/tmp/yudi-kit-0123456789abcdef0123/../work.img"));
    assert(!safe_name("/data/local/tmp/yudi-kit-0123456789abcdef012/work.img"));
    int fd = open("work.img", O_RDONLY);
    int other = open("work.img", O_RDONLY);
    struct stat st;
    assert(fd >= 0 && other >= 0 && !fstat(fd, &st));
    assert(release_pages(fd, st.st_ino + 1, 16) == 3);
    assert(release_pages(fd, st.st_ino, 15) == 3);
    assert(!fchmod(fd, 0644) && release_pages(fd, st.st_ino, 16) == 3);
    assert(!fchmod(fd, 0600) && !link("work.img", "extra"));
    assert(release_pages(fd, st.st_ino, 16) == 3);
    assert(!unlink("extra"));
    struct statfs fs;
    assert(!fstatfs(fd, &fs));
    if (fs.f_type == EXT4_SUPER_MAGIC || fs.f_type == F2FS_SUPER_MAGIC) {
        assert(!flock(other, LOCK_EX | LOCK_NB));
        assert(release_pages(fd, st.st_ino, 16) == 4);
        close(other);
        assert(release_pages(fd, st.st_ino, 16) == 0);
    } else assert(release_pages(fd, st.st_ino, 16) == 3);
    close(fd);
    return 0;
}
''')
        sp.run([self.root / 'cache-test'], cwd=self.root, check=True)
        self.assertEqual(self.disk.read_bytes(), b'not a real disk\n')

    def test_return_pair(self):
        root = self.root
        code = (MEM / 'after-return.sh').read_text()
        for old, new in (('/data/adb/yudi-macos', '.'), ('/proc/sys/kernel/random/boot_id', 'boot'),
                         ('/proc/meminfo', 'meminfo'), ('/system/bin/yudi-launch.sh', './launcher')):
            code = code.replace(old, new)
        env = r"""
id() { echo 0; }
getprop() {
    case "$1" in ro.product.device) echo yudi;; init.svc.recovery) echo running;;
        twrp.user.0.decrypt) echo 1;; esac
}
stat() {
    if [ "$2" = '%u:%g:%a:%h' ]; then echo 0:0:600:1; else command stat "$@"; fi
}
"""
        (root/'guard').write_text(env+code)
        digest = 'd'*64
        rev = 'kit-'+digest[:16]
        kit = root/'releases'/rev
        kit.mkdir(parents=True)
        (root/'boot').write_text('boot\n')
        (root/'meminfo').write_text('Writeback: 0 kB\n')
        (root/'launcher').write_text('exit 0\n')
        (kit/'start.sh').write_text('exit 0\n')
        (kit/'WORK-DISK').write_text(str(self.disk)+'\n')
        for name, body in [('residency', 'exit 0'), ('release-idle', 'echo "$@" >> requested')]:
            p = root/name
            p.write_text('#!/bin/sh\n'+body+'\n')
            p.chmod(0o700)
        (root/'active.conf').write_text(f'revision={rev}\nlauncher_sha256={digest}\n')
        result = root/'.recovery-result'
        receipt = f'format=YUDI_REC1\nlauncher_sha256={digest}\nsession=boot-2\nstep=return\nstatus=returned\nreason=none\n'
        request = root/'requested'
        def run(expected, session='boot-2'):
            r = sp.run(['sh', 'guard', digest, session], cwd=root, capture_output=True, text=True)
            self.assertEqual(r.returncode, expected, r.stderr)
            if expected:
                self.assertFalse(request.exists())
        result.write_text(receipt.replace('returned', 'running'))
        run(2)
        result.write_text(receipt)
        run(2, 'old-2')
        run(2, 'boot-3')
        template = (MEM.parents[1]/'device-launch/boot-probe.sh').read_text()
        inode = self.disk.stat().st_ino
        probe = kit/'boot-probe.sh'
        def bind(i):
            probe.write_text(template.replace('@WORK_DISK@', str(self.disk))
                             .replace('@DISK_ID@', f'{i} 16'))
        bind(inode+1)
        run(2)
        bind(inode)
        (kit/'start.sh').write_text('exit 1\n')
        run(2)
        (kit/'start.sh').write_text('exit 0\n')
        run(0)
        self.assertEqual(request.read_text(), f'{self.disk} {inode} 16\n')


if __name__ == '__main__':
    unittest.main()
