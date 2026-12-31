# SPDX-License-Identifier: MIT
"""Switch the optional kernel configuration on and off around the real series.

K27_SOURCE is xnu-12377.121.6 with the DroidVM port series, before any hosted
patch. The script's own patch steps are run, never a build.
"""
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT/'source/xnulinux/scripts/vm-xnu-rebuild.sh'
SOURCE = os.environ.get('K27_SOURCE')
CONFIG, PORT = 'config/MASTER.arm64.bcm2837', 'osfmk/ipc/ipc_port.h'


def files():
    names = set()
    for p in (ROOT/'source/xnulinux/xnu-patches').rglob('*.patch'):
        names |= {l[6:].split('\t')[0] for l in p.read_text().splitlines() if l.startswith(('+++ b/', '--- a/'))}
    return names


class SigningPolicy(unittest.TestCase):
    def test_no_retired_override(self):
        patches = SCRIPT.parents[1]/'xnu-patches'
        for p in [*patches.rglob('*.patch'), patches/'include/linux64.h']:
            self.assertNotIn(b'linux64_amfi_off', p.read_bytes(), str(p))

    def test_stale_source_is_not_published(self):
        # A clean hunk can apply even when an obsolete helper survives elsewhere.
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            tree, patches = root/'tree', root/'patches'
            source = tree/'bsd/kern/kern_exec.c'
            source.parent.mkdir(parents=True)
            patches.mkdir()
            original = 'first\nold\nlast\n/* linux64_amfi_off */\n'
            source.write_text(original)
            (patches/'update.patch').write_text(
                '--- a/bsd/kern/kern_exec.c\n+++ b/bsd/kern/kern_exec.c\n'
                '@@ -1,3 +1,3 @@\n first\n-old\n+new\n last\n')
            result = sp.run(['python3', '-IB', SCRIPT.with_name('apply-hosted-patches.py'),
                             tree, patches], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Retired signing override', result.stderr)
            self.assertEqual(source.read_text(), original)


@unittest.skipUnless(SOURCE, 'set K27_SOURCE to the prepared k27 tree')
class Assertions(unittest.TestCase):
    def test_switch(self):
        text = SCRIPT.read_text()
        # From the first setting to the last patch, without the build.
        steps = text[text.index('P="$src/xnu-patches"'):text.index("# the machine layer's headers")]
        with tempfile.TemporaryDirectory() as d:
            tree = Path(d)/'xnu'
            for n in files():
                if (Path(SOURCE)/n).is_file():
                    (tree/n).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(Path(SOURCE)/n, tree/n)

            def run(value, events='0'):
                sp.run(['bash', '-ec', f'src={ROOT}/source/xnulinux; T={tree}\n'+steps], check=True, stdout=sp.DEVNULL,
                       env=dict(os.environ, XNU_ASSERTIONS=value, XNU_HOST_EVENTS=events))
                return {p.relative_to(tree): p.read_bytes() for p in tree.rglob('*') if p.is_file()}
            plain = run('1')
            fast = run('0')
            self.assertEqual({str(k) for k in fast if fast[k] != plain[k]}, {CONFIG, PORT, 'iokit/conf/Makefile.template'})
            dev = next(l for l in fast[Path(CONFIG)].decode().splitlines() if 'KERNEL_DEV =' in l)
            self.assertNotIn('mach_assert', dev)
            self.assertNotIn('proc_ref_debug', dev)
            self.assertEqual(run('0'), fast)   # again
            self.assertEqual(run('1'), plain)  # and back
            # The GPU driver's interrupt, alone and with the other.
            events = run('1', '1')
            self.assertEqual({str(k) for k in events if events[k] != plain[k]}, {'osfmk/arm/machine_routines_common.c'})
            text = events[Path('osfmk/arm/machine_routines_common.c')].decode()
            self.assertEqual(text.count('linux64_host_event_handler(linux64') + text.count('handler(linux64_host_event_arg)'), 1)
            both = run('0', '1')
            self.assertEqual({k for k in both if both[k] != plain[k]}, {k for k in plain if fast[k] != plain[k] or events[k] != plain[k]})
            self.assertEqual(run('1'), plain)
            for bad in (('yes',), ('1', 'yes')):
                with self.assertRaises(sp.CalledProcessError):
                    run(*bad)


if __name__ == '__main__':
    unittest.main()
