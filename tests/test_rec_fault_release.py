# SPDX-License-Identifier: MIT
"""Run the actual receipt filters, never the device control path."""
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

MENU = Path(__file__).resolve().parents[1]/'tools/boot-menu'
SCRIPT = (MENU/'cpu-core/fault-release.sh').read_text()
WORK = """t event=supervisor_start pid=12 boot_id=aa
t event=worker_start pid=14 starttime=37
t event=worker_exit pid=14 exit_code=0
t event=supervisor_exit exit_code=0
"""
TRACE = """old guest halted, run ended
t YUDI_STARTUP_CAPTURE_READY zero-diag-recovery-aa-10
t fki: xnu: XNU panic:
t fki: xnu: run stopped by the host (stop_run)
t fki: xnu: run ended by stage hook
"""


def accepts(source, first, data, **fields):
    pos = source.index("'", source.index("awk -v "+first+"="))
    program = source[pos+1:source.index("'", pos+1)]
    args = ['awk']
    for key, value in fields.items():
        args.extend(['-v', f'{key}={value}'])
    return sp.run(args+[program], input=data, text=True).returncode == 0


class Recovery(unittest.TestCase):
    def test_workers(self):
        def ok(text):
            return accepts(SCRIPT, 'pid', text, pid=14, stamp=37, boot='aa')
        self.assertTrue(ok(WORK))
        for old, new in [('pid=14', 'pid=15'), ('starttime=37','starttime=38'),
                         ('aa','bb'), ('exit_code=0','exit_code=1'),
                         ('supervisor_exit','bad')]:
            self.assertFalse(ok(WORK.replace(old,new)))
        self.assertFalse(ok(WORK+WORK))

    def test_stop(self):
        def ok(text):
            return accepts(SCRIPT, 'tag', text, tag='zero-diag-recovery-aa-10')
        self.assertTrue(ok(TRACE))
        for phrase in ('panic:', 'stop_run', 'by stage hook', 'aa-10'):
            self.assertFalse(ok(TRACE.replace(phrase, 'other')))
        for extra in ('guest halted, run ended', 'guest requested restart',
                      'CPU did not leave XNU','arm_init returned', TRACE):
            self.assertFalse(ok(TRACE+extra+'\n'))
        self.assertFalse(ok(TRACE.replace('t fki: xnu: XNU panic:\n','')+
                            't fki: xnu: XNU panic:\n'))

    def test_copy_scope(self):
        code = """#define main device_main
#include "release-idle.c"
#undef main
int main(int argc, char **argv) { return argc==2 && safe_name(argv[1]) ? 0 : 1; }
"""
        standard = '/data/local/tmp/yudi-kit-'+'0'*20+'/work.img'
        copy = '/data/local/tmp/.fki-extents-0123abcd-0101/incident-27/work.img'
        with tempfile.TemporaryDirectory() as d:
            exe=Path(d)/'probe'
            for special in [True,False]:
                sp.run(['cc','-std=c11','-Wall','-Wextra','-Werror',
                        *(['-DYUDI_REC_INCIDENT'] if special else []),
                        '-I', MENU/'memory','-x','c','-','-o',exe],
                       text=True,input=code,check=True)
                for path in [standard,copy,copy+'/..',copy.replace('-27','-027'),
                             copy.replace('-27','-12345678901'),copy.replace('abcd','abcX'),
                             copy.replace('0101/','101/'),copy.replace('27/','27/../'),
                             copy.replace('27/','/'),standard+'2',copy[:-1],'']:
                    self.assertEqual(sp.run([exe,path]).returncode,
                                     int(path != (copy if special else standard)),path)

    def test_no_automatic_teardown(self):
        for path in (MENU/'cpu-core/fault-release.sh', MENU/'clock-pair.sh'):
            sp.run(['sh','-n',path],check=True)
        self.assertLess(SCRIPT.index('|| die outstanding'),SCRIPT.index('kill -TERM'))
        self.assertLess(SCRIPT.index('|| die referenced'),SCRIPT.index('rmmod xnu'))
        self.assertLess(SCRIPT.index('[ "$mode" = release-host ] || exit 0'),
                        SCRIPT.index('kill -TERM'))
        for cmd in ('kill -9','kill -KILL','rmmod -f','rm -','select-kit.sh','reboot '):
            self.assertNotIn(cmd,SCRIPT)


if __name__=='__main__':
    unittest.main()
