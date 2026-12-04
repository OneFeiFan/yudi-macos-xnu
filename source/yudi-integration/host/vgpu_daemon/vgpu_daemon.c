// SPDX-License-Identifier: GPL-2.0-only
// SPDX-License-Identifier: MIT
/*
 * vgpu_daemon: the Linux end of the xnulinux DRM bridge, backed by virglrenderer's
 * Venus renderer instead of a kernel virtio-gpu render node.
 *
 * Messages come from the hosted macOS's kexts/XnuDrm (device mode: /dev/xnu-hostcall)
 * or, for the Linux test harness, from a Unix socket (socket mode). The protocol is
 * gpu/xnu-drm/xnudrm_proto.h. The set of DRM ioctls is exactly what Mesa's Venus
 * virtio-gpu backend issues; each is carried out with virglrenderer's public API.
 *
 * Usage: vgpu_daemon [--socket PATH] [-v]
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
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

#ifndef VIRTGPU_DRM_CAPSET_VENUS
#define VIRTGPU_DRM_CAPSET_VENUS 4
#endif
#ifndef VIRTGPU_PARAM_SUPPORTED_CAPSET_IDs
#define VIRTGPU_PARAM_SUPPORTED_CAPSET_IDs 7
#endif

#define VIRGL_RENDERER_UNSTABLE_APIS 1
#include <virgl/virglrenderer.h>

#include "xnudrm_proto.h"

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
};

struct res {
	int used;
	uint32_t client;
	uint32_t handle;
	size_t size;
	int fd;		/* exported blob fd (-1: none) */
};

struct map {
	int used;
	uint32_t client;
	uint32_t handle;
	void *va;
	size_t len;
};

struct fence {
	int used;
	uint32_t client;
	int rfd, wfd;	/* pipe: the write end is closed when the host fence signals */
	uint64_t vid;	/* virglrenderer fence id */
};
static pthread_mutex_t fence_lk = PTHREAD_MUTEX_INITIALIZER;

static struct client clients[MAX_CLIENTS];
static struct res resv[MAX_RES];
static struct map maps[MAX_MAPS];
static struct fence fences[MAX_FENCES];
static uint32_t next_handle = 1;
static uint64_t next_fence_id = 1;
static int verbose;
static int hc = -1;	/* /dev/xnu-hostcall */
static int socket_mode;
static uint8_t *msg, *rep;
static uint32_t msg_cap;

