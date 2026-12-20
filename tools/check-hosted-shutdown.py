#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the hosted shutdown guard in the patched XNU source, without booting."""
import argparse
from pathlib import Path
import os
import subprocess
import tempfile


def check(tree):
    source = (tree / 'osfmk/kern/kern_stackshot.c').read_text()
    fn = source[source.rindex('kern_stack_snapshot_internal(int stackshot_config_version'):]
    guard = fn.index('if (stackshot_from_user && linux64_hook && IOPMRootDomainGetWillShutdown())')
    end = fn.index('#endif', guard)
    required = ['struct kdp_snapshot_args snapshot_args = { 0 };',
                'STACKSHOT_SUBSYS_LOCK();', 'STACKSHOT_RETRIEVE_EXISTING_BUFFER)',
                'if (snapshot_args.flags & STACKSHOT_GET_BOOT_PROFILE)']
    if any(fn.index(item) >= guard for item in required) or end >= fn.index('get_stackshot_estsize('):
        raise ValueError('Guard must run after saved reports and before a fresh capture')
    # Exercise the exact C branch twice. Only the diagnostics around it are stubs.
    code = r'''
#include <stdio.h>
#include <stdbool.h>
#include <assert.h>
struct proc { int pid; };
static struct proc callerp = {91};
#define get_bsdtask_info(x) (&callerp)
#define proc_name_kdp(p,n,size) snprintf(n,size,"control")
#define proc_pid(p) ((p)->pid)
#define KERN_NOT_SUPPORTED 46
#define IOPMRootDomainGetWillShutdown() (willshutdown)
static int sample(int stackshot_from_user, unsigned long linux64_hook, int willshutdown) {
    struct { int pid; } snapshot_args = {-1};
    int error = 0;
''' + fn[guard:end] + r'''
    return 0;
error_early_exit:
    return error;
}
int main(void) {
    for (int j = 0; j < 2; j++) {
        for (int i = 0; i < 8; i++) {
            int result = sample(i & 1, i & 2, i & 4);
            assert(result == (i == 7 ? KERN_NOT_SUPPORTED : 0));
        }
    }
}
'''
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'guard'
        subprocess.run([os.environ.get('HOST_CC', 'cc'), '-O2', '-Wall', '-Werror',
                        '-x', 'c', '-', '-o', exe], input=code, text=True, check=True)
        log = subprocess.check_output([exe], text=True)
        if log.count('YUDI_SHUTDOWN_STACKSHOT') != 1:
            raise ValueError('Expected one receipt for the shutdown sequence')
    print('PASS hosted shutdown guard, 8 combinations twice, one receipt')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tree', type=Path, help='Patched DVM out/k27/xnu directory')
    check(parser.parse_args().tree)
