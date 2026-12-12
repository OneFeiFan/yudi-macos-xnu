// SPDX-License-Identifier: MIT
/*
 * vgpu_daemon: the Linux end of the xnulinux DRM bridge, backed by virglrenderer's
 * KGSL DRM native-context renderer for an isolated capset 6 build.
 *
 * Messages come from the hosted macOS's kexts/XnuDrm (device mode: /dev/xnu-hostcall)
 * or, for the Linux test harness, from a Unix socket (socket mode). The protocol is
 * gpu/xnu-drm/xnudrm_proto.h. The set of DRM ioctls is exactly what Mesa's DRM native-context
 * virtio-gpu backend issues; each is carried out with virglrenderer's public API.
 *
 * Usage: vgpu_daemon (--socket PATH | --hostcall) [-v]
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include <drm/drm.h>
#include <drm/virtgpu_drm.h>

#ifndef VIRTGPU_DRM_CAPSET_DRM
#define VIRTGPU_DRM_CAPSET_DRM 6
#endif
#ifndef VIRTGPU_PARAM_SUPPORTED_CAPSET_IDs
#define VIRTGPU_PARAM_SUPPORTED_CAPSET_IDs 7
#endif

#define VIRGL_RENDERER_UNSTABLE_APIS 1
#include <virgl/virglrenderer.h>

/* Native KGSL wait outcome, scoped to the owning renderer context. */
extern int virgl_renderer_yudi_context_faulted(uint32_t ctx_id);

/* Optional fast path for renderer-validated FKI system DMA-BUFs. */
extern bool virgl_renderer_yudi_enable_alias_pages(uint32_t client_id) __attribute__((weak));
extern void virgl_renderer_yudi_enable_system_page_heads(void) __attribute__((weak));
extern const uint64_t *virgl_renderer_yudi_get_system_page_heads(uint32_t client, uint32_t resource,
							       uint64_t len) __attribute__((weak));

#include "xnudrm_proto.h"
#include "yudi_scanout_lease.h"
#include "iosurface_import.h"

#define MAX_CLIENTS 256
#define MAX_RES 65536
#define MAX_MAPS 65536
#define MAX_FENCES 65536

struct xnu_hostcall_xlate {
	uint64_t va, len, out, max;
};
#define XNU_HOSTCALL_XLATE _IOWR('X', 1, struct xnu_hostcall_xlate)

struct client {
	int used;
	uint32_t capset;
	int ctx;
	bool completion_lost;
	bool alias_pages;
};

struct res {
	int used;
	uint32_t client;
	uint32_t handle;
	size_t size;
	bool mappable;
};

struct map {
	int used;
	uint32_t client;
	uint32_t handle;
	int fd;	/* fd-backed maps have no VMA. */
	void *va;
	size_t len;
};

struct fence {
	int used;
	uint32_t client;
	bool terminal;	/* The timeline has finished waiting; check context health separately. */
	uint64_t vid;	/* virglrenderer fence id */
};
static pthread_mutex_t fence_lk = PTHREAD_MUTEX_INITIALIZER;

static struct client clients[MAX_CLIENTS];
static struct res resv[MAX_RES];
static struct map maps[MAX_MAPS];
static struct fence fences[MAX_FENCES];
static uint32_t next_handle = 1;
static uint64_t next_fence_generation = 1;
static int verbose;
static int hc = -1;	/* /dev/xnu-hostcall */
static int verify_fki_pages;
static bool use_system_page_heads;
enum { HOST_PAGE_SIZE = 4096, GUEST_PAGE_SIZE = 16384 };
static int socket_mode;
static uint8_t *msg;
static uint32_t msg_cap;
static int pressure_fd = -1;
static uint32_t pressure_epoch;

static void refresh_pressure_epoch(void)
{
	char value[32];
	char *end;
	ssize_t len = pread(pressure_fd, value, sizeof(value) - 1, 0);

	if (len < 2 || value[0] < '0' || value[0] > '9')
		return;
	value[len] = '\0';
	errno = 0;
	unsigned long long epoch = strtoull(value, &end, 10);
	if (errno || end != value + len - 1 || *end != '\n')
		return;
	/* Zero is reserved for a provider that has not reported pressure. */
	uint32_t next = epoch ? 1 + (epoch - 1) % UINT32_C(0x7fffffff) : 0;
	if (verbose && next && next != pressure_epoch)
		fprintf(stderr, "vgpu_daemon: page-group pressure epoch=%u\n", next);
	pressure_epoch = next;
}

static uint32_t allocation_pressure_hint(void)
{
	if (pressure_fd >= 0) {
		struct pollfd watcher = { .fd = pressure_fd, .events = POLLPRI };

		if (poll(&watcher, 1, 0) > 0 && (watcher.revents & (POLLPRI | POLLERR)))
			refresh_pressure_epoch();
	}
	return pressure_epoch;
}