static void cb_context_fence(void *cookie, uint32_t ctx_id, uint32_t ring_idx,
			     uint64_t fence_id)
{
	(void)cookie; (void)ctx_id; (void)ring_idx;
	pthread_mutex_lock(&fence_lk);
	for (uint32_t i = 1; i < MAX_FENCES; i++) {
		if (fences[i].used && fences[i].vid == fence_id) {
			if (fences[i].wfd >= 0) {
				(void)!write(fences[i].wfd, "s", 1);
				close(fences[i].wfd);
				fences[i].wfd = -1;
			}
			break;
		}
	}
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
	struct virgl_renderer_callbacks cbs = {
		.version = VIRGL_RENDERER_CALLBACKS_VERSION,
		.write_context_fence = cb_context_fence,
	};
	int flags = VIRGL_RENDERER_NO_VIRGL | VIRGL_RENDERER_VENUS |
		    VIRGL_RENDERER_RENDER_SERVER | VIRGL_RENDERER_THREAD_SYNC |
		    VIRGL_RENDERER_USE_EXTERNAL_BLOB;
	virgl_set_log_callback(vlog_cb, NULL, NULL);
	int r = virgl_renderer_init(NULL, flags, &cbs);
	if (r) {
		fprintf(stderr, "vgpu_daemon: virgl_renderer_init: %d\n", r);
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
		return 1ull << VIRTGPU_DRM_CAPSET_VENUS;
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
	for (uint32_t i = 0; i < MAX_RES; i++) {
		uint32_t h = next_handle++;
		if (!h)
			h = next_handle++;
		if (h >= MAX_RES)
			next_handle = 1;
		if (h && !resv[h].used)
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
	if (r->fd >= 0)
		close(r->fd);
	memset(r, 0, sizeof(*r));
	r->fd = -1;
	return 0;
}

static int drop_client(uint32_t c)
{
	if (c >= MAX_CLIENTS || !clients[c].used)
		return -EINVAL;
	for (uint32_t i = 1; i < MAX_RES; i++)
		if (resv[i].used && resv[i].client == c)
			drop_resource(i, c);
	for (uint32_t i = 1; i < MAX_MAPS; i++) {
		if (maps[i].used && maps[i].client == c) {
			munmap(maps[i].va, maps[i].len);
			maps[i].used = 0;
		}
	}
	for (uint32_t i = 1; i < MAX_FENCES; i++) {
		if (fences[i].used && fences[i].client == c) {
			close(fences[i].rfd);
			if (fences[i].wfd >= 0)
				close(fences[i].wfd);
			memset(&fences[i], 0, sizeof(fences[i]));
		}
	}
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
	uint32_t ftype = 0;
	int fd = -1;
	int r;

	if (!clients[client].ctx)
		return -EINVAL;
	if (a->blob_mem != VIRTGPU_BLOB_MEM_HOST3D)
		return -EINVAL;
	if (a->cmd_size) {
		/* The kernel submits the attached command stream before creating
		 * the blob; it is what allocates the VkDeviceMemory that blob_id
		 * names. */
		if (a->cmd_size % 4 || !a->cmd || a->cmd + a->cmd_size > plen)
			return -EINVAL;
		r = virgl_renderer_submit_cmd(p + a->cmd, (int)client,
					      (int)(a->cmd_size / 4));
		if (r) {
			if (verbose)
				fprintf(stderr, "create_blob: pre-cmd submit %d (cmd_size=%u)\n",
					r, a->cmd_size);
			return r;
		}
	}
	h = alloc_handle();
	if (!h)
		return -ENOMEM;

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

	if ((a->blob_flags & VIRTGPU_BLOB_FLAG_USE_MAPPABLE) && a->blob_mem == VIRTGPU_BLOB_MEM_HOST3D) {
		r = virgl_renderer_resource_export_blob(h, &ftype, &fd);
		if (r) {
			if (verbose)
				fprintf(stderr, "export_blob(%u): %d\n", h, r);
			fd = -1;
		}
	}

	resv[h].used = 1;
	resv[h].client = client;
	resv[h].handle = h;
	resv[h].size = a->size;
	resv[h].fd = fd;
	a->res_handle = h;
	a->bo_handle = h;

	if (verbose)
		fprintf(stderr, "create_blob h=%u size=%llu fd=%d\n", h,
			(unsigned long long)a->size, fd);
	return 0;
}

static int do_execbuffer(uint32_t client, uint8_t *p, uint32_t plen)
{
	struct drm_virtgpu_execbuffer *a = (void *)p;
	int r;

	if (a->num_in_syncobjs || a->num_out_syncobjs ||
	    (a->flags & VIRTGPU_EXECBUF_FENCE_FD_IN))
		return -EOPNOTSUPP;
	if (!a->command || a->command + a->size > plen)
		return -EINVAL;
	r = virgl_renderer_submit_cmd(p + a->command, (int)client, (int)(a->size / 4));
	if (r) {
		if (verbose) {
			fprintf(stderr, "submit_cmd(size=%u ring=%u flags=%#x): %d; bytes:",
				a->size, a->ring_idx, a->flags, r);
			for (uint32_t i = 0; i < a->size && i < 64; i++)
				fprintf(stderr, " %02x", p[a->command + i]);
			fprintf(stderr, "\n");
		}
		return r;
	}
	if (a->flags & VIRTGPU_EXECBUF_FENCE_FD_OUT) {
		uint64_t fid = next_fence_id++;
		int p[2];
		int i;
		if (pipe(p))
			return -errno;
		fcntl(p[0], F_SETFD, FD_CLOEXEC);
		fcntl(p[1], F_SETFD, FD_CLOEXEC);
		pthread_mutex_lock(&fence_lk);
		for (i = 1; i < MAX_FENCES && fences[i].used; i++) ;
		if (i == MAX_FENCES) {
			pthread_mutex_unlock(&fence_lk);
			close(p[0]); close(p[1]);
			return -EMFILE;
		}
		fences[i].used = 1;
		fences[i].client = client;
		fences[i].rfd = p[0];
		fences[i].wfd = p[1];
		fences[i].vid = fid;
		pthread_mutex_unlock(&fence_lk);
		r = virgl_renderer_context_create_fence((int)client, 0,
							a->ring_idx, fid);
		if (r) {
			if (verbose)
				fprintf(stderr, "create_fence: %d\n", r);
			pthread_mutex_lock(&fence_lk);
			close(p[0]); close(p[1]);
			memset(&fences[i], 0, sizeof(fences[i]));
			pthread_mutex_unlock(&fence_lk);
			return r;
		}
		a->fence_fd = i;
	}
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
	if (!capset)
		return -EINVAL;
	if (clients[client].ctx)
		return clients[client].capset == capset ? 0 : -EINVAL;
	r = virgl_renderer_context_create_with_flags(client, capset,
						     strlen("xnudrm"), "xnudrm");
	if (r)
		return r;
	clients[client].ctx = 1;
	clients[client].capset = capset;
	if (verbose)
		fprintf(stderr, "client %u context, capset %u\n", client, capset);
	return 0;
}

static int do_ioctl(uint32_t client, uint32_t nr, uint8_t *p, uint32_t plen)
{
	switch (nr) {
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

static int do_map(uint32_t client, struct xnudrm_hdr *h, uint8_t *out,
		  uint32_t *outlen, int *out_fd)
{
	uint32_t handle = (uint32_t)h->arg0;
	size_t len = (size_t)h->arg1;
	struct res *r = res_of(handle);
	size_t n, i;
	int id;

	*out_fd = -1;
	if (!r || r->client != client || r->fd < 0)
		return -EINVAL;
	if (!len)
		len = r->size;
	len = (len + 4095) & ~(size_t)4095;

	if (socket_mode) {
		/* the test client maps the blob itself */
		*out_fd = dup(r->fd);
		if (*out_fd < 0)
			return -ENOMEM;
		*outlen = 0;
		h->arg0 = handle;
		return 0;
	}

	for (id = 1; id < MAX_MAPS && maps[id].used; id++) ;
	if (id == MAX_MAPS)
		return -ENOMEM;
	void *va = mmap(NULL, len, PROT_READ | PROT_WRITE, MAP_SHARED, r->fd, 0);
	if (va == MAP_FAILED)
		return -errno;
	n = len >> 12;
	for (i = 0; i < n; i++)
		(void)*(volatile uint8_t *)((uint8_t *)va + (i << 12));
	uint64_t *pa = malloc(n * sizeof(*pa));
	if (!pa) {
		munmap(va, len);
		return -ENOMEM;
	}
	struct xnu_hostcall_xlate x = { (uintptr_t)va, len, (uintptr_t)pa, n };
	if (ioctl(hc, XNU_HOSTCALL_XLATE, &x)) {
		int e = -errno;
		free(pa);
		munmap(va, len);
		return e;
	}
	struct xnudrm_range *rg = (void *)out;
	uint32_t nr = 0, maxr = (XNUDRM_MAX_MSG - sizeof(*h)) / sizeof(*rg);
	for (i = 0; i < n; i++) {
		if (nr && rg[nr - 1].pa + rg[nr - 1].len == pa[i]) {
			rg[nr - 1].len += 4096;
			continue;
		}
		if (nr == maxr) {
			free(pa);
			munmap(va, len);
			return -E2BIG;
		}
		rg[nr].pa = pa[i];
		rg[nr].len = 4096;
		nr++;
	}
	free(pa);
	maps[id].used = 1;
	maps[id].client = client;
	maps[id].handle = handle;
	maps[id].va = va;
	maps[id].len = len;
	h->arg0 = id;
	*outlen = nr * sizeof(*rg);
	if (verbose)
		fprintf(stderr, "map %d: h=%u %zu bytes, %u ranges, first pa %#llx len %#llx, last end %#llx\n",
			id, handle, len, nr, (unsigned long long)rg[0].pa,
			(unsigned long long)rg[0].len,
			(unsigned long long)(rg[nr - 1].pa + rg[nr - 1].len));
	return 0;
}

static int do_unmap(uint32_t client, struct xnudrm_hdr *h)
{
	uint32_t id = (uint32_t)h->arg0;
	if (!id || id >= MAX_MAPS || !maps[id].used || maps[id].client != client)
		return -EINVAL;
	if (!socket_mode)
		munmap(maps[id].va, maps[id].len);
	maps[id].used = 0;
	return 0;
}

/* ---- message dispatch ---- */

/* Returns 0; fills rep header and reply payload length. */
static int serve(uint8_t *in, size_t inlen, uint8_t *out, size_t *outlen, int *out_fd)
{
	struct xnudrm_hdr *h = (void *)(in + 8), *rh = (void *)(out + 8);
	uint8_t *pl = payload_of(in), *rpl = payload_of(out);
	uint32_t plen = 0;
	int st = 0;

	*out_fd = -1;
	memcpy(out, in, 8);
	if (inlen < 8 + sizeof(*h) || h->magic != XNUDRM_MAGIC ||
	    h->payload_len > inlen - 8 - sizeof(*h)) {
		*rh = (struct xnudrm_hdr){ .magic = XNUDRM_MAGIC, .status = -EINVAL };
		*outlen = 8 + sizeof(*rh);
		return 0;
	}
	*rh = *h;
	rh->payload_len = 0;

	switch (h->op) {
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
		rh->client = c;
		if (verbose)
			fprintf(stderr, "open: client %d\n", c);
		break;
	}
	case XNUDRM_CLOSE:
		st = drop_client(h->client);
		break;
	case XNUDRM_IOCTL:
		if (h->client >= MAX_CLIENTS || !clients[h->client].used) {
			st = -EBADF;
			break;
		}
		memcpy(rpl, pl, h->payload_len);
		st = do_ioctl(h->client, (uint32_t)h->arg0, rpl, h->payload_len);
		plen = h->payload_len;
		if (verbose > 1)
			fprintf(stderr, "ioctl %#x: %d\n", (unsigned)h->arg0, st);
		break;
	case XNUDRM_MAP:
		if (h->client >= MAX_CLIENTS || !clients[h->client].used) {
			st = -EBADF;
			break;
		}
		st = do_map(h->client, rh, rpl, &plen, out_fd);
		if (st == 0 && *out_fd >= 0)
			plen = 0;
		break;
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
			close(f->rfd);
			if (f->wfd >= 0)
				close(f->wfd);
			memset(f, 0, sizeof(*f));
			pthread_mutex_unlock(&fence_lk);
			break;
		}
		/* drive the render server so the write_context_fence callback runs */
		virgl_renderer_poll();
		pthread_mutex_lock(&fence_lk);
		int signalled = f->wfd < 0;
		pthread_mutex_unlock(&fence_lk);
		if (signalled) {
			st = 0;
			break;
		}
		struct pollfd p = { .fd = f->rfd, .events = POLLIN };
		int r = poll(&p, 1, 0);
		st = r < 0 ? -errno : r == 0 ? -XNUDRM_ETIME : 0;
		break;
	}
	default:
		st = -ENOSYS;
	}
	rh->status = st;
	rh->payload_len = st == 0 || h->op == XNUDRM_IOCTL ? plen : 0;
	*outlen = 8 + sizeof(*rh) + rh->payload_len;
	return 0;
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
		virgl_renderer_poll();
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
			if (serve(msg, n, rep, &n, &out_fd) == 0)
				send_frame(conns[i], rep, n, out_fd);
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

/* virglrenderer's proxy forks a "virgl_render_server" child; if it dies the
 * renderer is unusable for every guest client, so exit and let the supervisor
 * start over instead of serving a dead renderer forever.
 */
static int proxy_child_alive(pid_t parent)
{
	DIR *d = opendir("/proc");
	struct dirent *de;
	int found = 0;

	if (!d)
		return 0;
	while ((de = readdir(d)) != NULL) {
		char path[64], comm[32], line[256];
		FILE *f;
		long pid;

		if (de->d_name[0] < '0' || de->d_name[0] > '9')
			continue;
		pid = strtol(de->d_name, NULL, 10);
		snprintf(path, sizeof(path), "/proc/%ld/comm", pid);
		f = fopen(path, "re");
		if (!f)
			continue;
		if (!fgets(comm, sizeof(comm), f)) {
			fclose(f);
			continue;
		}
		fclose(f);
		comm[strcspn(comm, "\n")] = 0;
		if (strcmp(comm, "virgl_render_server") != 0)
			continue;
		snprintf(path, sizeof(path), "/proc/%ld/status", pid);
		f = fopen(path, "re");
		if (!f)
			continue;
		while (fgets(line, sizeof(line), f)) {
			long ppid;
			if (sscanf(line, "PPid: %ld", &ppid) == 1) {
				if (ppid == (long)parent)
					found = 1;
				break;
			}
		}
		fclose(f);
		if (found)
			break;
	}
	closedir(d);
	return found;
}

static void proxy_monitor(pid_t parent)
{
	int seen = 0;

	for (;;) {
		sleep(2);
		if (proxy_child_alive(parent)) {
			seen = 1;
		} else if (seen) {
			fprintf(stderr, "proxy render server died; exiting for supervisor restart\n");
			kill(parent, SIGTERM);
			_exit(0);
		}
	}
}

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
	fprintf(stderr, "vgpu_daemon: serving /dev/xnu-hostcall\n");
	if (fork() == 0) {
		proxy_monitor(getppid());
		_exit(0);
	}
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
		if (serve(msg, (size_t)n, rep, &rn, &out_fd) == 0)
			if (write(hc, rep, rn) < 0 && errno != ESTALE)
				perror("write");
		if (out_fd >= 0)
			close(out_fd);
	}
}

int main(int argc, char **argv)
{
	const char *sock = NULL;

	for (int i = 1; i < argc; i++) {
		if (argv[i][0] == '-' && argv[i][1] == 'v' && argv[i][strspn(argv[i] + 1, "v") + 1] == '\0')
			verbose += (int)strlen(argv[i]) - 1;
		else if (!strcmp(argv[i], "--socket") && i + 1 < argc)
			sock = argv[++i];
		else {
			fprintf(stderr, "usage: %s [--socket PATH] [-v]\n", argv[0]);
			return 2;
		}
	}
	msg_cap = 8 + sizeof(struct xnudrm_hdr) + XNUDRM_MAX_MSG;
	msg = malloc(msg_cap);
	rep = malloc(msg_cap);
	if (!msg || !rep)
		return 1;
	for (uint32_t i = 0; i < MAX_RES; i++)
		resv[i].fd = -1;
	if (renderer_init())
		return 1;
	socket_mode = sock != NULL;
	return socket_mode ? run_socket(sock) : run_device();
}
