# Direct Freedreno window experiment

Run `bash check.sh` with Linux cc, aarch64-linux-gnu-gcc and EGL, desktop GL
and libdrm headers. Export SDK pointing to a macOS SDK to also compile image.m
with clang-21 for arm64. No launcher or service is installed.

The offline test runs the existing v4 ring, xr_maps_dispatch, xr_maps_take_fd
and SCM_RIGHTS helpers using test-xnu.c scatter-mode sealed memfds in one process.
Two mappings share each plane. Four synthetic frames check every pixel, padding,
delayed release, stale completion, foreign ownership, duplicate grant and teardown.
The ring carries a 16-byte token and generation in each direction per frame,
excluding negotiation, grants and draw commands. Both platform files are compile
checks only. The client and worker integration has yet to be implemented.

## Integration plan

1. Negotiate a separate optional FDGL command on a fresh session. Keep both
   xr_view_map(xr_guest_connection(), PLANE, ...) views alive. XR_SURFACE_MAP
   claims a previous offer and cannot allocate the first output. The fixed
   RGBA8 plane has pitch 3328, size 1996800, mapped span 1998848. Clear padding.
2. Reuse hostcall.c renderer_main's private fd 4 and hold_mappings. Request
   token and logical size once per plane as in server.c take_backing. No address
   or file descriptor crosses the ring. Reject foreign and repeated grants.
3. Set FD_KGSL_ENABLE_DMABUF=1 for this probe worker only before initializing
   EGLDevice. At build-mesa.sh revision c49a0725df902d3da44a3e31a6fdc9cfba74a66b,
   freedreno_screen.c lines 98-107, 461-463 and 1091 gate dma-buf capability.
   egl_dri2.c lines 645-647 and 736-738 gate EGL import extensions on it.
   freedreno_resource.c lines 1745-1756 restricts KGSL to linear import.
   Require hardware selection and a complete imported FBO. No copy fallback.
4. Keep the context alive. Use direct_import once, then direct_begin, draw
   and direct_ready. glFinish waits for GPU completion. DMA_BUF_IOCTL_SYNC
   brackets CPU reads. Publish completion only on success. Return the same
   token and generation. Render into the plane directly without glReadPixels.
5. Call FDDirectView present on the main thread. The CGDataProvider references
   the mapped bytes. Only its final release permits reuse. Skip the update if
   both slots are busy. Before unmapping drain providers, end CPU epochs,
   destroy imports, close granted fds and acknowledge shutdown. Retain the
   session until all references drain. AppKit can still copy or composite via
   Metal. Only the original draw bypasses Metal.

On hardware check KGSL issue and retire, alias coherence after sync, visible
corner colors and vertical orientation, two grants total, no plane bytes over
the ring, and closure with a retained frame under first-fault capture. Reject
unsupported import or synchronization. No GPU performance measured offline.
