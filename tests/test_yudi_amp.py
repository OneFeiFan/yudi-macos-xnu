# SPDX-License-Identifier: MIT
import runpy
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SELECT = (ROOT / "tools/boot-menu/cpu-core/amp.sh").read_text()

class Amp(unittest.TestCase):
    def test_package_selection(self):
        panel = runpy.run_path(str(ROOT/'tools/boot-menu/panel/assemble.py'))
        inject = panel['amp_probe']
        base = 'echo "FKI_REC_CPU cpus=$rec_cpus cpu_first=$rec_first"\n'
        module = b'parmtype=yudi_amp:bool\0xnu: YUDI_AMP E=0-3 P=4-7'
        meta = {}
        self.assertEqual(inject(base, b'legacy', meta), base)
        self.assertEqual(meta, {})
        with self.assertRaises(ValueError):
            inject(base, b'legacy', meta, required=True)
        assembled = inject(base, module, meta)
        self.assertEqual(assembled, base + SELECT)
        self.assertEqual(assembled, inject(base, module, {}, required=True))
        self.assertEqual(meta['amp_selector'], panel['digest'](ROOT/'tools/boot-menu/cpu-core/amp.sh'))
        with self.assertRaises(ValueError):
            inject(assembled, module, {})
        with self.assertRaises(ValueError):
            inject('unknown probe', module, {})

    def test_capacity_gate(self):
        script = ('set -eu\nrec_cpus=$1; rec_first=$2; top=$3; set -- original\n' +
                  SELECT.replace('/sys/devices/system/cpu', '"$top"') +
                  'printf "%s" "$*"')
        with tempfile.TemporaryDirectory() as work:
            def run(count=8, first=0):
                return subprocess.check_output(['sh', '-c', script, '--', str(count), str(first), work],
                                               text=True).splitlines()[-1]
            for cpu, capacity in enumerate([277]*4 + [832]*3 + [1024]):
                f = Path(work)/f'cpu{cpu}'/'cpu_capacity'
                f.parent.mkdir()
                f.write_text(str(capacity))
            self.assertEqual(run(), 'original yudi_amp=1')
            self.assertEqual(run(4,4), 'original')
            for cap in ['0','unknown','277','2048','']:
                f.write_text(cap)
                self.assertEqual(run(), 'original')
            f.unlink()
            self.assertEqual(run(), 'original')

    def test_boot_topology(self):
        src=(ROOT/'source/xnulinux/xnu-ko/xnu_main.c').read_text()
        start=src.index('static unsigned yudi_cluster_type(')
        impl=src[start:src.index('\n}',start)+2]
        test = """#include <stdbool.h>
#include <assert.h>
""" + impl + """
int main(void) {
    for(int i=0;i<8;i++){
        assert(yudi_cluster_type(1,0,8,i)==(i<4?'E':'P'));
        assert(yudi_cluster_type(0,0,8,i)=='P');
        assert(yudi_cluster_type(1,0,7,i)=='P');
        assert(yudi_cluster_type(1,4,4,i)=='P');
    }
}
"""
        with tempfile.TemporaryDirectory() as work:
            exe=Path(work)/'amp'
            subprocess.run(['cc','-std=c11','-Wall','-Werror','-x','c','-o',exe,'-'],input=test,text=True,check=True)
            subprocess.run([exe],check=True)

if __name__ == '__main__':
    unittest.main()
