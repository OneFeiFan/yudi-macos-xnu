// SPDX-License-Identifier: MIT
// The Linux side of wire.h on KGSL. The guest's kernel is trusted as far as
// this process is: it already shares physical memory with Linux. The checks
// are for mistakes, which must end here and not in the GPU driver.
#include <errno.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#define __user
#include "../../../source/graphics/host/kgsl/msm_kgsl.h"
#include "serve.h"

#define LOAD(p) __atomic_load_n(p, __ATOMIC_ACQUIRE)
#define STORE(p, v) __atomic_store_n(p, v, __ATOMIC_RELEASE)

static int call(struct yg_host *h, unsigned long request, void *arg)
{
    int r;
    do r = h->ops.ioctl(h->ops.ctx, request, arg); while (r == -EINTR || r == -EAGAIN);
    return r;
}

static size_t after(const struct yg_host *h, uint64_t at)
{
    size_t low = 0, high = h->count;
    while (low < high) {
        size_t mid = low + (high - low) / 2;
        if (h->pieces[mid].end <= at) low = mid + 1; else high = mid;
    }
    return low;
}

static int insert(struct yg_host *h, size_t at, struct yg_piece p)
{
    if (h->count == h->capacity) {
        size_t n = h->capacity ? h->capacity * 2 : 1024;
        struct yg_piece *more = realloc(h->pieces, n * sizeof *more);
        if (!more) return -ENOMEM;
        h->pieces = more;
        h->capacity = n;
    }
    memmove(h->pieces + at + 1, h->pieces + at, (h->count - at) * sizeof p);
    h->pieces[at] = p;
    h->count++;
    return 0;
}

static int release(struct yg_host *h, uint32_t id)
{
    struct kgsl_gpuobj_free f = {.id = id};
    return call(h, IOCTL_KGSL_GPUOBJ_FREE, &f);
}

// KGSL drops flags it does not like and says nothing. What has to be so: the
// GPU's address is the process's, and it snoops what the CPU caches. A
// dma-buf would lose the cache mode, and with it the snooping, so the pages
// are imported by their address.
static int import(struct yg_host *h, uint64_t at, uint64_t bytes, uint32_t flags, uint32_t *id)
{
    const uint64_t snooped = KGSL_MEMFLAGS_IOCOHERENT | (uint64_t)KGSL_CACHEMODE_WRITEBACK << KGSL_CACHEMODE_SHIFT;
    struct kgsl_gpuobj_import_useraddr from = {.virtaddr = at};
    struct kgsl_gpuobj_import i = {.priv = (uintptr_t)&from, .priv_len = bytes, .type = KGSL_USER_MEM_TYPE_ADDR,
        .flags = KGSL_MEMFLAGS_USE_CPU_MAP | (flags & YgReadOnly ? KGSL_MEMFLAGS_GPUREADONLY : 0) | (flags & YgCached ? snooped : 0)};
    int r = call(h, IOCTL_KGSL_GPUOBJ_IMPORT, &i);
    if (r) return r;
    if (!h->checked) {
        struct kgsl_gpuobj_info info = {.id = i.id};
        r = call(h, IOCTL_KGSL_GPUOBJ_INFO, &info);
        if (!r && (info.gpuaddr != at || (flags & YgCached && (info.flags & snooped) != snooped))) r = -EOPNOTSUPP;
        if (r) { release(h, i.id); return r; }
        h->checked = flags & YgCached;
    }
    *id = i.id;
    return 0;
}

static bool within(const struct yg_host *h, uint64_t iova, uint64_t length)
{
    const uint64_t base = h->shared->base, size = h->shared->size;
    return length && !((iova | length) % YgPage) && iova >= base && length <= size && iova - base <= size - length;
}

static int map(struct yg_host *h, const struct yg_record *r, const struct yg_span *spans)
{
    uint64_t total = 0;
    if (!within(h, r->iova, r->length) || !r->count || r->count > YgMaxSpans) return -EINVAL;
    for (uint32_t i = 0; i < r->count; i++) {
        if (!spans[i].bytes || (spans[i].bytes | spans[i].physical) % YgPage || spans[i].bytes > r->length - total) return -EINVAL;
        total += spans[i].bytes;
    }
    if (total != r->length) return -EINVAL;
    size_t at = after(h, r->iova);
    if (at < h->count && h->pieces[at].start < r->iova + r->length) return -EEXIST;
    int e = h->ops.place(h->ops.ctx, r->iova, spans, r->count, r->length);
    if (e) return e;
    struct yg_piece p = {r->iova, r->iova + r->length, 0};
    if (!(e = import(h, r->iova, r->length, r->flags, &p.id)) && (e = insert(h, at, p))) release(h, p.id);
    if (e) h->ops.clear(h->ops.ctx, r->iova, r->length);
    return e;
}

