/* SPDX-License-Identifier: MIT */
#ifndef YUDI_GPU_SERVE_H
#define YUDI_GPU_SERVE_H
#include <stdbool.h>
#include <stddef.h>
#include "../wire.h"
#ifdef __cplusplus
extern "C" {
#endif
/* The kernel, or the tests' model of it. Results are -errno. */
struct yg_ops {
    void *ctx;
    int (*ioctl)(void *ctx, unsigned long request, void *arg);
    /* These guest pages at this address of the process, and nothing there any more. */
    int (*place)(void *ctx, uint64_t at, const struct yg_span *, uint32_t count, uint64_t bytes);
    void (*clear)(void *ctx, uint64_t at, uint64_t bytes);
    /* This job is with KGSL: the guest is to be interrupted at its end. */
    int (*submitted)(void *ctx, uint32_t context, uint32_t timestamp);
    void (*answered)(void *ctx);
};
/* An object of KGSL's. The GPU has it at the process's own address. */
struct yg_piece { uint64_t start, end; uint32_t id; };
struct yg_host {
    struct yg_ops ops;
    struct yg_shared *shared;
    bool checked;               /* KGSL does with an import what this relies on */
    uint32_t contexts[YgRings], queued[YgRings];
    struct yg_piece *pieces;    /* by address, none over another */
    size_t count, capacity;
    uint32_t panel_seq;
    uint64_t commands, joined, batches;
    uint8_t record[sizeof(struct yg_record) + YgMaxSpans * sizeof(struct yg_span)] __attribute__((aligned(16)));
};
/* The addresses [base, base + size) of the process are free, and KGSL lets the GPU have the same ones. */
int yg_open(struct yg_host *, const struct yg_ops *, struct yg_shared *, uint64_t base, uint64_t size);
/* Does the next record. 1: done, 0: there is none, < 0: the guest wrote nonsense, nothing more is done for it. */
int yg_step(struct yg_host *);
int yg_ready(const struct yg_host *);
/* Before the thread sleeps: 1 when it may. */
int yg_idle(struct yg_host *);
void yg_awake(struct yg_host *);
/* Tells the guest how far KGSL says its rings are. 1 while a job is out. */
int yg_look(struct yg_host *);
void yg_shut(struct yg_host *);
#ifdef __cplusplus
}
#endif
#endif
