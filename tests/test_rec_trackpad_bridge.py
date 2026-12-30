# SPDX-License-Identifier: MIT
"""The deployed bridge recipe with scrolling: real sources and compiler, no kit.

ANLAND_REPO is an Anland checkout. Linking needs the private runtime and is
replaced, everything before it is the recipe itself.
"""
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
ANLAND = os.environ.get('ANLAND_REPO')
CC = 'aarch64-linux-gnu-gcc'


@unittest.skipUnless(ANLAND and shutil.which(CC), 'set ANLAND_REPO and install '+CC)
class Bridge(unittest.TestCase):
    def test_recipe(self):
        module = runpy.run_path(str(ROOT/'tools/boot-menu/trackpad/bridge.py'))
        real, compiled = runpy.run_path, {}

        def load(path, *args, **kw):
            m = real(path, *args, **kw)
            if Path(path).name != 'build-input-bridge.py':
                return m

            def compile_bridge(work, vulkan, binary):
                folder = compile_bridge.__globals__['BRIDGE']
                (work/'abi.h').write_text('#include "anland_device.h"\n#include "YudiPenWire.h"\n')
                sp.run([CC, '-O2', '-Wall', '-Wextra', '-Werror', '-DYUDI_REC_PEN=1', '-I', folder, '-I', m['COMMON'], '-I', m['WIRE'].parent, '-I.',
                        '-include', 'abi.h', '-MMD', '-MF', 'deps', '-c', folder/'mac-anland-fixed-shared.c', '-o', binary], cwd=work, check=True)
                compiled['text'] = (folder/'mac-anland-fixed-shared.c').read_text()
                compiled['deps'] = (work/'deps').read_text()
                return {'inputs': {str((folder/n).relative_to(ROOT)): m['sha'](folder/n)
                                   for n in ('bridge-scroll.h', 'host.h', 'bridge-pen.h', 'mac-anland-fixed-shared.c')}, 'vulkan_headers': {}}
            # The recipe redirects this function's own BRIDGE.
            compile_bridge = type(compile_bridge)(compile_bridge.__code__, dict(globals(), **m), None, None, compile_bridge.__closure__)
            m.update(compile_bridge=compile_bridge, runtime=lambda *a: 'kit', verify_abi=lambda *a: {})
            return m
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d, mock.patch('runpy.run_path', load):
            receipt = module['recipe']()(Path(d), Path(d), Path(ANLAND), Path(d))
        self.assertIn('bridge_scroll(ev.pointer_axis.axis', compiled['text'])
        self.assertIn('yp_drain(&keyboard,in_fd);', compiled['text'])
        self.assertIn('bridge-scroll.h', compiled['deps'])
        self.assertIn('tools/boot-menu/trackpad/bridge-scroll.h', receipt['inputs'])


if __name__ == '__main__':
    unittest.main()
