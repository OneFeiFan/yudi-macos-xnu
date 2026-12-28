// SPDX-License-Identifier: MIT
// Replay of the two real return fragments, not an XNU scheduler simulator.
#include <assert.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdio.h>

enum { FALSE=0, AST_NONE=0, AST_APC=0x20, AST_BSD=0x80, TEST_EVENT=0x40 };
enum outcome { RETURNED = 1, PARKED, SIGNALLED };
enum injection { NO_EVENT, CPU_EVENT, HOLD_THREAD_ONLY, HOLD_AFTER_MIGRATION, AGAIN };
typedef struct { unsigned ast; } thread_toy;
static unsigned cpu[2], slot, calls, dispatches;
static thread_toy actor;
static bool enabled;
static enum injection late;
static jmp_buf stop;
#define __improbable(x) (x)
#define thread_ast_peek(t, mask) ((t)->ast & (mask))
static unsigned *ast_pending(void) { assert(!enabled); return &cpu[slot]; }
static void ml_set_interrupts_enabled(bool mode) { enabled=mode; }

static void ast_taken_user(void)
{
    assert(!enabled && ++calls<5);
    unsigned reasons = *ast_pending() | actor.ast;
    cpu[slot]=0;
    actor.ast=0;
    enabled=true;  // propagation during the handler follows its snapshot
    if (calls==1) {
        if (late==HOLD_THREAD_ONLY) actor.ast |= AST_APC;
        if (late==HOLD_AFTER_MIGRATION) { slot=1; cpu[1] |= AST_APC; }
        if (late==CPU_EVENT || late==AGAIN) cpu[slot] |= TEST_EVENT;
    } else if (calls==2 && late==AGAIN) actor.ast |= AST_APC;
    // Preserve BSD before APC for one snapshot, including a fatal signal.
    if (reasons & AST_BSD) longjmp(stop,SIGNALLED);
    if (reasons & AST_APC) longjmp(stop,PARKED);
    if (reasons & TEST_EVENT) ++dispatches;
}

static enum outcome run(bool fixed, enum injection event, unsigned initial)
{
    thread_toy *thread=&actor;
    actor.ast=initial;
    slot=calls=dispatches=cpu[0]=cpu[1]=0;
    late=event;
    enabled=true;
    int result=setjmp(stop);
    if (result) return result;
    if (fixed) {
#include "candidate.inc"
    } else {
#include "original.inc"
    }
    return RETURNED;
}

int main(void)
{
    assert(run(false,HOLD_THREAD_ONLY,0)==RETURNED && actor.ast==AST_APC);
    assert(run(false,HOLD_AFTER_MIGRATION,0)==RETURNED && cpu[1]==AST_APC);
    assert(run(true,NO_EVENT,0)==RETURNED && calls==1 && !enabled);
    assert(run(true,NO_EVENT,AST_APC)==PARKED && calls==1);
    assert(run(true,CPU_EVENT,0)==RETURNED && dispatches==1 && calls==2 && !enabled);
    assert(run(true,HOLD_THREAD_ONLY,0)==PARKED && calls==2);
    assert(run(true,HOLD_AFTER_MIGRATION,0)==PARKED && slot==1 && calls==2);
    assert(run(true,AGAIN,0)==PARKED && dispatches==1 && calls==3);
    assert(run(true,NO_EVENT,AST_BSD|AST_APC)==SIGNALLED && calls==1);
    assert(run(true,HOLD_THREAD_ONLY,AST_BSD)==SIGNALLED && calls==1);
    puts("PASS 10 replay cases, including 2 single-pass misses, migration, continuation and BSD precedence");
}