static void cb_context_fence(void *cookie, uint32_t ctx_id, uint32_t ring_idx,
			     uint64_t fence_id)
{
	(void)cookie; (void)ring_idx;
	struct fence *f = &fences[fence_id % MAX_FENCES];
	pthread_mutex_lock(&fence_lk);
	if (f->used && f->client == ctx_id && f->vid == fence_id)
		f->terminal = true;
	pthread_mutex_unlock(&fence_lk);
}

static uint8_t *payload_of(uint8_t *m) { return m + 8 + sizeof(struct xnudrm_hdr); }

/* ---- virglrenderer ---- */

static void vlog_cb(enum virgl_log_level_flags level, const char *msg, void *user)
{
	(void)user;
	fprintf(stderr, "virgl[%d] %s\n", (int)level, msg);
}

static int renderer_init(void)
{
	static struct virgl_renderer_callbacks cbs = {
		.version = VIRGL_RENDERER_CALLBACKS_VERSION,
		.write_context_fence = cb_context_fence,
	};
	/* Only DRM contexts are accepted. They retire via the callback
	 * above. Polling the renderer would walk every context for a no-op.
	 */
	int flags = VIRGL_RENDERER_NO_VIRGL | VIRGL_RENDERER_DRM |
		    VIRGL_RENDERER_ASYNC_FENCE_CB | VIRGL_RENDERER_THREAD_SYNC |
		    VIRGL_RENDERER_USE_EXTERNAL_BLOB;
	virgl_set_log_callback(vlog_cb, NULL, NULL);
	int r = virgl_renderer_init(NULL, flags, &cbs);
	if (r) {
		fprintf(stderr, "vgpu_daemon: virgl_renderer_init: %d\n", r);
		return -1;
	}
	uint32_t version = 0, size = 0;
	virgl_renderer_get_cap_set(VIRTGPU_DRM_CAPSET_DRM, &version, &size);
	if (!size) {
		fprintf(stderr, "vgpu_daemon: DRM capset unavailable\n");
		return -1;
	}
	return 0;
}

static uint64_t param_value(uint64_t param)
{
	switch (param) {
	case VIRTGPU_PARAM_3D_FEATURES:
	case VIRTGPU_PARAM_CAPSET_QUERY_FIX:
	case VIRTGPU_PARAM_RESOURCE_BLOB:
	case VIRTGPU_PARAM_HOST_VISIBLE:
	case VIRTGPU_PARAM_CONTEXT_INIT:
		return 1;
	case VIRTGPU_PARAM_SUPPORTED_CAPSET_IDs:
		return 1ull << VIRTGPU_DRM_CAPSET_DRM;
	case VIRTGPU_PARAM_CROSS_DEVICE:
	default:
		return 0;
	}
}

/* ---- resources ---- */

static struct res *res_of(uint32_t handle)
{
	if (!handle || handle >= MAX_RES || !resv[handle].used)
		return NULL;
	return &resv[handle];
}

static uint32_t alloc_handle(void)
{
	for (uint32_t i = 1; i < MAX_RES; i++) {
		if (next_handle >= MAX_RES)
			next_handle = 1;
		uint32_t h = next_handle++;
		if (!resv[h].used)
			return h;
	}
	return 0;
}

static int drop_resource(uint32_t handle, uint32_t client)
{
	struct res *r = res_of(handle);
	if (!r)
		return -EINVAL;
	if (client && r->client != client)
		return -EINVAL;
	virgl_renderer_ctx_detach_resource((int)r->client, (int)handle);
	virgl_renderer_resource_unref(handle);
	memset(r, 0, sizeof(*r));
	return 0;
}

#include "scanout_lease_io.h"

static void release_mapping(struct map *mapping)
{
	if (mapping->fd >= 0)
		close(mapping->fd);
	else
		munmap(mapping->va, mapping->len);
	mapping->used = 0;
}

static int drop_client(uint32_t c)
{
	if (c >= MAX_CLIENTS || !clients[c].used)
		return -EINVAL;
	scanout_close_leases(c);
	for (uint32_t i = 1; i < MAX_RES; i++)
		if (resv[i].used && resv[i].client == c)
			drop_resource(i, c);
	for (uint32_t i = 1; i < MAX_MAPS; i++)
		if (maps[i].used && maps[i].client == c)
			release_mapping(&maps[i]);
	pthread_mutex_lock(&fence_lk);
	for (uint32_t i = 1; i < MAX_FENCES; i++)
		if (fences[i].used && fences[i].client == c)
			memset(&fences[i], 0, sizeof(fences[i]));
	pthread_mutex_unlock(&fence_lk);
	if (clients[c].ctx)
		virgl_renderer_context_destroy(c);
	memset(&clients[c], 0, sizeof(clients[c]));
	if (verbose)
		fprintf(stderr, "client %u closed\n", c);
	return 0;
}

/* ---- ioctls ---- */

