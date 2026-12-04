// SPDX-License-Identifier: GPL-2.0-only
/* SPDX-License-Identifier: MIT */
/*
 * Copy of gpu/xnu-drm/xnudrm_proto.h (xnulinux). The DRM bridge messages:
 * from a macOS process (libxnudrm, through kexts/XnuDrm and a host call) to
 * the Linux-side daemon.
 */
#ifndef XNUDRM_PROTO_H
#define XNUDRM_PROTO_H
#include <stdint.h>

#define XNUDRM_MAGIC 0x4d52444eu	/* "NDRM" */
#define XNUDRM_VERSION 1
#define XNUDRM_MAX_MSG (8u << 20)
#define XNUDRM_CONNECT_TYPE 0x584e4452u
#define XNUDRM_ETIME 62

enum xnudrm_op {
	XNUDRM_OPEN = 1,
	XNUDRM_CLOSE,
	XNUDRM_IOCTL,
	XNUDRM_MAP,
	XNUDRM_UNMAP,
	XNUDRM_FENCE_WAIT,
	XNUDRM_FENCE_CLOSE,
};

struct xnudrm_hdr {
	uint32_t magic;
	uint32_t op;
	uint32_t client;
	int32_t status;
	uint64_t arg0, arg1;
	uint32_t payload_len;
	uint32_t pad;
};

struct xnudrm_range {
	uint64_t pa, len;
};

#endif
