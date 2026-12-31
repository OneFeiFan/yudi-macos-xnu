// SPDX-License-Identifier: APSL-2.0
/* Included by the exclusive FKI projection of xnu_main.c. fb_shared_lock
 * serializes all host transitions. Guest memory is not a lease registry. */
struct xnufb_panel_lease {
	struct yudi_panel_frame frame;
	u64 groups[YUDI_SURFACE_GROUPS];
};

static struct {
	struct xnufb_ctx *owner;
	bool started;
	u32 last;
	struct xnufb_panel_lease leases[YUDI_SCANOUT_SLOTS];
} fb_panel;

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

/* Capture the original groups once. Validate every dereference against
 * owned extents, including on a lean host with shared vmemmap backing.
 * import_owned_groups() additionally checks duplicate PFNs and pfn_valid.
 * The active buffer may not alias even one group of the pending buffer. */
static int xnufb_panel_check(const struct xnufb_panel_lease *lease)
{
	const unsigned long words = YUDI_SURFACE_BYTES / sizeof(u32);
	u32 hash = 2166136261U;

	for (unsigned int i = 0; i < YUDI_SURFACE_GROUPS; ++i) {
		u64 pa = lease->groups[i];

		if ((pa & (YUDI_SURFACE_PAGE - 1)) ||
		    pa < img.region.pa + fb_off + YUDI_SURFACE_BYTES + YUDI_SCANOUT_GROUP_BYTES ||
		    !yudi_ram_va(&guest_ram, pa, YUDI_SURFACE_PAGE))
			return -ERANGE;
		for (unsigned int j = 0; j < YUDI_SCANOUT_SLOTS; ++j) {
			const struct xnufb_panel_lease *live = &fb_panel.leases[j];

			if (!live->frame.serial || live == lease)
				continue;
			for (unsigned int k = 0; k < YUDI_SURFACE_GROUPS; ++k)
				if (pa == live->groups[k])
					return -EADDRINUSE;
		}
	}
	/* The producer has waited for writers before READY. Check the same
	 * 67 words as yudi_scanout_fingerprint without copying or vmapping
	 * the surface. Every export gets a fresh DMA mapping at attachment. */
	for (unsigned int i = 0; i < 67; ++i) {
		unsigned long offset = (i * (words - 1) / 66) * sizeof(u32);
		u64 pa = lease->groups[offset / YUDI_SURFACE_PAGE] + offset % YUDI_SURFACE_PAGE;
		const u32 *p = yudi_ram_va(&guest_ram, pa, sizeof(*p));

		if (!p)
			return -ERANGE;
		hash = (hash ^ READ_ONCE(*p)) * 16777619U;
	}
	return hash == lease->frame.fingerprint ? 0 : -EBADMSG;
}

static int xnufb_panel_next(void __user *arg)
{
	unsigned int held = 0, stop = YUDI_SCANOUT_SLOTS;
	struct xnufb_panel_lease *lease;
	struct yudi_scanout_slot *slot;
	struct yudi_panel_meta *meta;
	unsigned int index = YUDI_SCANOUT_SLOTS;
	u32 serial = 0;
	int ret;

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
		if (!yudi_scanout_after(seq, fb_panel.last) || fb_panel.leases[i].frame.serial)
			return -ESTALE;
		if (!serial)
			stop = n + YUDI_SCANOUT_SLOTS;
		if (!serial || yudi_scanout_after(serial, seq)) {
			index = i;
			serial = seq;
		}
	}
	if (!serial)
		return -EAGAIN;
	slot = &fb_control->slots[index];
	if (cmpxchg(&slot->state, YUDI_SLOT_READY, YUDI_SLOT_READING) != YUDI_SLOT_READY)
		return -EAGAIN;
	meta = &yudi_panel(fb_control)->frames[index];
	lease = &fb_panel.leases[index];
	lease->frame = (struct yudi_panel_frame){
		.index = index, .serial = serial, .surface_id = READ_ONCE(meta->surface_id),
		.seed = READ_ONCE(meta->seed), .fingerprint = READ_ONCE(slot->fingerprint),
	};
	memcpy(lease->groups, slot->groups, sizeof(lease->groups));
	ret = -ESTALE;
	if (READ_ONCE(slot->serial) == serial && lease->frame.surface_id)
		ret = xnufb_panel_check(lease);
	if (!ret && copy_to_user(arg, &lease->frame, sizeof(lease->frame)))
		ret = -EFAULT;
	if (!ret)
		ret = import_owned_groups(lease->groups, YUDI_SURFACE_GROUPS);
	if (ret < 0) {
		lease->frame.serial = 0;
		smp_store_release(&slot->state, YUDI_SLOT_READY);
		return ret;
	}
	fb_panel.last = serial;
	return ret; /* fd 0 is valid */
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
	smp_store_release(&slot->state, YUDI_SLOT_FREE);
	return 0;
}

static int xnufb_panel_ioctl(struct xnufb_ctx *c, unsigned int cmd, void __user *arg)
{
	if (cmd == YUDI_PANEL_START)
		return xnufb_panel_start(c);
	if (fb_panel.owner != c)
		return -EPERM;
	if (cmd == YUDI_PANEL_NEXT)
		return xnufb_panel_next(arg);
	if (cmd == YUDI_PANEL_RETIRE)
		return xnufb_panel_retire(arg);
	return -ENOTTY;
}
