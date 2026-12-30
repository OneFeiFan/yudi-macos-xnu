#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read the ELF dependencies of the REC input and display bridge."""
import subprocess as sp


def symbols(path):
    imports, exports = set(), set()
    for line in sp.check_output(['readelf', '-W', '--dyn-syms', path], text=True).splitlines():
        f = line.split()
        if len(f) < 8 or not f[0].endswith(':') or f[4] == 'LOCAL':
            continue
        symbol = f[7].replace('@@', '@')
        if f[6] == 'UND':
            if f[4] != 'WEAK':
                imports.add(symbol)
        elif f[4] in ('GLOBAL', 'WEAK', 'UNIQUE'):
            exports.add(symbol)
            if '@@' in f[7]:
                exports.add(symbol.split('@')[0])
    return imports, exports
