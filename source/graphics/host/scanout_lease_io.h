#include <stdbool.h>

struct active_scanout_lease {
    struct yudi_scanout_lease offer;
    int release_socket;
    bool active;
    bool registered;
    bool completed;
};

static struct active_scanout_lease scanout_leases[MAX_CLIENTS][YUDI_SCANOUT_POOL_SLOTS];

static int scanout_send(const char *path, const struct yudi_scanout_lease *offer,
                        const int *fds, unsigned fd_count)
{
    struct sockaddr_un peer = {.sun_family = AF_UNIX};
    if (strlen(path) >= sizeof(peer.sun_path) || fd_count > 2)
        return -EINVAL;
    strcpy(peer.sun_path, path);
    int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0)
        return -errno;
    struct iovec data = {.iov_base = (void *)offer, .iov_len = sizeof(*offer)};
    union {
        struct cmsghdr alignment;
        unsigned char bytes[CMSG_SPACE(2 * sizeof(int))];
    } control = {0};
    struct msghdr msg = {
        .msg_name = &peer, .msg_namelen = sizeof(peer),
        .msg_iov = &data, .msg_iovlen = 1,
    };
    if (fd_count) {
        msg.msg_control = control.bytes;
        msg.msg_controllen = CMSG_SPACE(fd_count * sizeof(int));
        struct cmsghdr *cmsg = CMSG_FIRSTHDR(&msg);
        cmsg->cmsg_level = SOL_SOCKET;
        cmsg->cmsg_type = SCM_RIGHTS;
        cmsg->cmsg_len = CMSG_LEN(fd_count * sizeof(int));
        memcpy(CMSG_DATA(cmsg), fds, fd_count * sizeof(int));
    }
    ssize_t n = sendmsg(fd, &msg, MSG_NOSIGNAL);
    int result = n == sizeof(*offer) ? 0 : n < 0 ? -errno : -EIO;
    close(fd);
    return result;
}

static int scanout_poll_release(struct active_scanout_lease *lease)
{
    while (!lease->completed) {
        struct yudi_scanout_lease receipt;
        ssize_t bytes = recv(lease->release_socket, &receipt, sizeof(receipt), MSG_DONTWAIT);
        if (bytes < 0)
            return errno == EAGAIN || errno == EWOULDBLOCK ? 0 : -errno;
        if (bytes != sizeof(receipt) || !yudi_scanout_same_lease(&receipt, &lease->offer))
            return -EIO;
        if (receipt.op == YUDI_LEASE_REGISTERED)
            lease->registered = true;
        else if (receipt.op == YUDI_LEASE_POLL)
            lease->completed = true;
        else
            return -EIO;
    }
    return 0;
}

static void scanout_close_leases(uint32_t client)
{
    for (unsigned index = 0; index < YUDI_SCANOUT_POOL_SLOTS; index++) {
        struct active_scanout_lease *lease = &scanout_leases[client][index];
        if (lease->active)
            close(lease->release_socket);
        *lease = (struct active_scanout_lease){0};
    }
}

static int scanout_lease_call(uint32_t client, const uint8_t *payload, uint32_t bytes)
{
    const char *path = getenv("YUDI_SCANOUT_EXPORT_SOCKET");
    if (!path || !*path)
        return -ENOTTY;
    struct yudi_scanout_lease offer;
    if (bytes != sizeof(offer) || clients[client].capset != VIRTGPU_DRM_CAPSET_DRM)
        return -EINVAL;
    memcpy(&offer, payload, sizeof(offer));
    if (!offer.key.surface_id || !offer.ticket || offer.slot >= YUDI_SCANOUT_POOL_SLOTS)
        return -EINVAL;
    struct active_scanout_lease *lease = &scanout_leases[client][offer.slot];
    if (offer.op == YUDI_LEASE_POLL || offer.op == YUDI_LEASE_REGISTERED) {
        if (!lease->active || !yudi_scanout_same_lease(&offer, &lease->offer))
            return -ESTALE;
        int err = scanout_poll_release(lease);
        if (err)
            return err;
        if (offer.op == YUDI_LEASE_REGISTERED)
            return lease->registered || lease->completed ? 0 : -EAGAIN;
        if (!lease->completed)
            return -EAGAIN;
        close(lease->release_socket);
        *lease = (struct active_scanout_lease){0};
        return 0;
    }
    if (offer.op == YUDI_LEASE_SELECT) {
        if (!lease->active || !yudi_scanout_same_lease(&offer, &lease->offer))
            return -ESTALE;
        return scanout_send(path, &offer, NULL, 0);
    }
    if (offer.op != YUDI_LEASE_OFFER)
        return -EINVAL;
    if (lease->active)
        return -EBUSY;
    for (unsigned i = 0; i < YUDI_SCANOUT_POOL_SLOTS; ++i)
        if (scanout_leases[client][i].active &&
            scanout_leases[client][i].offer.handle == offer.handle)
            return -EBUSY;
    const struct res *resource = res_of(offer.handle);
    if (!resource || resource->client != client || resource->size < YUDI_SCANOUT_BYTES ||
        resource->size > 2 * YUDI_SCANOUT_BYTES)
        return -EINVAL;
    uint32_t type = 0;
    int buffer = -1;
    if (virgl_renderer_resource_export_blob(offer.handle, &type, &buffer) != 0 ||
        type != VIRGL_RENDERER_BLOB_FD_TYPE_DMABUF || buffer < 0) {
        if (buffer >= 0)
            close(buffer);
        return -EINVAL;
    }
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_NONBLOCK | SOCK_CLOEXEC, 0, pair) != 0) {
        int error = -errno;
        close(buffer);
        return error;
    }
    int fds[] = {buffer, pair[1]};
    int result = scanout_send(path, &offer, fds, 2);
    close(buffer);
    close(pair[1]);
    if (result) {
        close(pair[0]);
        return result;
    }
    *lease = (struct active_scanout_lease){
        .offer = offer, .release_socket = pair[0], .active = true,
    };
    return 0;
}