static int do_create_blob(uint32_t client, uint8_t *p, uint32_t plen)
{
	struct drm_virtgpu_resource_create_blob *a = (void *)p;
	struct virgl_renderer_resource_create_blob_args ba;
	uint32_t h;
	int r;

	if (!clients[client].ctx)
		return -EINVAL;
	if (a->blob_mem != VIRTGPU_BLOB_MEM_HOST3D)
		return -EINVAL;
	if (a->cmd_size && (a->cmd_size % 4 || !a->cmd || a->cmd > plen ||
	                    a->cmd_size > plen - a->cmd))
		return -EINVAL;

	/* Reserve an ID before the pre-command can create a host object. */
	h = alloc_handle();
	if (!h)
		return -ENOMEM;

	if (a->cmd_size) {
		/* The pre-command allocates the backing named by blob_id. */
		r = virgl_renderer_submit_cmd(p + a->cmd, (int)client,
					      (int)(a->cmd_size / 4));
		if (r) {
			if (verbose)
				fprintf(stderr, "create_blob: pre-cmd submit %d (cmd_size=%u)\n",
					r, a->cmd_size);
			return r;
		}
	}

	memset(&ba, 0, sizeof(ba));
	ba.res_handle = h;
	ba.ctx_id = client;
	ba.blob_mem = a->blob_mem;
	ba.blob_flags = a->blob_flags;
	ba.blob_id = a->blob_id;
	ba.size = a->size;
	r = virgl_renderer_resource_create_blob(&ba);
	if (r) {
		if (verbose)
			fprintf(stderr, "create_blob(size=%llu,id=%llu,mem=%u,flags=%#x): create %d\n",
				(unsigned long long)a->size,
				(unsigned long long)a->blob_id, a->blob_mem, a->blob_flags, r);
		return r;
	}
	virgl_renderer_ctx_attach_resource((int)client, (int)h);

	resv[h].used = 1;
	resv[h].client = client;
	resv[h].handle = h;
	resv[h].size = a->size;
	resv[h].mappable = !!(a->blob_flags & VIRTGPU_BLOB_FLAG_USE_MAPPABLE);
	a->res_handle = h;
	a->bo_handle = h;

	if (verbose)
		fprintf(stderr, "create_blob h=%u size=%llu mappable=%d\n", h,
			(unsigned long long)a->size, resv[h].mappable);
	return 0;
}

static int do_execbuffer(uint32_t client, uint8_t *p, uint32_t plen)
{
	struct drm_virtgpu_execbuffer *a = (void *)p;
	int slot = 0;
	uint64_t fid = 0;

	if (a->num_in_syncobjs || a->num_out_syncobjs ||
	    (a->flags & VIRTGPU_EXECBUF_FENCE_FD_IN))
		return -EOPNOTSUPP;
	if (!a->command || a->command + a->size > plen)
		return -EINVAL;
	if (clients[client].completion_lost || virgl_renderer_yudi_context_faulted(client))
		return -EIO;

	if (a->flags & VIRTGPU_EXECBUF_FENCE_FD_OUT) {
		pthread_mutex_lock(&fence_lk);
		for (slot = 1; slot < MAX_FENCES && fences[slot].used; slot++)
			;
		if (slot == MAX_FENCES) {
			pthread_mutex_unlock(&fence_lk);
			return -EMFILE;
		}
		/* The opaque 64-bit ID carries the slot and a generation. Late
		 * callbacks cannot signal a new occupant of the same guest slot.
		 */
		fid = next_fence_generation++ * MAX_FENCES + (uint32_t)slot;
		fences[slot] = (struct fence){ .used = 1, .client = client, .vid = fid };
		pthread_mutex_unlock(&fence_lk);
	}

	int r = virgl_renderer_submit_cmd(p + a->command, (int)client, (int)(a->size / 4));
	if (r && verbose) {
		fprintf(stderr, "submit_cmd(size=%u ring=%u flags=%#x): %d; bytes:", a->size,
		        a->ring_idx, a->flags, r);
		for (uint32_t i = 0; i < a->size && i < 64; i++)
			fprintf(stderr, " %02x", p[a->command + i]);
		fprintf(stderr, "\n");
	}
	if (!r && slot) {
		r = virgl_renderer_context_create_fence((int)client, 0, a->ring_idx, fid);
		if (r) {
			if (verbose)
				fprintf(stderr, "create_fence after submit: %d\n", r);
			/* The submit was accepted. The guest can no longer determine
			 * when its resources are safe, so retire this connection.
			 */
			clients[client].completion_lost = true;
			r = -EIO;
		}
	}
	if (!slot)
		return r;
	if (r) {
		pthread_mutex_lock(&fence_lk);
		memset(&fences[slot], 0, sizeof(fences[slot]));
		pthread_mutex_unlock(&fence_lk);
		return r;
	}
	a->fence_fd = slot;
	return 0;
}

