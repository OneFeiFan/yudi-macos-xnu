// SPDX-License-Identifier: APSL-2.0
/* Included by the exclusive FKI projection of xnu_main.c. fb_shared_lock
 * serializes all host transitions. Guest memory is not a lease registry. */
struct xnufb_panel_lease {
	struct yudi_panel_frame frame;
	u64 groups[YUDI_SURFACE_GROUPS];
};

/* Registrations describe the exact ordered PFNs of this one guest RAM
 * allocation. The sole KMS owner keeps the exported fds and FBs alive.
 * A registration is not permission to scan: only NEXT grants a lease. */
struct panel_bank {
	u64 groups[YUDI_SURFACE_GROUPS];
	u32 sid;
	u64 age;
};

static struct {
	struct panel_bank banks[YUDI_PANEL_BANKS];
	u64 age;
	struct xnufb_ctx *owner;
	bool started;
	u32 last, discarded, mismatches;
	struct xnufb_panel_lease leases[YUDI_SCANOUT_SLOTS];
} fb_panel;

#ifdef __KERNEL__
#include <linux/poll.h>
#include <linux/file.h>
#include <linux/delay.h>
MODULE_INFO(yudi_panel_abi, __stringify(YUDI_PANEL_ABI));
static DECLARE_WAIT_QUEUE_HEAD(panel_wait);
static atomic_t panel_events = ATOMIC_INIT(0);
static unsigned int panel_cpu;

static void xnufb_panel_signal(unsigned long bits, unsigned int cpu)
{
	WRITE_ONCE(panel_cpu, cpu);
	atomic_or(bits & (YUDI_PANEL_DESKTOP | YUDI_PANEL_CURSOR), &panel_events);
	wake_up_interruptible(&panel_wait);
}

static __poll_t xnufb_panel_poll(struct file *file, poll_table *pt)
{
	if (file->private_data != READ_ONCE(fb_panel.owner))
		return EPOLLERR;
	poll_wait(file, &panel_wait, pt);
	if (READ_ONCE(stop_run))
		return EPOLLHUP;
	return atomic_read(&panel_events) ? EPOLLIN : 0;
}
#endif

static int import_owned_groups(const u64 *groups, unsigned int count);
static void xnufb_request_refresh(void);

static int xnufb_panel_start(struct xnufb_ctx *c)
{
	BUILD_BUG_ON(YUDI_SURFACE_GROUPS > YUDI_SCANOUT_MAX_GROUPS);
	BUILD_BUG_ON(YUDI_SURFACE_PAGE != YUDI_SCANOUT_GROUP_BYTES);
	BUILD_BUG_ON(YUDI_SURFACE_GROUPS * YUDI_SURFACE_PAGE != YUDI_SURFACE_BYTES);

	if (!capable(CAP_SYS_RAWIO))
		return -EPERM;
	if (mode != 3 || fb_width != YUDI_SURFACE_WIDTH || fb_height != YUDI_SURFACE_HEIGHT ||
	    !img.region.va || READ_ONCE(stop_run))
		return -ENODEV;
	if (fb_panel.started || fb_shared[0] || smp_load_acquire(&fb_control->enabled) ||
	    smp_load_acquire(&fb_control->direct_enabled) ||
	    smp_load_acquire(&fb_control->borrowed.enabled) ||
	    smp_load_acquire(&fb_control->borrowed.phase) != YUDI_BORROW_IDLE)
		return -EBUSY;
	for (unsigned int i = 0; i < YUDI_SCANOUT_SLOTS; ++i)
		if (smp_load_acquire(&fb_control->slots[i].state) != YUDI_SLOT_FREE ||
		    (u32)smp_load_acquire(&fb_control->direct[i].state) != YUDI_DIRECT_EMPTY)
			return -EBUSY;

	fb_panel.started = true;
	fb_panel.owner = c;
	WRITE_ONCE(fb_control->group_count, YUDI_SURFACE_GROUPS);
	WRITE_ONCE(fb_control->abi, YUDI_SCANOUT_ABI);
	WRITE_ONCE(yudi_panel(fb_control)->sleep_after, 0);
	smp_store_release(&yudi_panel(fb_control)->enabled, YUDI_PANEL_ABI);
	xnufb_request_refresh();
	return 0;
}