static int unmap(struct yg_host *h, const struct yg_record *r)
{
    if (!within(h, r->iova, r->length)) return -EINVAL;
    const uint64_t end = r->iova + r->length;
    size_t first = after(h, r->iova), last = first;
    for (; last < h->count && h->pieces[last].start < end; last++)
        if (h->pieces[last].start < r->iova || h->pieces[last].end > end) return -EINVAL;
    if (first == last) return 0;
    size_t gone = first;
    int e = 0;
    while (gone < last && !(e = release(h, h->pieces[gone].id))) gone++;
    memmove(h->pieces + first, h->pieces + gone, (h->count - gone) * sizeof *h->pieces);
    h->count -= gone - first;
    if (e) return e; // the rest stays ours, and the guest gives the GPU nothing more
    h->ops.clear(h->ops.ctx, r->iova, r->length);
    return 0;
}

static int submit(struct yg_host *h, const struct yg_record *r, const struct yg_ib *ibs)
{
    if (r->ring >= YgRings || r->count > YgMaxIbs) return -EINVAL;
    struct kgsl_command_object list[YgMaxIbs];
    for (uint32_t i = 0; i < r->count; i++) {
        if (!ibs[i].dwords || ibs[i].iova % 4) return -EINVAL;
        list[i] = (struct kgsl_command_object){.gpuaddr = ibs[i].iova, .size = ibs[i].dwords * 4ull, .flags = KGSL_CMDLIST_IB};
    }
    struct kgsl_gpu_command c = {.flags = KGSL_CMDBATCH_SUBMIT_IB_LIST, .cmdlist = (uintptr_t)list, .cmdsize = sizeof *list, .numcmds = r->count,
                                 .context_id = h->contexts[r->ring], .timestamp = r->seq};
    int e = call(h, IOCTL_KGSL_GPU_COMMAND, &c);
    if (e) return e;
    h->queued[r->ring] = r->seq;
    h->panel_seq = !r->ring && c.timestamp==r->seq ? r->flags : 0;
    ++h->commands;
    e = h->ops.submitted(h->ops.ctx, c.context_id, c.timestamp);
    if (!e && h->panel_seq)
        STORE(&h->shared->present[h->panel_seq%64], h->panel_seq);
    return e;
}

static void forget(struct yg_host *h)
{
    for (int i = 0; i < YgRings; i++) {
        struct kgsl_drawctxt_destroy d = {h->contexts[i]};
        if (h->contexts[i]) call(h, IOCTL_KGSL_DRAWCTXT_DESTROY, &d);
        h->contexts[i] = 0;
    }
}

static int contexts(struct yg_host *h)
{
    forget(h);
    for (int i = 0; i < YgRings; i++) {
        // 1 is the highest priority. The desktop's jobs preempt the others,
        // which are equals.
        struct kgsl_drawctxt_create c = {.flags = KGSL_CONTEXT_SAVE_GMEM | KGSL_CONTEXT_NO_GMEM_ALLOC | KGSL_CONTEXT_PREAMBLE |
            KGSL_CONTEXT_PER_CONTEXT_TS | KGSL_CONTEXT_USER_GENERATED_TS | KGSL_CONTEXT_TYPE_VK << KGSL_CONTEXT_TYPE_SHIFT |
            (i ? 8 : 4) << KGSL_CONTEXT_PRIORITY_SHIFT};
        int r = call(h, IOCTL_KGSL_DRAWCTXT_CREATE, &c);
        if (r) { forget(h); return r; }
        h->contexts[i] = c.drawctxt_id;
        h->queued[i] = 0;
        STORE(&h->shared->failed[i], 0);
        STORE(&h->shared->retired[i], 0);
    }
    return 0;
}

int yg_open(struct yg_host *h, const struct yg_ops *ops, struct yg_shared *s, uint64_t base, uint64_t size)
{
    memset(h, 0, sizeof *h);
    h->ops = *ops;
    h->shared = s;
    s->base = base;
    s->size = size;
    int r = contexts(h);
    if (r) return r;
    s->version = 1;
    STORE(&s->magic, YgMagic);
    return 0;
}

static void take(const struct yg_shared *s, uint64_t at, void *to, size_t n)
{
    const size_t offset = at % YgStreamBytes, first = n < YgStreamBytes - offset ? n : YgStreamBytes - offset;
    memcpy(to, s->stream + offset, first);
    memcpy((uint8_t *)to + first, s->stream, n - first);
}

