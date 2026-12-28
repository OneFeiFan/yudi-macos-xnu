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

inline bool active_digest(const std::string& data, std::string& sha) {
    const std::string prefix = "revision=kit-";
    const std::string key = "\nlauncher_sha256=";
    if (data.size() != prefix.size() + 16 + key.size() + 64 + 1) return false;
    sha = data.substr(data.size() - 65, 64);
    if (sha.find_first_not_of("0123456789abcdef") != std::string::npos ||
        data != prefix + sha.substr(0, 16) + key + sha + "\n") return false;
    return true;
}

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
    std::string sha;
    if (!active_digest(data, sha)) return false;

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
// This is a historical receipt, never authorization to start or restore.
// The GUI verifies effective uid and gid 0 before reading. No raw text from
// either file enters the page, including the session ID and launcher digest.
struct History {
    std::string summary, detail, code;
};

inline bool history_field(const std::string& line, const char *key, size_t& pos,
                          std::string& value) {
    const std::string prefix = std::string(key) + "=";
    if (line.compare(pos, prefix.size(), prefix) != 0) return false;
    const size_t start = pos + prefix.size(), end = line.find('\n', start);
    if (end == std::string::npos || start == end) return false;
    value = line.substr(start, end - start);
    pos = end + 1;
    return true;
}

inline bool history_session(const std::string& s) {
    if (s.size() < 38 || s.size() > 46 || s[37] == '0' ||
        s.find_first_not_of("0123456789", 37) != std::string::npos) return false;
    for (size_t i = 0; i <= 36; ++i) {
        const char c = s[i];
        if (i == 8 || i == 13 || i == 18 || i == 23 || i == 36) {
            if (c != '-') return false;
        } else if (!(c >= '0' && c <= '9') && !(c >= 'a' && c <= 'f')) return false;
    }
    return true;
}

// Keep the reader's actual wire version queryable in stripped recovery images.
// Clang may otherwise fold this comparison into immediate integer operands.
#if defined(__has_attribute)
# if __has_attribute(retain)
__attribute__((used, retain))
# endif
#endif
static constexpr char history_format[] = "YUDI_REC1";

inline History history_parse(const std::string& data, const std::string& active) {
    const History bad{"yudi_history_bad", "", ""};
    size_t pos = 0;
    std::string version, sha, session, step, status, reason, selected;
    if (data.size() > 320 || !history_field(data, "format", pos, version) ||
        version != history_format || !history_field(data, "launcher_sha256", pos, sha) ||
        sha.size() != 64 || sha.find_first_not_of("0123456789abcdef") != std::string::npos ||
        !history_field(data, "session", pos, session) || !history_session(session) ||
        !history_field(data, "step", pos, step) || !history_field(data, "status", pos, status) ||
        !history_field(data, "reason", pos, reason) || pos != data.size() ||
        !active_digest(active, selected)) return bad;
    if (selected != sha) return {"yudi_history_changed", "", ""};
    if (status == "returned" && step == "return" && reason == "none")
        return {"yudi_history_returned", "", ""};
    if (step != "selection" && step != "prepare" && step != "native" &&
        step != "launch" && step != "monitor" && step != "cleanup") return bad;
    if (status == "running" && reason == "none")
        return {"yudi_history_open", "yudi_history_wait", step};
    if (status == "presented" && step == "monitor" && reason == "none")
        return {"yudi_history_open", "yudi_history_frame", step};
    if (status != "failed") return bad;
    static const struct { const char *reason, *label; } errors[] = {
        {"graphics", "kit"}, {"preflight", "preflight"}, {"unpaired", "kit"},
        {"disk", "disk"}, {"space", "space"}, {"battery", "battery"},
        {"storage", "disk"}, {"ownership", "disk"}, {"tracing", "hardware"},
        {"trace-instances", "hardware"}, {"state", "disk"}, {"logs", "disk"},
        {"collision", "disk"}, {"native-exited", "display"}, {"native-timeout", "display"},
        {"launcher", "launch"}, {"display-lost", "display"}, {"halt-unconfirmed", "halt"},
        {"incomplete-session", "incomplete"}, {"interrupted", "interrupted"},
        {"unexpected", "unexpected"}, {"cleanup", "cleanup"}
    };
    for (const auto& item : errors) {
        if (reason == item.reason)
            return {"yudi_history_failed", std::string("yudi_history_") + item.label,
                    step + " / " + item.reason};
    }
    return bad;
}