static int do_context_init(uint32_t client, uint8_t *p, uint32_t plen)
{
	struct drm_virtgpu_context_init *a = (void *)p;
	struct drm_virtgpu_context_set_param *cp;
	uint32_t capset = 0;
	int r;

	if (a->num_params > 64)
		return -EINVAL;
	if (a->ctx_set_params + a->num_params * sizeof(*cp) > plen)
		return -EINVAL;
	cp = (void *)(p + a->ctx_set_params);
	for (uint32_t i = 0; i < a->num_params; i++) {
		if (cp[i].param == VIRTGPU_CONTEXT_PARAM_CAPSET_ID)
			capset = (uint32_t)cp[i].value;
	}
	if (capset != VIRTGPU_DRM_CAPSET_DRM)
		return -EINVAL;
	if (clients[client].ctx)
		return clients[client].capset == capset ? 0 : -EINVAL;
	r = virgl_renderer_context_create_with_flags(client, capset,
						     strlen("xnudrm"), "xnudrm");
	if (r)
		return r;
	if (clients[client].alias_pages) {
		clients[client].alias_pages = virgl_renderer_yudi_enable_alias_pages(client);
		if (verbose)
			fprintf(stderr, "YUDI_ALIAS client=%u enabled=%d\n", client, clients[client].alias_pages);
	}
	clients[client].ctx = 1;
	clients[client].capset = capset;
	if (verbose)
		fprintf(stderr, "client %u context, capset %u\n", client, capset);
	return 0;
}

static int verify_surface_lease(uint32_t client, const void *payload, uint32_t size);

static int do_ioctl(uint32_t client, uint32_t nr, uint8_t *p, uint32_t plen)
{
	switch (nr) {
	case YUDI_SCANOUT_LEASE_IOCTL: {
		struct yudi_scanout_lease lease;
		if (plen == sizeof(lease)) {
			memcpy(&lease, p, sizeof(lease));
			if (lease.op == YUDI_SURFACE_VERIFY_LEASE_OP)
				return verify_surface_lease(client, p, plen);
		}
		return scanout_lease_call(client, p, plen);
	}
	case DRM_COMMAND_BASE + DRM_VIRTGPU_GETPARAM: {
		struct drm_virtgpu_getparam *a = (void *)p;
		uint64_t v;
		if (a->value + sizeof(v) > plen)
			return -EINVAL;
		v = param_value(a->param);
		memcpy(p + a->value, &v, sizeof(v));
		return 0;
	}
	case DRM_COMMAND_BASE + DRM_VIRTGPU_GET_CAPS: {
		struct drm_virtgpu_get_caps *a = (void *)p;
		uint32_t mv = 0, ms = 0;
		if (a->addr + a->size > plen)
			return -EINVAL;
		virgl_renderer_get_cap_set(a->cap_set_id, &mv, &ms);
		if (!mv && !ms)
			return -EINVAL;
		if (a->cap_set_ver > mv || a->size < ms)
			return -EINVAL;
		virgl_renderer_fill_caps(a->cap_set_id, a->cap_set_ver, p + a->addr);
		return 0;
	}
	case DRM_COMMAND_BASE + DRM_VIRTGPU_CONTEXT_INIT:
		return do_context_init(client, p, plen);
	case DRM_COMMAND_BASE + DRM_VIRTGPU_RESOURCE_CREATE_BLOB:
		return do_create_blob(client, p, plen);
	case DRM_COMMAND_BASE + DRM_VIRTGPU_EXECBUFFER:
		return do_execbuffer(client, p, plen);
	case DRM_COMMAND_BASE + DRM_VIRTGPU_RESOURCE_INFO: {
		struct drm_virtgpu_resource_info *a = (void *)p;
		struct res *r = res_of(a->bo_handle);
		if (!r)
			return -EINVAL;
		a->res_handle = r->handle;
		a->size = (uint32_t)r->size;
		return 0;
	}
	case DRM_COMMAND_BASE + DRM_VIRTGPU_WAIT:
		return 0;	/* submissions are synchronous host-side */
	case 0x09: {	/* DRM_IOCTL_GEM_CLOSE */
		struct drm_gem_close *a = (void *)p;
		return drop_resource(a->handle, client);
	}
	default:
		return -ENOTTY;
	}
}

/* ---- mapping ---- */

/* Export the original backing for a VMA, a map reference, or a socket transfer. */
static int export_mapping_fd(uint32_t handle, int *fd)
{
	uint32_t type = 0;
	const int ret = virgl_renderer_resource_export_blob(handle, &type, fd);
	if (ret && verbose)
		fprintf(stderr, "export_blob(%u): %d\n", handle, ret);
	return ret;
}

/* Keep the guest-visible range packing identical for cached and translated pages. */
static bool append_mapping_range(struct xnudrm_range *ranges, uint32_t *count,
				 uint32_t limit, uint64_t pa, size_t bytes)
{
	if (*count && ranges[*count - 1].pa + ranges[*count - 1].len == pa) {
		ranges[*count - 1].len += bytes;
		return true;
	}
	if (*count == limit)
		return false;
	ranges[(*count)++] = (struct xnudrm_range){ .pa = pa, .len = bytes };
	return true;
}

