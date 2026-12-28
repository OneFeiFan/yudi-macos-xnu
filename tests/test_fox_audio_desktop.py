#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Negative cases need no SDK, kernel tree, sound device or private files."""
from pathlib import Path
import runpy
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
HOST=runpy.run_path(str(ROOT/'tools/boot-menu/audio-work/desktop/companion.py'))
B=HOST['B']


class DesktopAudio(unittest.TestCase):
    def setUp(self):
        self.shm=B['SHM']
        self.names=[B['R']['PREFIX']+n for n in B['K']['BASE']]
        entries={('base'+str(i)):i for i in range(75)}
        entries.update((name,i+75) for i,name in enumerate(self.names))
        self.before=SimpleNamespace(entries=entries,rows={n:n for n in entries})
        self.after=SimpleNamespace(entries={**entries,self.shm:83},rows={**self.before.rows,self.shm:'audio'})
        get=patch.dict(B['K'],{'registrations':lambda kc:kc.rows})
        get.start()
        self.addCleanup(get.stop)

    def test_admission(self):
        B['require_eight'](self.before)
        self.assertEqual(B['check_append'](self.before,self.after),self.after.rows)
        with self.assertRaises(ValueError):
            B['require_eight'](self.after)
        self.before.rows[self.shm]='stray registration'
        with self.assertRaises(ValueError):
            B['require_eight'](self.before)

    def test_wrong_order(self):
        entries=self.after.entries
        entries[self.names[-1]]=entries.pop(self.names[-1])
        with self.assertRaises(ValueError):
            B['check_append'](self.before,self.after)

    def test_previous_driver(self):
        for n in self.names:
            with self.subTest(driver=n):
                with patch.dict(self.after.rows,{n:'wrong personality'}),self.assertRaises(ValueError):
                    B['check_append'](self.before,self.after)
                with patch.dict(self.after.entries,{n:'wrong address'}),self.assertRaises(ValueError):
                    B['check_append'](self.before,self.after)

    def test_module_binding(self):
        old=ROOT/'tools/boot-menu/rec-wlan.py'
        new=Path(__file__).resolve()
        base={'parmtype=rec_wifi:bool','vermagic=matching'}
        flags=base|{'parmtype=rec_audio:bool'}
        names={'ra_map','ra_open','ra_close','ra_poll','rec_audio','rec_wifi','yw_departure'}
        current={'retained':123,'extra':456}
        versions=dict(current)
        def module(path):
            return (base,{'retained':123},set()) if path==old else (flags,current,names)
        check=HOST['check_module']
        with patch.dict(check.__globals__,{'module_info':module}):
            self.assertEqual(check(old,new,versions)['added'],['extra'])
            for k in ('retained','extra'):
                with patch.dict(current,{k:789}),self.assertRaises(ValueError):
                    check(old,new,versions)
            for k in ('rec_wifi','yw_departure','ra_map'):
                names.remove(k)
                with self.assertRaises(ValueError):
                    check(old,new,versions)
                names.add(k)
            flags.add('new parameter')
            with self.assertRaises(ValueError):
                check(old,new,versions)


if __name__=='__main__':
    unittest.main()
