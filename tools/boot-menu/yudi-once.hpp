// SPDX-License-Identifier: GPL-3.0-or-later
// OrangeFox only. No mount, decryption, shell or boot partition operations.
#pragma once
#include <cerrno>
#include <cstdio>
#include <ctime>
#include <fcntl.h>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <signal.h>
#include <sys/wait.h>

namespace yudi {
struct File {
    int fd;
    explicit File(int n) : fd(n) {}
    File(const File&) = delete;
    File& operator=(const File&) = delete;
    ~File() { if (fd >= 0) close(fd); }
    bool valid(mode_t mode) const {
        struct stat st {};
        return fd >= 0 && fstat(fd, &st) == 0 && st.st_uid == geteuid() &&
               (st.st_mode & (S_IFMT | 07777)) == mode &&
               (S_ISDIR(st.st_mode) || st.st_nlink == 1);
    }
    bool absent(const char *name) const {
        struct stat st {};
        return fstatat(fd, name, &st, AT_SYMLINK_NOFOLLOW) == -1 && errno == ENOENT;
    }
};

inline bool stage(const char *root, const char *module, const std::string& mode,
                  const std::string& slot, time_t now) {
    if ((mode != "probe" && mode != "desktop") || (slot != "_a" && slot != "_b") ||
        now < 1704067200 || now > 4102444799LL) return false;
    const int flags = O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK;
    File mod(open(module, flags | O_DIRECTORY));
    if (mod.fd < 0 || !mod.absent("disable") || !mod.absent("remove")) return false;
    File service(openat(mod.fd, "service.sh", flags));
    File host(openat(mod.fd, "host.sh", flags));
    if (!(service.valid(S_IFREG | 0755) || service.valid(S_IFREG | 0644)) ||
        !(host.valid(S_IFREG | 0755) || host.valid(S_IFREG | 0644))) return false;
    File dir(open(root, flags | O_DIRECTORY));
    if (!dir.valid(S_IFDIR | 0700) || !dir.absent(".upgrade-pending")) return false;
    File conf(openat(dir.fd, "active.conf", flags));
    if (!conf.valid(S_IFREG | 0600)) return false;
    char buf[160];
    const ssize_t n = read(conf.fd, buf, sizeof(buf));
    if (n <= 0 || n >= static_cast<ssize_t>(sizeof(buf))) return false;
    const std::string data(buf, n);
    const std::string prefix = "revision=kit-";
    const std::string key = "\nlauncher_sha256=";
    if (data.size() != prefix.size() + 16 + key.size() + 64 + 1) return false;
    const std::string sha = data.substr(data.size() - 65, 64);
    if (sha.find_first_not_of("0123456789abcdef") != std::string::npos ||
        data != prefix + sha.substr(0, 16) + key + sha + "\n") return false;

    const std::string record = "YUDI1 " + mode + " " + std::to_string(now) + " " + slot + " " + sha + "\n";
    // Recovery has a single GUI thread. Publish only a complete, durable record.
    const char *tmp = ".fox-writing";
    if (unlinkat(dir.fd, tmp, 0) < 0 && errno != ENOENT) return false;
    File file(openat(dir.fd, tmp, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600));
    if (!file.valid(S_IFREG | 0600) ||
        write(file.fd, record.data(), record.size()) != static_cast<ssize_t>(record.size()) ||
        fsync(file.fd) != 0 || renameat(dir.fd, tmp, dir.fd, ".fox-next") != 0) {
        unlinkat(dir.fd, tmp, 0);
        return false;
    }
    if (fsync(dir.fd) == 0) return true;
    unlinkat(dir.fd, ".fox-next", 0);
    return false;
}
// Only the immutable recovery ramdisk may supply the foreground entry point.
// No shell expression, pathname or executable comes from the UI or /data.
inline bool recovery_command(bool check) {
    constexpr const char *script = "/system/bin/yudi-recovery.sh";
    struct stat st {};
    if (lstat(script, &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != 0 ||
        (st.st_mode & 0022) || geteuid() != 0) return false;
    pid_t pid = fork();
    if (pid == 0) {
        execl("/system/bin/sh", "sh", script, check ? "check" : "run",
              static_cast<char *>(nullptr));
        _exit(127);
    }
    if (pid < 0) return false;
    int status = 0;
    pid_t waited;
    do { waited = waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    return waited == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

inline bool consumer_gone(const char *module, const char *state) {
    struct stat st {};
    if (lstat(module, &st) == 0 || errno != ENOENT) return false;
    File dir(open(state, O_DIRECTORY | O_RDONLY | O_NOFOLLOW | O_CLOEXEC));
    if (dir.fd < 0) return errno == ENOENT;
    if (!dir.valid(S_IFDIR | 0700)) return false;
    File pidfile(openat(dir.fd, "native.pid", O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK));
    if (pidfile.fd < 0 || fstat(pidfile.fd, &st) || !S_ISREG(st.st_mode)) return false;
    char buf[16];
    ssize_t n = read(pidfile.fd, buf, sizeof(buf));
    if (n <= 0 || n >= static_cast<ssize_t>(sizeof(buf))) return false;
    if (buf[n-1] == '\n') --n;
    if (n < 1 || n > 9 || buf[0] == '0') return false;
    int id = 0;
    for (ssize_t i = 0; i < n; ++i) {
        if (buf[i] < '0' || buf[i] > '9') return false;
        id = id * 10 + (buf[i] - '0');
    }
    return id > 1 && kill(id, 0) == -1 && errno == ESRCH;
}

// runPages has closed its control channels. Do not expose the file manager
// or race a still-live foreground consumer, even if its shell was killed.
template<typename Host> bool handoff(Host& h) {
    if (!h.ready() || !h.command(true) || !h.ready()) return false;
    h.release_input();
    bool ok = false;
    if (h.release_display()) {
        ok = h.command(false);
        while (!h.idle()) h.pause();
    }
    while (!h.resume_display()) h.pause();
    while (!h.resume_input()) h.pause();
    return ok;
}
}  // namespace yudi
