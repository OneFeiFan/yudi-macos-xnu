#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate the three-file diagnostic overlay. Does not edit the input tree."""
import argparse
from hashlib import sha256
from pathlib import Path
import difflib

PINS = {
    'bsd/kern/kern_shutdown.c':'da2bd5c24e0729eca4663870ed0af4c5ff048961011c2aadecf5e1d44f827127',
    'bsd/kern/kern_exit.c':'060b807291d9c989b1311333762052a5b32e3eb660bcfcadac662498eff9da26',
    'osfmk/arm64/sleh.c':'3ea1895337f1ce3f066aea6b80ce0dbdcf33706d64151b74fd91ab46ac0fa9a5',
}

HOLD = r'''/* One reboot owns this record after the normal shutdown CAS.
 * Publish immutable fields before their stage. No extra print between
 * task_suspend_internal and the start of the system unmount. */
uint32_t yudi_halt_stage;
static uint64_t yudi_halt_owner;
static kern_return_t yudi_halt_result;
void yudi_halt_report(unsigned int reason);

void
yudi_halt_report(unsigned int reason)
{
	unsigned int stage = __atomic_load_n(&yudi_halt_stage, __ATOMIC_ACQUIRE);
	if (stage != 0) {
		printf("YUDI_HALT_TRACE1 R reason=%u stage=%u owner=%llu tid=%llu kr=%d\n",
		    reason, stage, stage >= 2 ? (unsigned long long)yudi_halt_owner : 0ULL,
		    (unsigned long long)thread_tid(current_thread()),
		    stage >= 3 ? (int)yudi_halt_result : -1);
	}
}'''

TAKE = '''	task_t yudi_init_task = proc_task(initproc);
	yudi_halt_owner = thread_tid(current_thread());
	__atomic_store_n(&yudi_halt_stage, 2, __ATOMIC_RELEASE);
	yudi_halt_result = task_suspend_internal(yudi_init_task);
	__atomic_store_n(&yudi_halt_stage, 3, __ATOMIC_RELEASE);'''

UNMOUNT = '''			__atomic_store_n(&yudi_halt_stage, 4, __ATOMIC_RELEASE);
			vfs_unmountall(FALSE);
			__atomic_store_n(&yudi_halt_stage, 5, __ATOMIC_RELEASE);
			yudi_halt_report(0);'''

EXIT = '''	if (p == initproc) {
		extern void yudi_halt_report(unsigned int);
		yudi_halt_report(p->p_exit_reason != OS_REASON_NULL &&
		    p->p_exit_reason->osr_namespace == OS_REASON_SIGNAL &&
		    p->p_exit_reason->osr_code == SIGBUS ? 1U : 2U);
	}'''

START = '''	extern uint32_t yudi_halt_stage;
	unsigned int yudi_begin = __atomic_load_n(&yudi_halt_stage, __ATOMIC_ACQUIRE);
	unsigned int yudi_apc = __improbable(yudi_begin != 0) ?
	    (unsigned int)(thread_ast_peek(thread, AST_APC) != 0) : 2U;
	int yudi_vm = -1;'''

FAIL = r'''	/* Record only an unresolved EL0 data abort about to be triaged.
	 * -1 means no direct call here, not a synthesized vm_fault status. */
	unsigned int yudi_end = __atomic_load_n(&yudi_halt_stage, __ATOMIC_ACQUIRE);
	if (__improbable(yudi_end && ESR_EC(esr) == ESR_EC_DABORT_EL0)) {
		extern int proc_selfpid(void);
		if (proc_selfpid() == 1) {
			printf("YUDI_HALT_TRACE1 F tid=%llu begin=%u end=%u apc=%u/%u vm=%d code=%lld fsc=%u write=%u\n",
			    (unsigned long long)thread_tid(thread), yudi_begin, yudi_end,
			    yudi_apc, (unsigned int)(thread_ast_peek(thread, AST_APC) != 0),
			    yudi_vm, (long long)codes[0], (unsigned int)fault_code,
			    (unsigned int)((fault_type & VM_PROT_WRITE) != 0));
		}
	}'''


def edits():
    stage='uint32_t system_inshutdown = 0;'
    swap='\n\tlck_mtx_lock(&vm_swap_data_lock);'
    exit_reason='\tchar *exit_reason_desc = exit_reason_get_string_desc(p->p_exit_reason);'
    start=('\t(void)expected_fault_handler;\n\n'
           '\tif (__improbable(!SPSR_INTERRUPTS_ENABLED(get_saved_state_cpsr(state)))) {\n'
           '\t\tpanic_with_thread_kernel_state("User abort from non-interruptible context", state);')
    vm='''				result = vm_fault(map, vm_fault_addr, fault_type,
				    /* change_wiring */ FALSE, VM_KERN_MEMORY_NONE, THREAD_ABORTSAFE,
				    /* caller_pmap */ NULL, /* caller_pmap_addr */ 0);'''
    triage='''	exception_triage(exc, codes, numcodes);
	__builtin_unreachable();
}

/**
 * Panic because the kernel abort handler'''
    return {
        'bsd/kern/kern_shutdown.c':[
            (stage,stage+'\n\n'+HOLD),
            (swap,'\n\t__atomic_store_n(&yudi_halt_stage, 1, __ATOMIC_RELEASE);'+swap),
            ('\t\t\tvfs_unmountall(FALSE);',UNMOUNT),
            ('\ttask_suspend_internal(proc_task(initproc));',TAKE)],
        'bsd/kern/kern_exit.c':[(exit_reason,exit_reason+'\n\n'+EXIT)],
        'osfmk/arm64/sleh.c':[(start,START+'\n\n'+start),
                             (vm,vm+'\n\t\t\t\tyudi_vm = (int)result;'),
                             (triage,FAIL+'\n\n'+triage)],
    }


def project(src):
    changes=[]
    for name,blocks in edits().items():
        raw=(src/name).read_bytes()
        if sha256(raw).hexdigest()!=PINS[name]:
            raise ValueError('different 26B123 source: '+name)
        before=after=raw.decode()
        for old,new in blocks:
            if after.count(old)!=1:
                raise ValueError('ambiguous site '+name)
            after=after.replace(old,new)
        changes.extend(difflib.unified_diff(before.splitlines(True),after.splitlines(True),
                                            'a/'+name,'b/'+name,n=3))
    return ''.join(changes)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('xnu',type=Path)
    print(project(cli.parse_args().xnu),end='')
