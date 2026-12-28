#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline negative checks for native driver identity. No KC or SDK required."""
from pathlib import Path
import runpy
import struct
import unittest

SRC = Path(__file__).resolve().parents[1]/'tools/boot-native/audio-owner/link-kc.py'
LINK = runpy.run_path(str(SRC))
BASE, PREFIX = LINK['BASE'], LINK['PREFIX']


def site(off, target, hop=0):
    # Same tuple contract as fileset_kc.Kernelcache.chained_sites().
    raw = (1 << 63) | (hop << 51) | (0xe4fe << 32) | target
    return off, raw, target, True, 0xe4fe, False, 0


class Image:
    def __init__(self, edges):
        self.edges = edges
        self.data = bytearray(512)
        for off, raw, *_ in edges:
            struct.pack_into('<Q', self.data, off, raw)

    def chained_sites(self):
        return iter(self.edges)

    def macho(self, bundle):
        start = BASE.index(bundle[len(PREFIX):])*32
        return dict(segments=[dict(name=name, va=start+i, fileoff=start+i, filesize=8)
                              for name, i in [('__TEXT_EXEC', 0), ('__DATA', 8), ('__DATA_CONST', 16)]])


class KcIdentity(unittest.TestCase):
    def setUp(self):
        self.old = Image([site(232, 17)])
        self.new = Image([site(232, 17, 6), site(256, 22)])
        self.sites = dict((s[0], s) for s in self.new.edges)
        self.shm = {'__DATA':dict(va=256, filesize=256)}

    def compare(self):
        return LINK['compare'](self.old, self.new, self.shm, self.sites)

    def test_allowed_next_hop_only(self):
        hops, digests, added = self.compare()
        self.assertEqual(hops, [dict(segment='__DATA', offset=0, distance=24)])
        self.assertEqual(list(digests), BASE)
        self.assertEqual(added, {256})

    def test_replaced_code_even_in_input_driver(self):
        for index, driver in enumerate(BASE):
            with self.subTest(driver=driver):
                self.new.data[index*32] = 1
                with self.assertRaisesRegex(ValueError, 'changed '+driver):
                    self.compare()
                self.new.data[index*32] = 0

    def test_stale_relocation(self):
        for edge in (site(232, 18, 6), site(232, 17, 7)):
            with self.subTest(edge=edge):
                self.sites[232] = edge
                with self.assertRaisesRegex(ValueError, 'unexpected relocation'):
                    self.compare()
        with self.assertRaisesRegex(ValueError, 'unexpected relocation'):
            LINK['chain_advance'](site(232, 17), site(232, 17), {256})
        del self.sites[232]
        with self.assertRaisesRegex(ValueError, 'lost an input fixup'):
            self.compare()

    def test_unrelated_bytes(self):
        self.new.data[241] = 1
        with self.assertRaisesRegex(ValueError, 'changed driver payload'):
            self.compare()

    def test_kmod_entrypoint(self):
        self.shm.update(__TEXT_EXEC=dict(va=32, filesize=32),
                        __DATA_CONST=dict(sections=[dict(name='__mod_init_func', size=8, va=400)]))
        edges = {436:site(436, 32), 444:site(444, 36), 400:site(400, 40)}
        def check():
            LINK['kmod'](self.shm, edges, {'begin':0, 'end':4}, {'start':'begin', 'stop':'end'})
        check()
        edges[444] = site(444, 32)
        with self.assertRaisesRegex(ValueError, 'kmod stop'):
            check()
        edges[444] = site(444, 36)
        edges[400] = site(400, 128)
        with self.assertRaisesRegex(ValueError, 'initializer'):
            check()


if __name__ == '__main__':
    unittest.main()
