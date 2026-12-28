// SPDX-License-Identifier: APSL-2.0
/* Test the actual two peers. Only memory allocation, the DT and panic are mocked. */
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <setjmp.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>

typedef uint64_t fki_u64;
struct fki_region { void *va; fki_u64 pa, size; void *handle; };
static uint64_t yudi_host_free_bytes(void);
static int fki_contig_alloc(uint64_t, struct fki_region *);
static void fki_contig_free(struct fki_region *);
#include "fki_extents.h"

#define M YUDI_MIB
#define BOOT (128 * M)
#define GUARD (1024 * M)
static struct yudi_ram ram;
static uint64_t initial, free_bytes, pressure, max_request;
static unsigned int attempts, issued, released, fail_call, pressure_at;
static unsigned int active[YUDI_MAX_RUNS];
static uint64_t addresses[YUDI_MAX_RUNS];

static void reset(uint64_t bytes)
{
	assert(!ram.nr && !ram.gaps && !ram.owned && !ram.span && issued == released);
	initial = free_bytes = bytes;
	attempts = issued = released = pressure = fail_call = pressure_at = 0;
	max_request = YUDI_CHUNK;
	for (unsigned int i = 0; i < YUDI_MAX_RUNS; ++i)
		addresses[i] = (2048 + (i ^ 1) * 576) * M;
}

static uint64_t yudi_host_free_bytes(void) { return free_bytes; }