/* Closing xnufb cannot prove that a DRM plane has stopped scanning.
 * No reconnect or fallback can recycle READING slots in this session. */
static void xnufb_panel_close(struct xnufb_ctx *c)
{
	if (fb_panel.owner == c)
		fb_panel.owner = NULL;
}

static int xnufb_panel_hash(const struct xnufb_panel_lease *lease, u32 *result)
{
	const unsigned long words = YUDI_SURFACE_BYTES / sizeof(u32);
	u32 hash = 2166136261U;
	for (unsigned int i = 0; i < 67; ++i) {
		unsigned long offset = (i * (words - 1) / 66) * sizeof(u32);
		u64 pa = lease->groups[offset / YUDI_SURFACE_PAGE] + offset % YUDI_SURFACE_PAGE;
		const u32 *p = yudi_ram_va(&guest_ram, pa, sizeof(*p));

		if (!p)
			return -ERANGE;
		hash = (hash ^ READ_ONCE(*p)) * 16777619U;
	}
	*result = hash;
	return 0;
}

/* Capture the original groups once. Validate every dereference against
 * owned extents, including on a lean host with shared vmemmap backing.
 * import_owned_groups() additionally checks duplicate PFNs and pfn_valid.
 * The active buffer may not alias even one group of the pending buffer. */
static int xnufb_panel_check(struct xnufb_panel_lease *lease, u32 *observed)
{

	u32 busy = 0, invalidate = 0, selected = YUDI_PANEL_BANKS;
	u64 oldest = ~0ULL;

	for (unsigned int j = 0; j < YUDI_SCANOUT_SLOTS; ++j) {
		struct yudi_panel_frame *live = &fb_panel.leases[j].frame;

		if (live->serial && live != &lease->frame)
			busy |= 1U << live->bank;
	}
	/* Banks never overlap. Guest RAM extents are immutable for the
	 * owning module's lifetime. Never use the IOSurface ID on its own. */
	for (unsigned int j = 0; j < YUDI_PANEL_BANKS; ++j) {
		struct panel_bank *b = &fb_panel.banks[j];

		if (b->sid == lease->frame.surface_id &&
		    !memcmp(b->groups, lease->groups, sizeof(b->groups))) {
			if (busy & (1U << j))
				return -EADDRINUSE;
			lease->frame.hit = 1;
			selected = j;
			break;
		}
		if (!(busy & (1U << j)) && b->age < oldest) {
			selected = j;
			oldest = b->age;
		}
	}
	if (selected == YUDI_PANEL_BANKS)
		return -EBUSY;
	if (!lease->frame.hit) {
		for (unsigned int i = 0; i < YUDI_SURFACE_GROUPS; ++i) {
			u64 pa = lease->groups[i];

			if ((pa & (YUDI_SURFACE_PAGE - 1)) ||
			    pa < img.region.pa + fb_off + YUDI_SURFACE_BYTES + YUDI_SCANOUT_GROUP_BYTES ||
			    !yudi_ram_va(&guest_ram, pa, YUDI_SURFACE_PAGE))
				return -ERANGE;
			for (unsigned int j = 0; j < YUDI_PANEL_BANKS; ++j) {
				const struct panel_bank *b = &fb_panel.banks[j];

				if (!b->sid || (invalidate & (1U << j)))
					continue;
				for (unsigned int k = 0; k < YUDI_SURFACE_GROUPS; ++k)
					if (pa == b->groups[k]) {
						if (busy & (1U << j))
							return -EADDRINUSE;
						invalidate |= 1U << j;
						selected = j;
						break;
					}
			}
		}
		if (fb_panel.banks[selected].sid)
			invalidate |= 1U << selected;
	}
	lease->frame.bank = selected;
	lease->frame.invalidate = invalidate;
	/* Never sample the output of an in-flight producer at acquire. */
	if (lease->frame.producer)
		return 0;
	if (xnufb_panel_hash(lease, observed))
		return -ERANGE;
	return *observed == lease->frame.fingerprint ? 0 : -EBADMSG;
}