int yg_step(struct yg_host *h)
{
    struct yg_shared *s = h->shared;
    const uint64_t tail = s->tail, ready = LOAD(&s->head) - tail;
    if (!ready || s->lost) return s->lost ? -EIO : 0;
    struct yg_record *r = (struct yg_record *)h->record;
    int e = -EPROTO;
    if (ready <= YgStreamBytes && ready >= sizeof *r) {
        take(s, tail, r, sizeof *r); // a copy: the guest cannot change what was checked
        if (r->bytes >= sizeof *r && !(r->bytes % 16) && r->bytes <= ready && r->bytes <= sizeof h->record) {
            take(s, tail + sizeof *r, r + 1, r->bytes - sizeof *r);
            const size_t entry = r->op == YgSubmit ? sizeof(struct yg_ib) : sizeof(struct yg_span);
            e = r->count > YgMaxSpans || r->count * entry > r->bytes - sizeof *r ? -EPROTO : 0;
        }
    }
    if (e) { STORE(&s->lost, 1); return e; }
    /* Drain only records present at the acquire-load of head. Preserve
     * every in-band completion write and cache barrier. No joins across
     * contexts, mappings, resets, desktop jobs or timestamp wrap. */
    if (r->op==YgSubmit && r->ring && r->ring<YgRings && r->flags==1 &&
        r->count && r->count<=YgMaxIbs && r->bytes==sizeof *r+r->count*sizeof(struct yg_ib)) {
        struct yg_record next;
        uint32_t jobs=1;
        while (jobs<8 && ready-r->bytes>=sizeof next) {
            take(s,tail+r->bytes,&next,sizeof next);
            if (next.op!=YgSubmit || next.ring!=r->ring || next.flags!=1 ||
                !next.seq || next.seq!=r->seq+1 || !next.count ||
                next.count>YgMaxIbs-r->count ||
                next.bytes!=sizeof next+next.count*sizeof(struct yg_ib) ||
                next.bytes>ready-r->bytes) break;
            take(s,tail+r->bytes+sizeof next,(struct yg_ib *)(r+1)+r->count,
                 next.count*sizeof(struct yg_ib));
            r->bytes+=next.bytes;
            r->count+=next.count;
            r->seq=next.seq;
            ++jobs;
        }
        h->joined+=jobs-1;
        h->batches+=jobs>1;
    }
    switch (r->op) {
    case YgSubmit:
        // Without this job the ring's numbers stop here. The guest's watchdog
        // sees that and recovers.
        if ((e = submit(h, r, (struct yg_ib *)(r + 1))) && r->ring < YgRings) STORE(&s->failed[r->ring], e);
        break;
    case YgMap: e = map(h, r, (struct yg_span *)(r + 1)); break;
    case YgUnmap: e = unmap(h, r); break;
    case YgReset: e = contexts(h); break;
    default: e = -EPROTO;
    }
    STORE(&s->tail, tail + r->bytes);
    if (r->op != YgSubmit) {
        STORE(&s->error, e);
        STORE(&s->done, r->ticket);
    }
    // Also for a refused job: the guest looks at the rings then.
    if (r->op != YgSubmit || e) h->ops.answered(h->ops.ctx);
    return 1;
}

int yg_ready(const struct yg_host *h) { return LOAD(&h->shared->head) != h->shared->tail || LOAD(&h->shared->lost); }

int yg_idle(struct yg_host *h)
{
    __atomic_store_n(&h->shared->sleeping, 1, __ATOMIC_SEQ_CST);
    if (__atomic_load_n(&h->shared->head, __ATOMIC_SEQ_CST) == h->shared->tail) return 1;
    yg_awake(h);
    return 0;
}
void yg_awake(struct yg_host *h) { __atomic_store_n(&h->shared->sleeping, 0, __ATOMIC_SEQ_CST); }

// The jobs themselves tell the guest when they are done. This is for the ones
// that never do: KGSL counts those of a context it killed as done, too.
int yg_look(struct yg_host *h)
{
    int out = 0, news = 0;
    for (int i = 0; i < YgRings; i++) {
        if (h->shared->retired[i] == h->queued[i]) continue;
        struct kgsl_cmdstream_readtimestamp_ctxtid q = {.context_id = h->contexts[i], .type = KGSL_TIMESTAMP_RETIRED};
        if (call(h, IOCTL_KGSL_CMDSTREAM_READTIMESTAMP_CTXTID, &q)) continue;
        news |= q.timestamp != h->shared->retired[i];
        STORE(&h->shared->retired[i], q.timestamp);
        out |= q.timestamp != h->queued[i];
    }
    if (news) h->ops.answered(h->ops.ctx);
    return out;
}

void yg_shut(struct yg_host *h)
{
    STORE(&h->shared->lost, 1);
    forget(h);
    for (size_t i = 0; i < h->count; i++)
        if (!release(h, h->pieces[i].id)) h->ops.clear(h->ops.ctx, h->pieces[i].start, h->pieces[i].end - h->pieces[i].start);
    free(h->pieces);
    h->pieces = NULL;
    h->count = h->capacity = 0;
}