/* The only relaxed rule for a negotiated alias is inter-frame adjacency.
 * Keep rejecting holes, partial frames and addresses in the alias window. */
static bool frame_valid(const uint64_t *pa, size_t i, bool alias)
{
	if (!pa[i] || pa[i] >= (UINT64_C(1) << 44) || (pa[i] & (HOST_PAGE_SIZE - 1)))
		return false;
	if (alias)
		return true;
	return (i * HOST_PAGE_SIZE) & (GUEST_PAGE_SIZE - 1)
	    ? pa[i] == pa[i - 1] + HOST_PAGE_SIZE : !(pa[i] & (GUEST_PAGE_SIZE - 1));
}

static int translate_mapping(int fd, uint32_t handle, size_t len, bool alias,
			     struct xnudrm_range *ranges, uint32_t limit, void **mapped_va)
{
	void *va = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
	if (va == MAP_FAILED)
		return -errno;

	const size_t n = len / HOST_PAGE_SIZE;
	for (size_t i = 0; i < n; ++i)
		(void)*(volatile uint8_t *)((uint8_t *)va + i * HOST_PAGE_SIZE);
	uint64_t *pa = malloc(n * sizeof(*pa));
	if (!pa) {
		munmap(va, len);
		return -ENOMEM;
	}
	struct xnu_hostcall_xlate x = { (uintptr_t)va, len, (uintptr_t)pa, n };
	uint32_t nr = 0;
	int error = 0;
	if (ioctl(hc, XNU_HOSTCALL_XLATE, &x)) {
		error = -errno;
		goto fail;
	}
	for (size_t i = 0; i < n; ++i) {
		if (verify_fki_pages && !frame_valid(pa, i, alias)) {
			fprintf(stderr, "map h=%u: invalid 16 KiB physical page at offset %#zx\n",
			        handle, i * HOST_PAGE_SIZE);
			error = -EINVAL;
			goto fail;
		}
		if (!append_mapping_range(ranges, &nr, limit, pa[i], HOST_PAGE_SIZE)) {
			error = -E2BIG;
			goto fail;
		}
	}
	free(pa);
	*mapped_va = va;
	return nr;

fail:
	free(pa);
	munmap(va, len);
	return error;
}

static int do_map(uint64_t seq, uint32_t client, struct xnudrm_hdr *h, uint8_t *out,
		  uint32_t *outlen, int *out_fd)
{
	uint32_t handle = (uint32_t)h->arg0;
	size_t len = (size_t)h->arg1;
	struct res *r = res_of(handle);
	int id;

	*out_fd = -1;
	if (!r || r->client != client || !r->mappable)
		return -EINVAL;
	if (!len)
		len = r->size;
	if (!len || len > r->size || len > SIZE_MAX - (HOST_PAGE_SIZE - 1) ||
	    (verify_fki_pages && (len & (GUEST_PAGE_SIZE - 1))))
		return -EINVAL;
	len = (len + HOST_PAGE_SIZE - 1) & ~(size_t)(HOST_PAGE_SIZE - 1);

	if (socket_mode && !verify_fki_pages) {
		/* the test client maps the blob itself */
		if (export_mapping_fd(handle, out_fd))
			return -ENOMEM;
		*outlen = 0;
		h->arg0 = handle;
		return 0;
	}

	for (id = 1; id < MAX_MAPS && maps[id].used; id++) ;
	if (id == MAX_MAPS)
		return -ENOMEM;
	int fd = -1;
	if (export_mapping_fd(handle, &fd))
		return -EINVAL;
	struct xnudrm_range *rg = (void *)out;
	const uint32_t maxr = (XNUDRM_MAX_MSG - sizeof(*h)) / sizeof(*rg);
	const uint64_t *heads = NULL;
	if (use_system_page_heads && len)
		heads = virgl_renderer_yudi_get_system_page_heads(client, handle, len);

	void *va = NULL;
	uint32_t nr = 0;
	if (heads) {
		/* The renderer guarantees validated heads for this resource prefix.
		 * Keep the exported DMA-BUF alive independently of the resource. */
		for (size_t i = 0; i < len / GUEST_PAGE_SIZE; ++i) {
			if (!append_mapping_range(rg, &nr, maxr, heads[i], GUEST_PAGE_SIZE)) {
				close(fd);
				return -E2BIG;
			}
		}
	} else {
		int translated = translate_mapping(fd, handle, len, clients[client].alias_pages, rg, maxr, &va);
		close(fd);
		fd = -1;
		if (translated < 0)
			return translated;
		nr = translated;
	}
	if (socket_mode) {
		if (fd >= 0)
			close(fd);
		else
			munmap(va, len);
		if (export_mapping_fd(handle, out_fd))
			return -ENOMEM;
		h->arg0 = handle;
		if (verbose)
			fprintf(stderr, "fki 16 KiB map h=%u bytes=%zu ranges=%u\n", handle, len, nr);
		return 0;
	}
	if (verbose && clients[client].alias_pages) {
		for (uint32_t i = 0; i < nr; ++i) {
			if ((rg[i].pa | rg[i].len) & (GUEST_PAGE_SIZE - 1)) {
				/* Only adjacent frames coalesce. Four runs over a 16 KiB
				 * request prove three breaks in physical adjacency. */
				fprintf(stderr, "YUDI_ALIAS_MAP seq=%llu client=%u map=%d h=%u bytes=%zu ranges=%u\n",
				        (unsigned long long)seq, client, id, handle, len, nr);
				break;
			}
		}
	}
	maps[id] = (struct map){
		.used = 1, .client = client, .handle = handle, .fd = fd, .va = va, .len = len,
	};
	h->arg0 = id;
	*outlen = nr * sizeof(*rg);
	if (verbose)
		fprintf(stderr, "map %d: h=%u %zu bytes, %u ranges, first pa %#llx len %#llx, last end %#llx%s\n",
			id, handle, len, nr, (unsigned long long)rg[0].pa,
			(unsigned long long)rg[0].len,
			(unsigned long long)(rg[nr - 1].pa + rg[nr - 1].len),
			fd >= 0 ? " backing=fd" : "");
	return 0;
}