inline bool history_read(const File& dir, const char *name, std::string& out) {
    File f(openat(dir.fd, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK));
    struct stat st {};
    char bytes[321];
    if (!f.valid(S_IFREG | 0600) || fstat(f.fd, &st) || st.st_gid != getegid() ||
        st.st_size <= 0 || st.st_size > 320) return false;
    ssize_t n = read(f.fd, bytes, sizeof(bytes));
    if (n != st.st_size) return false;
    out.assign(bytes, n);
    return true;
}

inline History history(const char *root) {
    const History bad{"yudi_history_bad", "", ""};
    File dir(open(root, O_DIRECTORY | O_RDONLY | O_NOFOLLOW | O_CLOEXEC));
    struct stat st {};
    if (!dir.valid(S_IFDIR | 0700) || fstat(dir.fd, &st) || st.st_gid != getegid()) return bad;
    if (dir.absent(".recovery-result")) return {"yudi_history_none", "", ""};
    std::string active, data, after;
    if (!dir.absent(".upgrade-pending") || !history_read(dir, "active.conf", active) ||
        !history_read(dir, ".recovery-result", data) || !history_read(dir, "active.conf", after) ||
        active != after || !dir.absent(".upgrade-pending")) return bad;
    return history_parse(data, active);
}

// Never put user-provided strings or paths into shell commands. The two
// digests live only in the GUI process between opening the page and swiping.
struct Restore {
    std::string current, previous;
    bool valid() const {
        return current.size() == 64 && previous.size() == 64 &&
            current.find_first_not_of("0123456789abcdef") == std::string::npos &&
            previous.find_first_not_of("0123456789abcdef") == std::string::npos &&
            current.compare(0, 16, previous, 0, 16) != 0;
    }
};

inline Restore review(const char *root) {
    const int flags = O_DIRECTORY | O_RDONLY | O_NOFOLLOW | O_CLOEXEC;
    File dir(open(root, flags));
    struct stat st {};
    std::string conf, saved, after;
    Restore pair;
    if (!dir.valid(S_IFDIR | 0700) || fstat(dir.fd, &st) || st.st_gid != getegid() ||
        !dir.absent(".upgrade-pending") || !dir.absent(".fox-next") ||
        !history_read(dir, "active.conf", conf) || !active_digest(conf, pair.current))
        return {};
    const std::string name = "selection-kit-" + pair.current.substr(0, 16);
    File slot(openat(dir.fd, name.c_str(), flags));
    if (!slot.valid(S_IFDIR | 0700) || fstat(slot.fd, &st) || st.st_gid != getegid() ||
        !slot.absent("no-default") || !history_read(slot, "before.conf", saved) ||
        !active_digest(saved, pair.previous) || !pair.valid() ||
        !history_read(dir, "active.conf", after) || conf != after)
        return {};
    return pair;
}

inline bool run_command(const char *script, const char *op, const Restore *pair, int *code = nullptr) {
    struct stat st {};
    if (lstat(script, &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != 0 ||
        (st.st_mode & 0022) || geteuid() != 0) return false;
    pid_t pid = fork();
    if (pid == 0) {
        if (pair)
            execl("/system/bin/sh", "sh", script, op, pair->current.c_str(),
                  pair->previous.c_str(), static_cast<char *>(nullptr));
        else
            execl("/system/bin/sh", "sh", script, op, static_cast<char *>(nullptr));
        _exit(127);
    }
    if (pid < 0) return false;
    int status = 0;
    pid_t waited;
    do { waited = waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    if (waited != pid || !WIFEXITED(status)) return false;
    if (code) *code = WEXITSTATUS(status);
    return WEXITSTATUS(status) == 0;
}

inline bool recovery_command(bool check, int *code = nullptr) {
    return run_command("/system/bin/yudi-recovery.sh", check ? "check" : "run", nullptr, code);
}

inline bool restore_command(const Restore& pair) {
    return pair.valid() && run_command("/system/bin/yudi-select.sh", "restore-reviewed", &pair);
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
