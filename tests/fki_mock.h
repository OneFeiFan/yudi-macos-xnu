// SPDX-License-Identifier: APSL-2.0
/* Exercise the private XNU/host functions, replacing only VM, DMA and GPU events. */
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "loan.h"

typedef unsigned long long u64, fki_u64;
struct fki_region { void *va; u64 pa, size; void *handle; };
static void fki_contig_free(struct fki_region *p) { (void)p; abort(); }
static int fki_contig_alloc(u64 n, struct fki_region *p) { (void)n; (void)p; abort(); }
static u64 yudi_host_free_bytes(void) { abort(); }
#include "fki_extents.h"

#define PAGE_SIZE YUDI_LOAN_PAGE
#define HALF (YUDI_LOAN_GROUPS / 2)
#define VM_PAGE_NULL NULL
#define VM_PAGE_GRAB_NOPAGEWAIT 1
#define VM_PAGE_GRAB_ZERO_FILL 2
#define VM_PAGE_GET_PHYS_PAGE(p) ((p)->pn)
typedef unsigned int ppnum_t;
static struct mock_page { ppnum_t pn; bool busy, dirty; } pages[YUDI_LOAN_GROUPS];
typedef struct mock_page *vm_page_t;
static unsigned char memory[2][HALF * PAGE_SIZE];
static struct yudi_ram ram;
enum { initial_free = 1024, vm_page_free_target = 256, vm_page_free_reserved = 128 };
static unsigned vm_page_free_count = initial_free, vm_page_free_wanted;
static unsigned vm_page_free_wanted_privileged, next, frees;
static unsigned fail_at = UINT32_MAX, pressure_at = UINT32_MAX;
static bool pmap_valid_page(ppnum_t p)
{
	return yudi_ram_va(&ram, p * PAGE_SIZE, PAGE_SIZE) != NULL;
}
static vm_page_t vm_page_grab_options(int flags)
{
	assert(flags == (VM_PAGE_GRAB_NOPAGEWAIT | VM_PAGE_GRAB_ZERO_FILL));
	if (next == fail_at)
		return NULL;
	assert(next < YUDI_LOAN_GROUPS && vm_page_free_count);
	vm_page_t p = pages + next++;
	assert(!p->busy);
	p->busy = true;
	p->dirty = false;
	vm_page_free_count--;
	if (next == pressure_at)
		vm_page_free_wanted = 1;
	return p;
}
static void vm_page_zero_fill(vm_page_t p) { assert(p->busy); p->dirty = false; }
static void VM_PAGE_FREE(vm_page_t p)
{
	assert(p->busy && !p->dirty);
	p->busy = false;
	++vm_page_free_count;
	++frees;
}
#include "guest-loan.h"

typedef _Atomic u64 atomic64_t;
#define atomic64_read_acquire(a) atomic_load_explicit((a), memory_order_acquire)
static u64 atomic64_cmpxchg(atomic64_t *a, u64 old, u64 new)
{
	atomic_compare_exchange_strong(a, &old, new);
	return old;
}
static int module_owner;
#define THIS_MODULE (&module_owner)
static unsigned pins;
static bool unloading;
static bool try_module_get(void *owner)
{
	assert(owner == THIS_MODULE);
	if (unloading)
		return false;
	++pins;
	return true;
}
static void module_put(void *owner)
{
	assert(owner == THIS_MODULE && pins);
	--pins;
}
static struct {
	void (*release)(void *, u64);
	void *slot;
	u64 seq;
} dma;
static unsigned exports;
static bool inject_failure;
static int yudi_export_guest_loan(void *owner, u64 base, u64 length, const u64 *groups,
				  unsigned count, void (*release)(void *, u64), void *slot, u64 seq)
{
	assert(owner == THIS_MODULE && base == ram.runs[0].pa && length == ram.span);
	if (inject_failure)
		return -ENOMEM;
	for (unsigned i = 0; i < count; i++) {
		assert(pages[i].busy && !pages[i].dirty && groups[i] == pages[i].pn * PAGE_SIZE);
		pages[i].dirty = true;
	}
	dma.release = release;
	dma.slot = slot;
	dma.seq = seq;
	++exports;
	return 7;
}
struct dma_fence { int status; };
static int dma_fence_get_status(struct dma_fence *f) { return f->status; }
#include "host-loan.h"

static struct yudi_guest_loan guest;
static void no_leak(void)
{
	assert(!guest.count && vm_page_free_count == initial_free);
	for (unsigned i = 0; i < YUDI_LOAN_GROUPS; i++)
		assert(!pages[i].busy && !pages[i].dirty && !guest.pages[i]);
	next = 0;
}

static void init_ram(void)
{
	for (unsigned i = 0; i < 2; ++i) {
		ram.runs[i].pa = (i + 1) * 0x10000000ULL;
		ram.runs[i].va = memory[i];
		ram.runs[i].size = sizeof(memory[i]);
	}
	ram.nr = 2;
	ram.span = ram.runs[1].pa + ram.runs[1].size - ram.runs[0].pa;
	for (unsigned i = 0; i < YUDI_LOAN_GROUPS; ++i)
		pages[i].pn = ram.runs[i / HALF].pa / PAGE_SIZE + i % HALF;
}