static int fki_contig_alloc(uint64_t bytes, struct fki_region *p)
{
	assert(bytes >= YUDI_UNIT && bytes <= YUDI_CHUNK && !(bytes & (bytes - 1)));
	assert(free_bytes >= bytes + GUARD);
	if (++attempts == fail_call)
		return -EIO;
	if (bytes > max_request)
		return -ENOMEM;
	unsigned int i = issued++;
	assert(i < YUDI_MAX_RUNS && !active[i]);
	active[i] = 1;
	p->pa = addresses[i];
	p->size = bytes;
	p->va = mmap(NULL, bytes, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
	assert(p->va != MAP_FAILED);
	p->handle = (void *)(uintptr_t)(((i + 1) << 6) | (i & 1));
	free_bytes -= bytes;
	if (issued == pressure_at) {
		assert(free_bytes >= pressure);
		free_bytes -= pressure;
	}
	return 0;
}

static void fki_contig_free(struct fki_region *p)
{
	unsigned int i = ((uintptr_t)p->handle >> 6) - 1;
	assert(i < issued && active[i] && addresses[i] == p->pa);
	assert(!munmap(p->va, p->size));
	active[i] = 0;
	free_bytes += p->size;
	++released;
}

static void finish(void)
{
	yudi_ram_release(&ram);
	yudi_ram_release(&ram);
	assert(!ram.nr && !ram.gaps && !ram.owned && !ram.span && released == issued);
	assert(free_bytes + (pressure_at && issued >= pressure_at ? pressure : 0) == initial);
}

typedef uint64_t pmap_paddr_t;
typedef struct { uint64_t memSize, topOfKernelData, memSizeActual; } boot_args;
typedef int DTEntry;
#define SECURITY_READ_ONLY_LATE(t) t
#define MIN(a,b) ((a) < (b) ? (a) : (b))
#define MAX(a,b) ((a) > (b) ? (a) : (b))
#define PAGE_MASK 16383ULL
#define kSuccess 0
static uint64_t gPhysBase, mem_size, avail_start;
static int linux64_hook = 1;
static unsigned int dtlen;
static jmp_buf error;
#define panic(...) longjmp(error, 1)
static int SecureDTLookupEntry(void *unused, const char *name, DTEntry *dt)
{
	assert(!unused && !strcmp(name, "/chosen"));
	*dt = 1;
	return 0;
}
static int SecureDTGetProperty(DTEntry dt, const char *name, const void **p, unsigned int *len)
{
	assert(dt == 1 && !strcmp(name, "darwinboot-memory-excluded"));
	*p = ram.holes;
	*len = dtlen;
	return dtlen ? 0 : -1;
}
static void *phystokv(uint64_t pa)
{
	static struct yudi_gap space[YUDI_MAX_RUNS];
	assert(yudi_ram_va(&ram, pa, sizeof(space)));
	return space;
}
static uint64_t vm_first_phys, vm_last_phys;
#include "guest.inc"

static int parse(uint64_t tag, unsigned int len)
{
	memset(&yudi_fki_holes, 0, sizeof(yudi_fki_holes));
	vm_first_phys = gPhysBase = ram.runs[0].pa;
	vm_last_phys = vm_first_phys + ram.span;
	mem_size = ram.span;
	avail_start = gPhysBase + BOOT;
	dtlen = len;
	linux64_fki_holes_v1 = tag;
	arm_vm_excluded_count = arm_vm_excluded_size = 0;
	boot_args args = { mem_size, avail_start, ram.owned };
	if (setjmp(error))
		return -EINVAL;
	arm_vm_excluded_init(&args);
	return 0;
}

static void check_layout(void)
{
	uint64_t missing = ram.span - ram.owned;
	unsigned int len = ram.gaps * sizeof(ram.holes[0]);
	assert(!parse(missing | 1, len));
	assert(arm_vm_excluded_count == ram.gaps && arm_vm_excluded_size == missing);
	assert(arm_vm_excluded_bytes(gPhysBase, gPhysBase + ram.span) == missing);
	assert(!yudi_ram_va(&ram, 0, 16384) && !yudi_ram_va(&ram, UINT64_MAX, 16384));
	assert(!yudi_ram_va(&ram, gPhysBase, 0));
	uint64_t pages = 0;
	for (uint64_t pa = gPhysBase; pa < gPhysBase + ram.span; pa += 16384) {
		uint64_t base, end;
		bool excluded = arm_vm_excluded_range(pa, &base, &end) && base <= pa;
		assert(!!yudi_ram_va(&ram, pa, 16384) == !excluded);
		/* A naturally aligned host buffer may bypass the 4K alias code. */
		for (unsigned int i = 0; i < 16384; i += 4096)
			assert(pa_valid(pa + i) == !excluded);
		pages += !excluded;
	}
	assert(pages * 16384 == ram.owned);
	assert(!pa_valid(gPhysBase - 4096) && !pa_valid(vm_last_phys));
	assert(parse(0, len) && parse(UINT64_MAX, len));
	if (ram.gaps) {
		uint64_t saved = ram.holes[0].base;
		assert(!yudi_ram_va(&ram, saved - 4096, 16384));
		assert(parse(1, len));
		assert(parse(missing | 1, 0) && parse(missing | 1, len - 1));
		assert(parse((missing + M) | 1, len));
		ram.holes[0].base += 16384;
		assert(parse(missing | 1, len)); /* 16K aligned but not a 2 MiB FKI boundary */
		ram.holes[0].base = saved + 1;
		assert(parse(missing | 1, len));
		ram.holes[0].base = gPhysBase + BOOT;
		assert(parse(missing | 1, len));
		ram.holes[0].base = saved;
		if (ram.gaps > 1) {
			ram.holes[0].base = ram.holes[1].base;
			assert(parse(missing | 1, len));
			ram.holes[0].base = saved;
		}
	}
}

/* Accept the launcher's actual numeric outputs. An aligned fixture isolates
 * rounding from the separate test for physical holes. */
static void check_budget(unsigned int free_mb, unsigned int guard_mb,
			 unsigned int min_mb, unsigned int target_mb)
{
	const uint64_t boots[] = { 16384, 64*M - 16384, 64*M, 64*M + 16384,
				   128*M + 16384, 448*M };
	for (unsigned int i = 0; i < sizeof(boots) / sizeof(boots[0]); ++i) {
		reset(free_mb * M);
		for (unsigned int j = 0; j < YUDI_MAX_RUNS; ++j)
			addresses[j] = (2048 + j * 512) * M;
		assert(!yudi_ram_alloc(&ram, boots[i], min_mb * M, target_mb * M, guard_mb * M));
		assert(ram.owned >= min_mb * M + boots[i] && free_bytes >= guard_mb * M);
		finish();
	}
}

/* Independent boot study. The final chunk can land *below* the first
 * extent, where it must also hold the bootstrap and its page metadata.
 * Model both address orders and actual host pressure, never MemAvailable. */
static unsigned int rec_case(unsigned int total_free, unsigned int guard, unsigned int target,
                             uint64_t bootstrap, bool descending, unsigned int drain)
{
	reset(total_free * M);
	for (unsigned int i = 0; i < 30; i++)
		addresses[i] = (2048 + (descending ? 29 - i : i) * 512) * M;
	pressure = drain * M;
	pressure_at = 2;
	assert(!yudi_ram_alloc(&ram, bootstrap, 3072 * M, target * M, guard * M));
	assert(free_bytes >= guard * M && ram.owned >= 3072 * M + bootstrap);
	unsigned int result = ram.owned / M;
	finish();
	return result;
}

static void recovery_budget(void)
{
	/* Measured KC offset, image span, fixed boot data, aligned TC,
	 * direct 1280x800 BGRA framebuffer and a 16 KiB serial page. */
	const uint64_t boot = 0x4000 + 0x55b4000 + 0x60000 +
		((443568ULL + 8 + 0x3fff) & ~0x3fffULL) + 0x3e8000 + 0x4000;
	assert(boot >= YUDI_UNIT && boot < 2 * YUDI_UNIT);
	unsigned int free_mb, guard, current, n = 0;
	while (scanf("%u %u %u", &free_mb, &guard, &current) == 3) {
		assert(guard >= 1024 && free_mb >= guard + 3584 && current <= 15872);
		/* Keep the very same host guard. Target complete 512 MiB runs
		 * with 64 MiB slack. The loader adds its actual bootstrap size
		 * to target, so deduct one 64 MiB unit for a 64..127 MiB boot. */
		unsigned int cap = ((free_mb - guard - 64) / 512) * 512 - 64;
		if (cap < current) cap = current;
		if (cap > 15872) cap = 15872;
		for (int order = 0; order <= 1; ++order) {
			unsigned int baseline = rec_case(free_mb, guard, current, boot, order, 0);
			unsigned int goal = rec_case(free_mb, guard, cap, boot, order, 0);
			unsigned int pressure_case = rec_case(free_mb, guard, cap, boot, order, 512);
			assert(goal >= baseline && pressure_case <= goal);
			if (free_mb == 10797 && guard == 1984 && order)
				assert(current == 8256 && baseline == 8192 && goal == 8704 && pressure_case == 8192);
			printf("free=%u guard=%u order=%s target=%u->%u owned=%u->%u drain512=%u\n",
                   free_mb, guard, order ? "down" : "up", current, cap, baseline, goal, pressure_case);
		}
		++n;
	}
	assert(feof(stdin) && n);
}

/* Additional margin cases for the offline proposal. Keep the measured
 * --recovery baseline above intact. A negative result must release all runs. */
static void recovery_margins(void)
{
	unsigned int free_mb, guard, target, boot_kib, limit, stride, step, drain, rows = 0;
	int want;
	while (scanf("%u %u %u %u %u %u %u %u %d", &free_mb, &guard, &target, &boot_kib,
		     &limit, &stride, &step, &drain, &want) == 9) {
		assert(limit && stride >= limit && guard >= 1024 && target <= 15872);
		reset(free_mb * M);
		max_request = limit * M;
		pressure_at = step;
		pressure = drain * M;
		/* Descending allocations are the difficult case for a partial tail. */
		for (unsigned int i = 0; i < YUDI_MAX_RUNS; ++i)
			addresses[i] = (2048 + (YUDI_MAX_RUNS - 1 - i) * stride) * M;
		int err = yudi_ram_alloc(&ram, boot_kib * 1024ULL, 3072 * M, target * M, guard * M);
		if (err)
			assert(err == want && !ram.nr && !ram.owned && released == issued);
		else
			assert(want > 0 && ram.owned == (unsigned int)want * M);
		assert(free_bytes >= guard * M && (!step || issued >= step));
		printf("target=%u boot_kib=%u cap=%u stride=%u drain=%u at=%u "
		       "owned=%llu free_after=%llu guard=%u err=%d\n",
		       target, boot_kib, limit, stride, drain, step, ram.owned / M,
		       free_bytes / M, guard, err);
		finish();
		++rows;
	}
	assert(feof(stdin) && rows);
}

int main(int argc, char **argv)
{
	if (argc == 2 && !strcmp(argv[1], "--recovery-margins")) { recovery_margins(); return 0; }
	if (argc == 2 && !strcmp(argv[1], "--recovery")) { recovery_budget(); return 0; }
	if (argc == 2 && !strcmp(argv[1], "--budget")) {
		unsigned int free_mb, guard_mb, min_mb, target_mb, n = 0;
		while (scanf("%u %u %u %u", &free_mb, &guard_mb, &min_mb, &target_mb) == 4) {
			check_budget(free_mb, guard_mb, min_mb, target_mb);
			++n;
		}
		assert(feof(stdin) && n);
		printf("%u launcher budgets, six bootstrap layouts each, released in full\n", n);
		return 0;
	}
	assert(argc == 1);
	for (unsigned int gb = 8; gb <= 16; gb += 4) {
		/* Synthetic capacities, not recommended shipping profiles. */
		uint64_t goal = (4096 + (gb - 8) * 768) * M;
		reset(gb * 1024 * M);
		assert(!yudi_ram_alloc(&ram, BOOT, 2048 * M, goal - BOOT, GUARD));
		assert(ram.owned == goal && ram.gaps + 1 == ram.nr);
		printf("%u GiB mock: %u runs, %llu MiB, %u gaps\n",
		       gb, ram.nr, ram.owned / M, ram.gaps);
		check_layout();
		finish();
	}
	for (int n = 1; n <= 20; ++n) {
		reset(16384 * M);
		fail_call = n;
		assert(yudi_ram_alloc(&ram, BOOT, 2 * GUARD, 10112 * M, GUARD) == -EIO);
		assert(!ram.nr && issued == released);
		finish();
	}
	reset(8192 * M);
	max_request = 256 * M;
	for (unsigned int i = 0; i < YUDI_MAX_RUNS; ++i)
		addresses[i] = (2048 + (i ^ 1) * 320) * M;
	assert(!yudi_ram_alloc(&ram, BOOT, GUARD, 3981 * M, GUARD));
	assert(ram.nr == 16 && ram.owned == 4096 * M && attempts == 17);
	check_layout();
	finish();
	reset(8192 * M);
	pressure_at = 4;
	pressure = 4096 * M;
	assert(!yudi_ram_alloc(&ram, BOOT, 2048 * M, 4992 * M, GUARD));
	assert(ram.owned == 3072 * M && free_bytes == GUARD);
	check_layout();
	finish();
	reset(8192 * M);
	pressure_at = 4;
	pressure = 5500 * M;
	assert(yudi_ram_alloc(&ram, BOOT, GUARD, 4992 * M, GUARD) == -ENOMEM);
	assert(!ram.nr && issued == released);
	finish();
	reset(8192 * M);
	addresses[1] = addresses[0] + YUDI_CHUNK;
	assert(!yudi_ram_alloc(&ram, BOOT, 512 * M, 896 * M, GUARD));
	assert(ram.gaps == 0);
	check_layout();
	finish();
	reset(8192 * M);
	addresses[2] = 1024 * M;
	assert(!yudi_ram_alloc(&ram, BOOT, 512 * M, 960 * M, GUARD));
	assert(issued == 3 && released == 1 && ram.nr == 2);
	check_layout();
	finish();
	reset(8192 * M);
	addresses[1] = addresses[0];
	assert(yudi_ram_alloc(&ram, BOOT, GUARD, 2048 * M, GUARD) == -EINVAL);
	assert(!ram.nr && issued == released);
	finish();
	reset(8192 * M);
	max_request = 128 * M;
	assert(yudi_ram_alloc(&ram, BOOT, 512 * M, 896 * M, GUARD) == -ERANGE);
	finish();
	reset(8192 * M);
	addresses[1] = 24576 * M;
	assert(yudi_ram_alloc(&ram, BOOT, 512 * M, 896 * M, GUARD) == -ERANGE);
	finish();
	reset(1536 * M);
	assert(yudi_ram_alloc(&ram, BOOT, 1024 * M, 2048 * M, GUARD) == -ENOMEM);
	assert(!ram.nr && issued == released);
	finish();
	struct fki_region run = { &ram, 0x200000, YUDI_UNIT, (void *)4 };
	assert(yudi_ram_insert(&ram, run) == -EINVAL);
	run.handle = (void *)0x102;
	assert(yudi_ram_insert(&ram, run) == -EINVAL);
	run.handle = (void *)0x100;
	run.pa++;
	assert(yudi_ram_insert(&ram, run) == -EINVAL);
	run.pa = (1ULL << 48) - 2 * M;
	assert(yudi_ram_insert(&ram, run) == -EINVAL);
	memset(&yudi_fki_holes, 0, sizeof(yudi_fki_holes));
	yudi_fki_holes.base = 2 * M;
	assert(yudi_fki_add_hole(&yudi_fki_holes, YUDI_MAX_SPAN, YUDI_MAX_SPAN + 2 * M));
	assert(yudi_fki_excluded(YUDI_MAX_SPAN + 2 * M - 1));
	assert(!yudi_fki_excluded(YUDI_MAX_SPAN + 2 * M));
	assert(!yudi_fki_add_hole(&yudi_fki_holes, YUDI_MAX_SPAN, YUDI_MAX_SPAN + 4 * M));
	puts("peer, pmap, pressure and rollback cases passed");
}