/* NEXT has not exported the candidate, nor handed it to either mixer.
 * Keep the front and both bank registrations intact. Only an already
 * registered, unfenced surface can be discarded, once between good frames.
 * Never accept a changed fingerprint as a substitute for the guest's. */
static int xnufb_panel_mismatch(struct xnufb_panel_lease *lease,
				struct yudi_scanout_slot *slot, unsigned int held, u32 first)
{
	struct yudi_panel_frame *f = &lease->frame;
	struct yudi_panel_control *panel = yudi_panel(fb_control);
	u32 again, serial = f->serial;
	bool can_drop = false;

	for (unsigned int i = 0; i < YUDI_SCANOUT_SLOTS; ++i)
		if (held == 1 && fb_panel.last && fb_panel.leases[i].frame.serial == fb_panel.last)
			can_drop = !fb_panel.discarded && f->hit && !f->producer;


	++fb_panel.mismatches;
#ifdef __KERNEL__
	/* Sleep only on the error path. The slot remains READING and pinned. */
	usleep_range(100, 200);
#else
	(void)first;
#endif
	if (smp_load_acquire(&panel->sleep_after))
		can_drop = false;
	if (xnufb_panel_hash(lease, &again))
		return -ERANGE;
	if (READ_ONCE(slot->serial) != serial ||
	    smp_load_acquire(&slot->state) != YUDI_SLOT_READING ||
	    READ_ONCE(slot->fingerprint) != f->fingerprint ||
	    READ_ONCE(panel->producer[f->index]) != f->producer ||
	    READ_ONCE(panel->frames[f->index].seed) != f->seed ||
	    READ_ONCE(panel->frames[f->index].surface_id) != f->surface_id ||
	    memcmp(slot->groups, lease->groups, sizeof(lease->groups)))
		return -EBADMSG;
#ifdef __KERNEL__
	pr_warn("YUDI_PANEL_HASH serial=%u sid=%u seed=%u expected=%08x first=%08x again=%08x n=%u action=%s\n",
		serial, f->surface_id, f->seed, f->fingerprint, first, again,
		fb_panel.mismatches, again == f->fingerprint ? "matched" : can_drop ? "discard" : "fail");
#endif
	if (again == f->fingerprint)
		return 0;
	if (!can_drop)
		return -EBADMSG;

	fb_panel.discarded = serial;
	f->serial = 0;
	smp_store_release(&slot->state, YUDI_SLOT_FREE);
	smp_store_release(&panel->retirement, serial);
#ifdef __KERNEL__
	/* Reap just the rejected pin. Recheck already queued successors too. */
	gpu_poke(READ_ONCE(panel_cpu));
	atomic_or(YUDI_PANEL_DESKTOP, &panel_events);
	wake_up_interruptible(&panel_wait);
#endif
	return -EAGAIN;
}

