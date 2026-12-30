# SPDX-License-Identifier: MIT
"""Check the incident disk name restrictions without accessing a device."""
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

MENU = Path(__file__).resolve().parents[1]/'tools/boot-menu'


class Recovery(unittest.TestCase):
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

    def test_retired_recovery_actions_are_absent(self):
        sp.run(['sh', '-n', MENU/'clock-pair.sh'], check=True)
        for name in ('cpu-core/fault-release.sh', 'wifi/native/ledger-exit.sh', 'wifi/native/rx-exit.sh'):
            self.assertFalse((MENU/name).exists(), name)


if __name__ == '__main__':
    unittest.main()
