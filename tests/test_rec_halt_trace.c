// SPDX-License-Identifier: MIT
// Insert the diagnostic fragments from the generated patch into a local harness.
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
typedef int task_t;
typedef int kern_return_t;
enum { OS_REASON_SIGNAL=2, SIGBUS=10, AST_APC=32, ESR_EC_DABORT_EL0=36, VM_PROT_WRITE=2 };
#define OS_REASON_NULL NULL
#define FALSE 0
#define ESR_EC(v) (v)
#define __improbable(v) (v)
#define thread_ast_peek(t,f) ((t)&(f))
static unsigned calls,unmounts;
static int status,inside,thread=AST_APC,pid=1;
static uint64_t now=17;
static int current_thread(void) { return thread; }
static uint64_t thread_tid(int t) { assert(t==thread); return now; }
static int proc_selfpid(void) { return pid; }
struct why { int osr_namespace,osr_code; };
static struct why reason={2,10};
struct proc { struct why *p_exit_reason; };
static struct proc one={&reason};
static struct proc *initproc=&one;
#include "hold.inc"
static void report_exit(struct proc *p)
{
#include "exit.inc"
}
static void abort_user(unsigned esr,int result,int is_vm,unsigned stage_after)
{
    int fault_type=VM_PROT_WRITE;
    unsigned fault_code=is_vm?6:33;
    long long codes[]={result};
#include "start.inc"
    if (is_vm) {
#include "vm.inc"
    }
    if (stage_after) __atomic_store_n(&yudi_halt_stage,stage_after,__ATOMIC_RELEASE);
#include "fail.inc"
}
static task_t proc_task(struct proc *p) { assert(p==initproc); return 1; }
static kern_return_t task_suspend_internal(task_t t)
{
    assert(t==1 && yudi_halt_stage==2 && ++calls==1);
    if (inside) {
        now=42;
        abort_user(36,10,1,0);
        report_exit(initproc);
    }
    return status;
}
static void take(void)
{
#include "take.inc"
}
static void vfs_unmountall(int mode) { assert(mode==0 && yudi_halt_stage==4 && ++unmounts==1); }
static void system_unmount(void)
{
#include "unmount.inc"
}
int main(int argc,char **argv)
{
    assert(argc==2);
    int which=atoi(argv[1]);
    abort_user(36,10,1,0);  // suppressed before shutdown
    report_exit(initproc);  // likewise
    __atomic_store_n(&yudi_halt_stage,1,__ATOMIC_RELEASE);
    if (which==6) {
        now=42;
        abort_user(36,2,1,0);
        report_exit(initproc);
        return 0;
    }
    status=which==2?5:0;
    inside=which==4;
    take();
    assert(calls==1 && yudi_halt_result==status && yudi_halt_stage==3);
    if (inside) return 0;
    if (which==5) {
        pid=2;
        abort_user(36,10,1,0); // suppress other processes
        pid=1;
        abort_user(32,10,1,0); // suppress instruction aborts
        system_unmount();
        assert(unmounts==1 && yudi_halt_stage==5);
        return 0;
    }
    now=which==3?17:42;
    if (which==7) {
        abort_user(36,10,1,4); // begins before system unmount, finishes during
    } else {
        __atomic_store_n(&yudi_halt_stage,4,__ATOMIC_RELEASE);
        abort_user(36,which==8?257:10,which!=8,0);
    }
    if (which==9) now=43;
    if (which==10) abort_user(36,10,1,0);
    report_exit(initproc);
    return 0;
}