static int xnufb_panel_next(void __user *arg)
{
	unsigned int held = 0, stop = YUDI_SCANOUT_SLOTS;
	struct xnufb_panel_lease *lease;
	struct yudi_scanout_slot *slot;
	struct yudi_panel_meta *meta;
	unsigned int index = YUDI_SCANOUT_SLOTS;
	u32 serial = 0, observed = 0;
	int ret;
#ifdef __KERNEL__
	struct file *acquire = NULL;
#endif

	if (READ_ONCE(stop_run))
		return -ESHUTDOWN;
	if (smp_load_acquire(&yudi_panel(fb_control)->enabled) != YUDI_PANEL_ABI ||
	    READ_ONCE(fb_control->group_count) != YUDI_SURFACE_GROUPS)
		return -EPROTO;
	for (unsigned int i = 0; i < YUDI_SCANOUT_SLOTS; ++i)
		held += !!fb_panel.leases[i].frame.serial;
	if (held >= 2)
		return -EBUSY;
	/* After the first acquire, revisit earlier slots. A producer can
	 * publish two frames between the first and second slot loads. */
	for (unsigned int n = 0; n < stop; ++n) {
		unsigned int i = n % YUDI_SCANOUT_SLOTS;
		u32 seq;

		slot = &fb_control->slots[i];
		if (smp_load_acquire(&slot->state) != YUDI_SLOT_READY)
			continue;
		seq = READ_ONCE(slot->serial);
		if (!yudi_scanout_after(seq, fb_panel.discarded ?: fb_panel.last) ||
		    fb_panel.leases[i].frame.serial)
			return -ESTALE;
		if (!serial)
			stop = n + YUDI_SCANOUT_SLOTS;
		if (!serial || yudi_scanout_after(serial, seq)) {
			index = i;
			serial = seq;
		}
	}
	if (!serial) {
		/* NEXT is called only between flips. Drain READY in order first:
		 * a new frame after a very short sleep can retire the old one
		 * normally. Otherwise tell the owner to detach this exact front.
		 * Repeat until the matching RETIRE, never free from this path. */
		u32 sleep_after = smp_load_acquire(&yudi_panel(fb_control)->sleep_after);

		/* A sleep racing the discard names the rejected serial; the
		 * previous front is still the only frame to detach. */
		if (held && fb_panel.last && sleep_after &&
		    (sleep_after == fb_panel.last || sleep_after == fb_panel.discarded)) {
			for (unsigned int i = 0; i < YUDI_SCANOUT_SLOTS; ++i)
				if (fb_panel.leases[i].frame.serial == fb_panel.last)
					return -ENODATA;
		}
		return -EAGAIN;
	}
	slot = &fb_control->slots[index];
	if (cmpxchg(&slot->state, YUDI_SLOT_READY, YUDI_SLOT_READING) != YUDI_SLOT_READY)
		return -EAGAIN;
	meta = &yudi_panel(fb_control)->frames[index];
	lease = &fb_panel.leases[index];
	lease->frame = (struct yudi_panel_frame){
		.acquire_fd = -1, .producer = READ_ONCE(yudi_panel(fb_control)->producer[index]),
		.index = index, .serial = serial, .surface_id = READ_ONCE(meta->surface_id),
		.seed = READ_ONCE(meta->seed), .fingerprint = READ_ONCE(slot->fingerprint),
	};
	memcpy(lease->groups, slot->groups, sizeof(lease->groups));
	ret = -ESTALE;
	if (READ_ONCE(slot->serial) == serial && lease->frame.surface_id)
		ret = xnufb_panel_check(lease, &observed);
	if (ret == -EBADMSG) {
		ret = xnufb_panel_mismatch(lease, slot, held, observed);
		if (ret == -EAGAIN)
			return ret; /* already FREE, not READY */
	}
#ifdef __KERNEL__
	if (!ret && lease->frame.producer) {
		acquire = yudi_gpu_panel_file(lease->frame.producer);
		if (!acquire)
			ret = -ESTALE;
		else {
			int fd = get_unused_fd_flags(O_CLOEXEC);
			if (fd < 0)
				ret = fd;
			else
				lease->frame.acquire_fd = fd;
		}
	}
#endif
	if (!ret && copy_to_user(arg, &lease->frame, sizeof(lease->frame)))
		ret = -EFAULT;
	if (!ret && !lease->frame.hit)
		ret = import_owned_groups(lease->groups, YUDI_SURFACE_GROUPS);
	if (ret < 0) {
#ifdef __KERNEL__
		if (acquire) {
			if (lease->frame.acquire_fd >= 0)
				put_unused_fd(lease->frame.acquire_fd);
			fput(acquire);
		}
#endif
		lease->frame.serial = 0;
		smp_store_release(&slot->state, YUDI_SLOT_READY);
		return ret;
	}
#ifdef __KERNEL__
	if (acquire)
		fd_install(lease->frame.acquire_fd, acquire);
#endif
	/* Do not evict on a failed import or copy_to_user. */
	for (unsigned int j = 0; j < YUDI_PANEL_BANKS; ++j)
		if (lease->frame.invalidate & (1U << j)) {
			fb_panel.banks[j].sid = 0;
			fb_panel.banks[j].age = 0;
		}
	if (!lease->frame.hit) {
		struct panel_bank *b = &fb_panel.banks[lease->frame.bank];

		memcpy(b->groups, lease->groups, sizeof(b->groups));
		b->sid = lease->frame.surface_id;
	}
	fb_panel.banks[lease->frame.bank].age = ++fb_panel.age;
	fb_panel.last = serial;
	fb_panel.discarded = 0;
	return ret; /* fd 0 is valid */
}

