// SPDX-License-Identifier: MIT
// One owner-authorized transaction. Only a local, private AF_UNIX listener.
// The session owner passes an open source or destination directory on fd 3,
// a private handoff pipe on fd 4 and keeps stdin open to cancel or withdraw.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <openssl/evp.h>
#include <poll.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#define MAX_BYTES (64u * 1024 * 1024)
#define ENDPOINT "selected.sock"
#define HASH_KEY "X-Yudi-SHA256: "
#define REQUEST " /v1/file HTTP/1.1\r\nHost: 192.168.77.4:8080\r\nAuthorization: Bearer "
static volatile sig_atomic_t cancelled;
static int64_t deadline;
static int peer = -1;
static void stop(int sig) { (void)sig; cancelled = 1; }

static int64_t now(void) {
    struct timespec ts;
    if (clock_gettime(CLOCK_BOOTTIME, &ts)) return INT64_MAX;
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

// Any input after the ALLOW line, including EOF, cancels. Bound waits with
// BOOTTIME even if a suspended tablet spent most of the lease asleep.
static bool wait_io(int fd, short events) {
    for (;;) {
        int64_t rest = deadline - now();
        if (cancelled || rest <= 0) return false;
#ifdef YUDI_FILE_AUTHORITY
        // Outside a control command, any peer closure or stray reply is fatal.
        struct pollfd pf[] = {{fd, events, 0}, {fd == 0 ? -1 : 0, POLLIN, 0}, {5, POLLIN, 0}};
        int rc = poll(pf, 3, fd < 0 ? 0 : rest > 500 ? 500 : (int)rest);
        if (rc >= 0 && pf[2].revents) return false;
#else
        struct pollfd pf[] = {{fd, events, 0}, {0, POLLIN, 0}};
        int rc = poll(pf, fd == 0 ? 1 : 2, fd < 0 ? 0 : rest > 500 ? 500 : (int)rest);
#endif
        if (rc < 0 && errno == EINTR) continue;
        if (rc < 0 || pf[1].revents || cancelled || now() >= deadline) return false;
        if (fd < 0) return true;
        if (pf[0].revents) return (pf[0].revents & events) != 0;
    }
}

static bool send_all(const void *data, size_t n) {
    const unsigned char *p = data;
    while (n) {
        if (!wait_io(peer, POLLOUT)) return false;
        ssize_t k = send(peer, p, n, MSG_DONTWAIT | MSG_NOSIGNAL);
        if (k < 0 && (errno == EAGAIN || errno == EINTR)) continue;
        if (k <= 0) return false;
        p += k;
        n -= k;
    }
    return true;
}

static ssize_t get_bytes(void *buf, size_t size) {
    for (;;) {
        if (!wait_io(peer, POLLIN)) return -1;
        ssize_t n = recv(peer, buf, size, MSG_DONTWAIT);
        if (n >= 0 || (errno != EAGAIN && errno != EINTR)) return n;
    }
}

static bool private_dir(int fd) {
    struct stat st;
    int rc = fd == AT_FDCWD ? stat(".", &st) : fstat(fd, &st);
    return !rc && S_ISDIR(st.st_mode) && st.st_uid == geteuid() &&
        (st.st_mode & 0777) == 0700;
}
static bool valid_component(const char *s) {
    if (!*s || strlen(s) > NAME_MAX || !strcmp(s, ".") || !strcmp(s, "..")) return false;
    for (; *s; ++s)
        if (*s == '/' || *s == '\\' || (unsigned char)*s < 32 || *s == 127) return false;
    return true;
}

// The UI can pass an fd instead. In path mode walk components relative to
// already opened directories, never traversing symlinks or ambiguous names.
static int chosen(bool receive, bool paths, char *name) {
    char line[PATH_MAX + 16];
    size_t n = 0;
    do {
        if (n + 1 >= sizeof(line) || !wait_io(0, POLLIN) ||
            read(0, line + n, 1) != 1 || !line[n]) return -1;
    } while (line[n++] != '\n');
    line[n - 1] = 0;
    if (!paths && !receive) return !strcmp(line, "ALLOW") ? dup(3) : -1;
    if (strncmp(line, "ALLOW ", 6)) return -1;
    char *leaf = line + 6;
    int dir;
    if (paths) {
        if (*leaf++ != '/') return -1;
        dir = open("/", O_DIRECTORY | O_CLOEXEC | O_RDONLY);
        char *slash;
        while (dir >= 0 && (slash = strchr(leaf, '/'))) {
            *slash = 0;
            int child = valid_component(leaf) ?
                openat(dir, leaf, O_NOFOLLOW | O_CLOEXEC | O_DIRECTORY | O_RDONLY) : -1;
            close(dir);
            dir = child;
            leaf = slash + 1;
        }
    } else dir = dup(3);
    if (dir < 0) return -1;
    if (valid_component(leaf)) {
        if (receive) {
            strcpy(name, leaf);
            return dir;
        }
        int file = openat(dir, leaf, O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK | O_RDONLY);
        close(dir);
        return file;
    }
    close(dir);
    return -1;
}

static void hex(char *out, const unsigned char *input, size_t n) {
    static const char digits[] = "0123456789abcdef";
    for (size_t i = 0; i < n; ++i) {
        out[2*i] = digits[input[i] >> 4];
        out[2*i+1] = digits[input[i] & 15];
    }
    out[2*n] = 0;
}

static bool digest_file(int fd, size_t bytes, char sha[65], bool transmit) {
    EVP_MD_CTX *ctx = EVP_MD_CTX_new();
    unsigned char b[32768], digest[EVP_MAX_MD_SIZE];
    unsigned len;
    bool ok = ctx && EVP_DigestInit_ex(ctx, EVP_sha256(), NULL);
    size_t at = 0;
    while (ok && at < bytes) {
        if (!wait_io(-1, 0)) { ok = false; break; }
        size_t piece = bytes - at > sizeof(b) ? sizeof(b) : bytes - at;
        ssize_t n = pread(fd, b, piece, (off_t)at);
        if (n <= 0) { ok = false; break; }
        ok = EVP_DigestUpdate(ctx, b, n) && (!transmit || send_all(b, n));
        at += n;
    }
    struct stat st;
    ok = ok && !fstat(fd, &st) && st.st_size == (off_t)bytes &&
        EVP_DigestFinal_ex(ctx, digest, &len) && len == 32;
    if (ok) hex(sha, digest, len);
    EVP_MD_CTX_free(ctx);
    return ok;
}

// Single exact HTTP subset. No path, file name, transfer-encoding, second
// request or arbitrary headers. A failed authentication consumes the grant.
static bool request(bool receive, const char *code, size_t *size, char hash[65]) {
    char b[512];
    size_t n = 0;
    do {
        if (n + 1 >= sizeof(b) || get_bytes(b+n, 1) != 1 || !b[n]) return false;
        ++n;
    } while (n < 4 || memcmp(b+n-4, "\r\n\r\n", 4));
    b[n] = 0;
    const char *prefix = receive ? "PUT" REQUEST : "GET" REQUEST;
    char *p = b + strlen(prefix);
    if (n < strlen(prefix) + 16 || strncmp(b, prefix, strlen(prefix)) ||
        CRYPTO_memcmp(p, code, 16)) return false;
    p += 16;
    const char *length = "\r\nContent-Length: ";
    if (strncmp(p, length, strlen(length))) return false;
    p += strlen(length);
    size_t digits = strspn(p, "0123456789");
    if (!digits || digits > 8 || (digits > 1 && *p == '0')) return false;
    *size = strtoul(p, NULL, 10);
    if (*size > MAX_BYTES || (!receive && *size)) return false;
    p += digits;
    if (receive) {
        const char *key = "\r\n" HASH_KEY;
        if (strncmp(p, key, strlen(key))) return false;
        p += strlen(key);
        if (strspn(p, "0123456789abcdef") != 64) return false;
        memcpy(hash, p, 64);
        hash[64] = 0;
        p += 64;
    }
    return !strcmp(p, "\r\nConnection: close\r\n\r\n");
}

static bool reply(bool receive, size_t bytes, const char *digest) {
    char b[256];
    int n = snprintf(b, sizeof(b), "HTTP/1.1 %s\r\nContent-Length: %zu\r\n" HASH_KEY
                     "%s\r\nConnection: close\r\n\r\n",
                     receive ? "201 Created" : "200 OK", bytes, digest);
    return n > 0 && n < (int)sizeof(b) && send_all(b, n);
}

static void remove_owned(int dir, const char *path, const struct stat *owner) {
    struct stat st;
    if (owner->st_ino && !fstatat(dir, path, &st, AT_SYMLINK_NOFOLLOW) &&
        owner->st_ino == st.st_ino && owner->st_dev == st.st_dev)
        unlinkat(dir, path, 0);
}

// Return 3 whenever a complete file has become visible but confirmation is
// uncertain. Never roll back a published file, even on lost acknowledgment.
static int receive_file(int dir, const char *name, size_t bytes, const char *digest) {
    char tmp[40] = ".yudi-in-", actual[65];
    unsigned char b[32768];
    if (getrandom(b, 8, 0) != 8) return 1;
    hex(tmp + strlen(tmp), b, 8);
    int fd = openat(dir, tmp, O_RDWR | O_NOFOLLOW | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (fd < 0) return 1;
    struct stat own = {0};
    int result = 1;
    if (fstat(fd, &own)) goto out;
    for (size_t remain = bytes; remain;) {
        ssize_t n = get_bytes(b, remain < sizeof(b) ? remain : sizeof(b));
        if (n <= 0) goto out;
        ssize_t done = 0;
        while (done < n) {
            if (!wait_io(-1, 0)) goto out;
            ssize_t w = write(fd, b + done, n - done);
            if (w <= 0) goto out;
            done += w;
        }
        remain -= n;
    }
    // Require the sender's write half to be closed. Never accept a prefix.
    if (get_bytes(b, 1) != 0 || fsync(fd) || !digest_file(fd, bytes, actual, false) ||
        strcmp(actual, digest)) goto out;
    if (close(fd)) { fd = -1; goto out; }
    fd = -1;
    struct stat st;
    if (fstatat(dir, tmp, &st, AT_SYMLINK_NOFOLLOW) || st.st_ino != own.st_ino ||
        st.st_dev != own.st_dev || st.st_nlink != 1 || !wait_io(-1, 0) ||
        linkat(dir, tmp, dir, name, 0)) goto out;
    result = 3;
    remove_owned(dir, tmp, &own);
    if (fsync(dir) == 0 && fstatat(dir, tmp, &st, AT_SYMLINK_NOFOLLOW) < 0 &&
        errno == ENOENT && !fstatat(dir, name, &st, AT_SYMLINK_NOFOLLOW) &&
        st.st_dev == own.st_dev && st.st_ino == own.st_ino && st.st_nlink == 1 &&
        reply(true, 0, actual)) result = 0;
out:
    if (fd >= 0) close(fd);
    remove_owned(dir, tmp, &own);
    return result;
}

int main(int argc, char **argv) {
    if ((argc != 3 && argc != 4) || (argc == 4 && strcmp(argv[3], "--path")) ||
        (strcmp(argv[1], "send") && strcmp(argv[1], "receive"))) return 2;
    char *end;
    long ttl = strtol(argv[2], &end, 10);
    struct stat handoff;
    int64_t start = now();
    if (*end || ttl < 1 || ttl > 90 || start == INT64_MAX ||
        fstat(4, &handoff) || !S_ISFIFO(handoff.st_mode) || !private_dir(AT_FDCWD)) return 2;
    deadline = start + ttl * 1000;
    signal(SIGPIPE, SIG_IGN);
    struct sigaction sa = {.sa_handler = stop};
    sigemptyset(&sa.sa_mask);
    sigaction(SIGTERM, &sa, NULL); sigaction(SIGINT, &sa, NULL); sigaction(SIGHUP, &sa, NULL);
    umask(0077);
    bool receive = !strcmp(argv[1], "receive");
    char name[NAME_MAX + 1], hash[65] = {0};
    int file = chosen(receive, argc == 4, name);
    if (file < 0) return 1;
    struct stat st;
    if (receive) {
        if (!private_dir(file) || !fstatat(file, name, &st, AT_SYMLINK_NOFOLLOW) ||
            errno != ENOENT) return 1;
    } else if (fstat(file, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1 ||
               st.st_size < 0 || st.st_size > MAX_BYTES ||
               !digest_file(file, (size_t)st.st_size, hash, false)) return 1;
    int listener = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    struct sockaddr_un addr = {.sun_family = AF_UNIX, .sun_path = ENDPOINT};
    struct stat socket_id = {0};
    int rc = 1;
    if (listener < 0 || bind(listener, (void *)&addr, sizeof(addr)) ||
        lstat(ENDPOINT, &socket_id) || listen(listener, 1)) goto done;
    unsigned char rnd[8];
    char token[18];
    if (getrandom(rnd, sizeof(rnd), 0) != sizeof(rnd) || !wait_io(-1, 0)) goto done;
    hex(token, rnd, sizeof(rnd));
    token[16] = '\n';
#ifdef YUDI_FILE_AUTHORITY
    if (!issue_grant()) goto done;
#endif
    if (!wait_io(4, POLLOUT) || write(4, token, 17) != 17) goto done;
    close(4);
    if (!wait_io(listener, POLLIN)) goto done;
    peer = accept4(listener, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
    close(listener); listener = -1;
    remove_owned(AT_FDCWD, ENDPOINT, &socket_id);
    struct ucred cred;
    socklen_t len = sizeof(cred);
    if (peer < 0 || getsockopt(peer, SOL_SOCKET, SO_PEERCRED, &cred, &len) ||
        len != sizeof(cred) || cred.uid != geteuid()) goto done;
    size_t bytes;
    if (!request(receive, token, &bytes, hash)) goto done;
    if (receive) rc = receive_file(file, name, bytes, hash);
    else {
        // Only the selected empty GET body is valid. Wait for the client's
        // half-close so the reply FIN also acknowledges the entire request.
        char extra, actual[65];
        if (get_bytes(&extra, 1) == 0 && reply(false, st.st_size, hash) &&
            digest_file(file, st.st_size, actual, true) &&
            !strcmp(actual, hash)) rc = 0;
    }
done:
#ifdef YUDI_FILE_AUTHORITY
    // Arm the bidirectional filter BEFORE close can generate a late FIN.
    if (rc) revoke_grant();
#endif
    if (listener >= 0) close(listener);
    if (peer >= 0) close(peer);
    close(file);
    remove_owned(AT_FDCWD, ENDPOINT, &socket_id);
#ifndef YUDI_FILE_AUTHORITY
    puts(rc == 3 ? "FILE4 uncertain" : rc ? "FILE4 incomplete" :
         receive ? "FILE4 published" : "FILE4 sent");
#endif
    return rc;
}