static int do_unmap(uint32_t client, struct xnudrm_hdr *h)
{
	uint32_t id = (uint32_t)h->arg0;
	if (!id || id >= MAX_MAPS || !maps[id].used || maps[id].client != client)
		return -EINVAL;
	release_mapping(&maps[id]);
	return 0;
}

#include "iosurface_probe_host.h"

/* ---- message dispatch ---- */

/* Both transports finish sending the reply before receiving another frame.
 * Keep the sequence in place. IOCTL uses identical request and reply layouts,
 * and MAP can expand a header-only request into the full receive allocation.
 */
static size_t serve(uint8_t *frame, size_t inlen, int *out_fd)
{
	struct xnudrm_hdr *h = (void *)(frame + 8);
	const size_t base = 8 + sizeof(*h);
	uint8_t *pl = payload_of(frame);
	uint32_t plen = 0;
	int st = 0;

	*out_fd = -1;
	if (inlen < base || h->magic != XNUDRM_MAGIC || h->payload_len > inlen - base) {
		if (inlen < 8)
			memset(frame, 0, 8);
		*h = (struct xnudrm_hdr){ .magic = XNUDRM_MAGIC, .status = -EINVAL };
		return base;
	}
	h->pad = 0;

	switch (h->op) {
	case YUDI_SURFACE_PROBE_OP:
		st = probe_surface(h, pl);
		break;
	case XNUDRM_OPEN: {
		int c;
		if (h->arg0 != XNUDRM_VERSION) {
			st = -EPROTO;
			break;
		}
		for (c = 1; c < MAX_CLIENTS && clients[c].used; c++) ;
		if (c == MAX_CLIENTS) {
			st = -EMFILE;
			break;
		}
		memset(&clients[c], 0, sizeof(clients[c]));
		clients[c].used = 1;
		clients[c].alias_pages = !socket_mode && verify_fki_pages &&
		    h->arg1 == XNUDRM_OPEN_ALIAS_16K && virgl_renderer_yudi_enable_alias_pages;
		h->client = c;
		if (verbose)
			fprintf(stderr, "open: client %d\n", c);
		break;
	}
	case XNUDRM_CLOSE:
		verify_surface_close(h->client);
		st = drop_client(h->client);
		break;
	case XNUDRM_IOCTL:
		if (h->client >= MAX_CLIENTS || !clients[h->client].used) {
			st = -EBADF;
			break;
		}
		st = do_ioctl(h->client, (uint32_t)h->arg0, pl, h->payload_len);
		/* Publish pressure while a cooperative allocation is waiting so
		 * the guest can release pages before it sends the next request.
		 */
		if (h->arg0 == DRM_COMMAND_BASE + DRM_VIRTGPU_RESOURCE_CREATE_BLOB &&
		    (st == 0 || st == -ENOMEM || st == -EAGAIN)) {
			h->pad = allocation_pressure_hint();
			if (verbose > 1 && st == -EAGAIN && h->pad)
				fprintf(stderr, "YUDI_BLOB_PRESSURE_WAIT epoch=%u\n", h->pad);
		}
		plen = h->payload_len;
		if (verbose > 2 || (verbose > 1 && st))
			fprintf(stderr, "ioctl %#x: %d\n", (unsigned)h->arg0, st);
		break;
	case XNUDRM_MAP: {
		uint64_t seq;
		memcpy(&seq, frame, sizeof(seq));
		if (h->client >= MAX_CLIENTS || !clients[h->client].used) {
			st = -EBADF;
			break;
		}
		st = do_map(seq, h->client, h, pl, &plen, out_fd);
		if (st == 0 && *out_fd >= 0)
			plen = 0;
		break;
	}
	case XNUDRM_UNMAP:
		if (h->client >= MAX_CLIENTS || !clients[h->client].used) {
			st = -EBADF;
			break;
		}
		st = do_unmap(h->client, h);
		break;
	case XNUDRM_FENCE_WAIT:
	case XNUDRM_FENCE_CLOSE: {
		struct fence *f = h->arg0 && h->arg0 < MAX_FENCES ? &fences[h->arg0] : NULL;
		if (!f || !f->used || f->client != h->client) {
			st = -EINVAL;
			break;
		}
		if (h->op == XNUDRM_FENCE_CLOSE) {
			pthread_mutex_lock(&fence_lk);
			memset(f, 0, sizeof(*f));
			pthread_mutex_unlock(&fence_lk);
			break;
		}

		pthread_mutex_lock(&fence_lk);
		const bool terminal = f->terminal;
		pthread_mutex_unlock(&fence_lk);
		/* Read context health after observing terminal. The KGSL worker
		 * publishes failure before its retirement callback wakes this fence.
		 */
		if (clients[h->client].completion_lost || virgl_renderer_yudi_context_faulted(h->client))
			st = -EIO;
		else
			st = terminal ? 0 : -XNUDRM_ETIME;
		break;
	}
	default:
		st = -ENOSYS;
	}
	h->status = st;
	h->payload_len = st == 0 || h->op == XNUDRM_IOCTL ? plen : 0;
	return base + h->payload_len;
}