/* The consumer has verified the sync_file and the flip event. Only
 * a matching lease can refresh the fingerprint used by diagnostics. */
static int xnufb_panel_confirm(void __user *arg)
{
	struct yudi_panel_frame f;
	struct xnufb_panel_lease *l;
	if (copy_from_user(&f, arg, sizeof(f)))
		return -EFAULT;
	if (f.index >= YUDI_SCANOUT_SLOTS || !f.producer || !f.serial)
		return -EINVAL;
	l = &fb_panel.leases[f.index];
	if (memcmp(&f, &l->frame, sizeof(f)) ||
	    smp_load_acquire(&fb_control->slots[f.index].state) != YUDI_SLOT_READING)
		return -ESTALE;
	if (xnufb_panel_hash(l, &f.fingerprint))
		return -ERANGE;
	if (copy_to_user(arg, &f, sizeof(f)))
		return -EFAULT;
	l->frame.fingerprint = f.fingerprint;
	return 0;
}

static int xnufb_panel_retire(void __user *arg)
{
	struct yudi_panel_frame frame;
	struct xnufb_panel_lease *lease;
	struct yudi_scanout_slot *slot;

	if (copy_from_user(&frame, arg, sizeof(frame)))
		return -EFAULT;
	if (frame.index >= YUDI_SCANOUT_SLOTS || !frame.serial)
		return -EINVAL;
	lease = &fb_panel.leases[frame.index];
	slot = &fb_control->slots[frame.index];
	if (memcmp(&lease->frame, &frame, sizeof(frame)) ||
	    smp_load_acquire(&slot->state) != YUDI_SLOT_READING ||
	    READ_ONCE(slot->serial) != frame.serial)
		return -ESTALE;
	/* Only the KMS owner can attest to completion of both halves or to a
	 * rejected atomic commit. A successful NEXT alone retires nothing. */
	lease->frame.serial = 0;
	if (READ_ONCE(yudi_panel(fb_control)->sleep_after) == frame.serial)
		cmpxchg(&yudi_panel(fb_control)->sleep_after, frame.serial, 0);
	else if (fb_panel.discarded && fb_panel.last == frame.serial)
		cmpxchg(&yudi_panel(fb_control)->sleep_after, fb_panel.discarded, 0);
	smp_store_release(&slot->state, YUDI_SLOT_FREE);
#ifdef __KERNEL__
	smp_store_release(&yudi_panel(fb_control)->retirement, frame.serial);
	gpu_poke(READ_ONCE(panel_cpu));
#endif
	return 0;
}

static int xnufb_panel_ioctl(struct xnufb_ctx *c, unsigned int cmd, void __user *arg)
{
	if (cmd == YUDI_PANEL_START)
		return xnufb_panel_start(c);
	if (fb_panel.owner != c)
		return -EPERM;
#ifdef __KERNEL__
	if (cmd == YUDI_PANEL_EVENTS)
		return atomic_xchg(&panel_events, 0);
#endif
	if (cmd == YUDI_PANEL_NEXT)
		return xnufb_panel_next(arg);
	if (cmd == YUDI_PANEL_CHECK)
		return xnufb_panel_confirm(arg);
	if (cmd == YUDI_PANEL_RETIRE)
		return xnufb_panel_retire(arg);
	return -ENOTTY;
}
