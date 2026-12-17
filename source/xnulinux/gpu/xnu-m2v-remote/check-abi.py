#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""No Apple SDK, GPU or live guest required. Only load the native Linux client."""
import ctypes as C
from pathlib import Path
import re
import subprocess
import sys

HERE = Path(__file__).resolve().parent
HEADER = HERE.parent / 'xnu-cpu-metal/src/xnu-m2v-bridge/include/xnu_m2v.h'


def check_exports(out):
    api = re.sub(r'/\*.*?\*/|//[^\n]*', '', HEADER.read_text(), flags=re.S)
    wanted = set(re.findall(r'\b(xm2v_\w+)\s*\(', api))
    binary = out / 'libxnu_m2v_remote.so'
    symbols = subprocess.check_output(['nm', '-D', '--defined-only', str(binary)], text=True)
    actual = set(re.findall(r' T (xm2v_\w+)$', symbols, flags=re.M))
    if not wanted or actual != wanted:
        raise RuntimeError(f'missing={wanted-actual} extra={actual-wanted}')
    print(f'client exports match all {len(wanted)} declarations')
    return binary


def check_contexts(binary):
    library = C.CDLL(str(binary))
    ptr = C.c_void_p
    called, released = [], []
    callback_type = C.CFUNCTYPE(None, ptr)
    callback = callback_type(called.append)
    release = callback_type(released.append)
    for i, name in enumerate(('seeded_host_copy', 'seeded_retained_host_copy',
                              'versioned_retained_host_copy'), 1):
        func = getattr(library, 'xm2v_buffer_new_' + name)
        func.restype = ptr
        func.argtypes = [ptr, ptr, C.c_uint64, C.c_uint64, ptr, ptr] + [ptr] * (i == 3) + [callback_type, ptr]
        if func(None, None, 0, 0, None, None, *([None] * (i == 3)), release, i):
            raise RuntimeError('accepted an unmappable surface')
    for i, stage in enumerate(('scheduled', 'completed'), 4):
        func = getattr(library, 'xm2v_command_buffer_add_' + stage + '_handler')
        func.restype = C.c_bool
        func.argtypes = [ptr, callback_type, ptr, callback_type]
        if func(None, callback, i, release):
            raise RuntimeError('unexpected handler registration')
    keep = library.xm2v_command_buffer_keep_failed_external_backing
    keep.argtypes, keep.restype = [ptr, ptr, callback_type], None
    keep(None, 6, release)
    if called or released != list(range(1, 7)):
        raise RuntimeError(f'callback={called} release={released}')
    print('unsupported contexts released once, no false completion')


if __name__ == '__main__':
    check_contexts(check_exports(Path(sys.argv[1]).resolve()))