/* ---- socket transport (Linux test harness) ---- */

static int send_frame(int fd, const void *buf, size_t len, int send_fd)
{
	uint32_t flen = (uint32_t)len;
	struct iovec iov[2] = { { &flen, 4 }, { (void *)buf, len } };
	char cbuf[CMSG_SPACE(sizeof(int))];
	struct msghdr mh;
	memset(&mh, 0, sizeof(mh));
	mh.msg_iov = iov;
	mh.msg_iovlen = 2;
	if (send_fd >= 0) {
		memset(cbuf, 0, sizeof(cbuf));
		mh.msg_control = cbuf;
		mh.msg_controllen = sizeof(cbuf);
		struct cmsghdr *cm = CMSG_FIRSTHDR(&mh);
		cm->cmsg_level = SOL_SOCKET;
		cm->cmsg_type = SCM_RIGHTS;
		cm->cmsg_len = CMSG_LEN(sizeof(int));
		memcpy(CMSG_DATA(cm), &send_fd, sizeof(int));
	}
	return sendmsg(fd, &mh, MSG_NOSIGNAL) == (ssize_t)(4 + len) ? 0 : -1;
}

static int recv_frame(int fd, void *buf, size_t max, size_t *len, int *recv_fd)
{
	uint32_t flen;
	ssize_t n;
	struct iovec iov[2];
	char cbuf[CMSG_SPACE(sizeof(int))];
	struct msghdr mh;

	*recv_fd = -1;
	n = recv(fd, &flen, 4, MSG_WAITALL);
	if (n != 4) {
		if (verbose)
			fprintf(stderr, "recv flen: %zd errno %d\n", n, errno);
		return -1;
	}
	if (flen > max) {
		if (verbose)
			fprintf(stderr, "recv flen too big: %u\n", flen);
		return -1;
	}
	memset(&mh, 0, sizeof(mh));
	iov[0].iov_base = buf;
	iov[0].iov_len = flen;
	mh.msg_iov = iov;
	mh.msg_iovlen = 1;
	mh.msg_control = cbuf;
	mh.msg_controllen = sizeof(cbuf);
	n = recvmsg(fd, &mh, MSG_WAITALL);
	if (n != (ssize_t)flen) {
		if (verbose)
			fprintf(stderr, "recv body: %zd/%u errno %d flags %#x\n",
				n, flen, errno, mh.msg_flags);
		return -1;
	}
	for (struct cmsghdr *cm = CMSG_FIRSTHDR(&mh); cm; cm = CMSG_NXTHDR(&mh, cm))
		if (cm->cmsg_level == SOL_SOCKET && cm->cmsg_type == SCM_RIGHTS)
			memcpy(recv_fd, CMSG_DATA(cm), sizeof(int));
	*len = flen;
	return 0;
}

