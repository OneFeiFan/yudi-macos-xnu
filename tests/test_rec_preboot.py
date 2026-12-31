# SPDX-License-Identifier: MIT
"""Exercise the actual mount-by-role branch, with VFS_IOCTL supplied by the test."""
from pathlib import Path
import runpy
import subprocess as sp
import shutil
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'source/xnulinux'
PATCH=SRC/'xnu-patches/preboot/0032-linux64-system-preboot.patch'
UNIT=Path('bsd/vfs/vfs_syscalls.c')


class Relink(unittest.TestCase):
    def test_every_patch_is_compiled(self):
        """The tablet ran a kernel with 0032 in its source and not in its code."""
        relink=runpy.run_path(str(ROOT/'tools/gpu-native/build/relink-k27.py'))
        patches=SRC/'xnu-patches'
        used=[SRC/'fki-memory'/(n+'.patch') for n in relink['SHARED']]+[patches/n for n in relink['OPTIONS']]
        used+=[p for p in patches.glob('*.patch') if p.name>=relink['SUFFIX']]
        self.assertIn(PATCH,used)
        units=relink['touched'](used)
        for name in ('bsd/vfs/vfs_syscalls.c','bsd/net/necp.c','osfmk/arm/pmap/pmap.c','osfmk/arm64/arm_vm_init.c'):
            self.assertIn(name,units)
        # "adds no unit by hand that the patches would not name" is not claimed:
        # the list in relink() is for what includes a changed header.
        text=(ROOT/'tools/gpu-native/build/relink-k27.py').read_text()
        self.assertIn('| touched(',text)


class MountByRole(unittest.TestCase):
    def test_preboot(self):
        import os
        path=Path(os.environ.get('K27_SOURCE',ROOT/'out/ports-20261212/kc/out/k27/xnu'))/UNIT
        if not path.exists() and 'K27_SOURCE' not in os.environ and __name__ != '__main__':
            self.skipTest('set K27_SOURCE to a prepared k27 source directory')
        apply=runpy.run_path(str(SRC/'scripts/apply-hosted-patches.py'))['apply_series']
        with tempfile.TemporaryDirectory() as d:
            work=Path(d)
            (work/'bsd/kern').mkdir(parents=True)
            (work/'bsd/kern/kern_exec.c').touch()
            (work/UNIT).parent.mkdir()
            shutil.copyfile(path,work/UNIT)
            apply(work,[PATCH])
            text=(work/UNIT).read_text()
            apply(work,[PATCH])
            self.assertEqual(text,(work/UNIT).read_text())
            start=text.index('uint32_t mount_role = 0;',text.index('internal_flags & KERNEL_MOUNT_PREBOOTVOL'))
            branch=text[start:text.index('/* Attempt to acquire the mnt_devvp',start)]
            self.assertEqual(branch.count('mp->mnt_kern_flag |= MNTK_SYSTEM;'),1)
            code="""
#include <stdint.h>
#include <assert.h>
#include <stdio.h>
enum {KERNEL_MOUNT_PREBOOTVOL=2,KERNEL_MOUNT_RECOVERYVOL=4,
      VFS_PREBOOT_ROLE=3,VFS_RECOVERY_ROLE=5,MNTK_SYSTEM=8};
struct mount {unsigned mnt_kern_flag;};
typedef struct { struct mount *origin; uint32_t role; } fs_role_mount_args_t;
#define VFS_IOCTL(...) (frma.role==mount_role ? result : -1)
static unsigned run(unsigned internal_flags,int result,unsigned flags) {
    struct mount volume={flags}, *mp=&volume, *origin_mp=mp;
    int error;
""" + branch + """
        }
    }
    return volume.mnt_kern_flag;
}
int main(void) {
    for (unsigned f=0; f<32; ++f) {
        assert(run(2,0,f)==(f|MNTK_SYSTEM));
        assert(run(2,5,f)==f);
        assert(run(4,0,f)==f);
        assert(run(4,5,f)==f);
        assert(run(0,0,f)==f);
    }
}
"""
            exe=work/'roles'
            sp.run(['cc','-std=c11','-Wall','-Werror','-x','c','-','-o',exe],
                   input=code,text=True,check=True)
            sp.run([exe],stdout=sp.DEVNULL,check=True)
            self.assertIn('preboot/'+PATCH.name,(SRC/'scripts/vm-xnu-rebuild.sh').read_text())


if __name__=='__main__':
    unittest.main()