static int run_socket(const char *path)
{
	struct sockaddr_un un;
	int lfd;
	int conns[64], nconns = 0;

	lfd = socket(AF_UNIX, SOCK_STREAM, 0);
	if (lfd < 0) {
		perror("socket");
		return 1;
	}
	memset(&un, 0, sizeof(un));
	un.sun_family = AF_UNIX;
	snprintf(un.sun_path, sizeof(un.sun_path), "%s", path);
	unlink(path);
	if (bind(lfd, (struct sockaddr *)&un, sizeof(un)) < 0 || listen(lfd, 8) < 0) {
		perror("bind/listen");
		return 1;
	}
	fprintf(stderr, "vgpu_daemon: socket %s\n", path);

	for (;;) {
		struct pollfd pf[65];
		int np = 1;
		pf[0].fd = lfd;
		pf[0].events = POLLIN;
		for (int i = 0; i < nconns; i++) {
			pf[np].fd = conns[i];
			pf[np].events = POLLIN;
			np++;
		}
		if (poll(pf, np, 200) < 0 && errno != EINTR) {
			perror("poll");
			return 1;
		}
		int npolled = np;	/* only these have valid revents */
		int drop[64] = { 0 };
		if (pf[0].revents & POLLIN && nconns < 64) {
			int c = accept(lfd, NULL, NULL);
			if (c >= 0) {
				if (verbose)
					fprintf(stderr, "accept fd %d\n", c);
				conns[nconns++] = c;
			}
		}
		for (int i = 0; i < npolled - 1 && i < nconns; i++) {
			if (!(pf[i + 1].revents & (POLLIN | POLLHUP)))
				continue;
			size_t n;
			int out_fd;
			if (recv_frame(conns[i], msg, msg_cap, &n, &out_fd) < 0) {
				if (verbose)
					fprintf(stderr, "recv_frame failed on fd %d\n", conns[i]);
				close(conns[i]);
				drop[i] = 1;
				continue;
			}
			n = serve(msg, n, &out_fd);
			send_frame(conns[i], msg, n, out_fd);
			if (out_fd >= 0)
				close(out_fd);
		}
		if (npolled > 1) {
			int j = 0;
			for (int i = 0; i < npolled - 1; i++)
				if (!drop[i])
					conns[j++] = conns[i];
			for (int i = npolled - 1; i < nconns; i++)
				conns[j++] = conns[i];
			nconns = j;
		}
	}
}

/* ---- device transport ---- */

static int run_device(void)
{
	/* The daemon may be started before insmod xnu.ko has registered the
	 * hostcall misc device; wait for it instead of exiting so the guest
	 * never races a half-started renderer during boot.
	 */
	for (int i = 0; i < 600 && hc < 0; i++) {
		hc = open("/dev/xnu-hostcall", O_RDWR | O_CLOEXEC);
		if (hc < 0) {
			if (i == 0)
				perror("/dev/xnu-hostcall: waiting for xnu.ko");
			usleep(500000);
		}
	}
	if (hc < 0) {
		perror("/dev/xnu-hostcall");
		return 1;
	}
	if (verify_fki_pages && virgl_renderer_yudi_enable_system_page_heads &&
	    virgl_renderer_yudi_get_system_page_heads) {
		virgl_renderer_yudi_enable_system_page_heads();
		use_system_page_heads = true;
	}
	pressure_fd = open("/sys/module/yudi_dma16/parameters/pressure_epoch", O_RDONLY | O_CLOEXEC);
	if (pressure_fd >= 0)
		refresh_pressure_epoch();
	fprintf(stderr, "vgpu_daemon: serving /dev/xnu-hostcall\n");
	for (;;) {
		ssize_t n = read(hc, msg, msg_cap);
		size_t rn;
		int out_fd;
		if (n < 0) {
			if (errno == EINTR || errno == EAGAIN)
				continue;
			perror("read");
			return 1;
		}
		rn = serve(msg, (size_t)n, &out_fd);
		if (write(hc, msg, rn) < 0 && errno != ESTALE)
			perror("write");
		if (out_fd >= 0)
			close(out_fd);
	}
}

int main(int argc, char **argv)
{
	const char *sock = NULL;
	int hostcall = 0;

	for (int i = 1; i < argc; i++) {
		if (argv[i][0] == '-' && argv[i][1] == 'v' && argv[i][strspn(argv[i] + 1, "v") + 1] == '\0')
			verbose += (int)strlen(argv[i]) - 1;
		else if (!strcmp(argv[i], "--socket") && i + 1 < argc)
			sock = argv[++i];
		else if (!strcmp(argv[i], "--hostcall"))
			hostcall = 1;
		else if (!strcmp(argv[i], "--test-fki-pages"))
			verify_fki_pages = 1;
		else {
			fprintf(stderr, "usage: %s (--socket PATH | --hostcall) [-v|-vv|-vvv]\n", argv[0]);
			return 2;
		}
	}
	if (hostcall == (sock != NULL) || (hostcall && verify_fki_pages)) {
		fprintf(stderr, "usage: %s (--socket PATH [--test-fki-pages] | --hostcall) [-v|-vv|-vvv]\n", argv[0]);
		return 2;
	}
	if (verify_fki_pages) {
		hc = open("/dev/xnu-hostcall", O_RDWR | O_CLOEXEC);
		if (hc < 0) {
			perror("/dev/xnu-hostcall");
			return 1;
		}
	}
	verify_fki_pages |= hostcall;
	if (verify_fki_pages && setenv("VIRGL_KGSL_FKI_PAGES", "1", 1) < 0)
		return 1;
	msg_cap = 8 + sizeof(struct xnudrm_hdr) + XNUDRM_MAX_MSG;
	msg = malloc(msg_cap);
	if (!msg)
		return 1;
	if (renderer_init())
		return 1;
	socket_mode = sock != NULL;
	return socket_mode ? run_socket(sock) : run_device();
}
