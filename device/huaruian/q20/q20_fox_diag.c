// Diagnostic ramdisk only. PID 1 must still exec OrangeFox's original init.
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/sysmacros.h>
#include <time.h>
#include <unistd.h>

#define NODE "/dev/q20-md"
#define STAGE "/dev/q20-log-mount"
#define SINK "/q20-fox-sink"
#define CURRENT "q20-fox.log"
#define PREVIOUS "q20-fox.previous.log"
#define LIMIT (128 * 1024)
#define RESERVE (4 * 1024 * 1024)
#define MOUNT_FLAGS (MS_NOSUID | MS_NODEV | MS_NOEXEC | MS_NOATIME)

static int64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static bool read_text(int dir, const char *name, char *buf, size_t size) {
    int fd = openat(dir, name, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return false;
    ssize_t n = read(fd, buf, size - 1);
    close(fd);
    if (n <= 0 || n == (ssize_t)size - 1) return false;
    buf[n] = 0;
    return true;
}

// Do not assume a fixed UFS enumeration order or use the raw GPT 'metadata'.
// sysfs start and size are 512-byte sectors even on this 4096-byte UFS.
static dev_t find_partition(void) {
    DIR *devices = opendir("/sys/class/block");
    if (!devices) return 0;
    struct dirent *entry;
    dev_t result = 0;
    while ((entry = readdir(devices))) {
        if (entry->d_name[0] == '.') continue;
        int dir = openat(dirfd(devices), entry->d_name, O_DIRECTORY | O_RDONLY | O_CLOEXEC);
        if (dir < 0) continue;
        char event[1024], start[32], size[32];
        unsigned major_num, minor_num;
        bool match = read_text(dir, "uevent", event, sizeof(event)) &&
                     strstr(event, "\nPARTNAME=md_udc\n") &&
                     sscanf(event, "MAJOR=%u\nMINOR=%u", &major_num, &minor_num) == 2 &&
                     read_text(dir, "start", start, sizeof(start)) && !strcmp(start, "242752\n") &&
                     read_text(dir, "size", size, sizeof(size)) && !strcmp(size, "46288\n");
        close(dir);
        if (!match) continue;
        if (result) { result = 0; break; }
        result = makedev(major_num, minor_num);
    }
    closedir(devices);
    return result;
}

static bool safe_log(int dir, const char *name) {
    struct stat st;
    if (fstatat(dir, name, &st, AT_SYMLINK_NOFOLLOW) < 0) return errno == ENOENT;
    return S_ISREG(st.st_mode) && st.st_nlink == 1 && st.st_uid == 0 && st.st_size <= LIMIT;
}

static int rotate(int dir) {
    struct statvfs space;
    if (fstatvfs(dir, &space) || (uint64_t)space.f_bavail * space.f_frsize < RESERVE + LIMIT ||
        !safe_log(dir, CURRENT) || !safe_log(dir, PREVIOUS)) return -1;
    if (renameat(dir, CURRENT, dir, PREVIOUS) && errno != ENOENT) return -1;
    int fd = openat(dir, CURRENT, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW | O_APPEND, 0600);
    if (fd < 0) return -1;
    // log group allows the stock A11 adb shell to retrieve the trace after fallback.
    if (fchown(fd, 0, 1007) || fchmod(fd, 0640) || fsync(dir)) {
        close(fd);
        return -1;
    }
    return fd;
}

static int open_log(bool recovery) {
    dev_t dev = 0;
    for (int i = 0; i < 40 && !(dev = find_partition()); ++i) usleep(25000);
    if (!dev || mknod(NODE, S_IFBLK | 0600, dev)) return -1;
    int block = open(NODE, O_RDONLY | O_CLOEXEC);
    uint64_t bytes;
    bool valid = block >= 0 && !ioctl(block, BLKGETSIZE64, &bytes) && bytes == 23699456;
    if (block >= 0) close(block);
    int fd = -1;
    if (valid && !mkdir(STAGE, 0700)) {
        if (!mount(NODE, STAGE, "ext4", MOUNT_FLAGS, "errors=remount-ro")) {
            int dir = open(STAGE, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
            if (dir >= 0) {
                fd = rotate(dir);
                close(dir);
            }
            // Only the new log is writable through the short-lived bind.
            // Leave the rest of /metadata read-only for the recovery UI.
            if (fd >= 0 && recovery && !mount(STAGE, "/metadata", NULL, MS_BIND, NULL)) {
                if (mount(NULL, "/metadata", NULL, MS_REMOUNT | MS_BIND | MS_RDONLY | MOUNT_FLAGS, NULL)) {
                    umount2("/metadata", MNT_DETACH);
                } else {
                    int sink = open(SINK, O_CREAT | O_EXCL | O_CLOEXEC | O_WRONLY, 0000);
                    if (sink >= 0) {
                        close(sink);
                        if (mount(STAGE "/" CURRENT, SINK, NULL, MS_BIND, NULL)) unlink(SINK);
                    }
                }
            }
            umount2(STAGE, MNT_DETACH);
        }
        rmdir(STAGE);
    }
    unlink(NODE);
    return fd;
}

static size_t written;
static bool emit(int fd, const char *tag, const char *msg) {
    char line[1024];
    size_t len = strcspn(msg, "\r\n");
    int n = snprintf(line, sizeof(line), "%lld %s %.*s\n", (long long)now_ms(), tag,
                     (int)(len > 960 ? 960 : len), msg);
    if (n <= 0 || n >= (int)sizeof(line) || written + n > LIMIT) return false;
    if (write(fd, line, n) != n) return false;
    written += n;
    return true;
}

static bool private_line(const char *msg) {
    static const char *const skip[] = {"serial", "cmdline", "command line", "androidboot.",
        "imei", "meid", "socid", "password", "token", "address=", "key=", "/data/media/"};
    for (size_t i = 0; i < sizeof(skip) / sizeof(*skip); ++i)
        if (strcasestr(msg, skip[i])) return true;
    return false;
}

static void collect(int fd, int kmsg, bool late) {
    FILE *fox = NULL;
    int64_t end = now_ms() + (late ? 45000 : 8000);
    char buf[4096];
    bool skip_early = late;
    while (now_ms() < end && written < LIMIT - 1024) {
        size_t last = written;
        for (int i = 0; kmsg >= 0 && i < 64; ++i) {
            ssize_t n = read(kmsg, buf, sizeof(buf) - 1);
            if (n < 0 && errno == EPIPE) continue;
            if (n < 0 && errno != EAGAIN && errno != EINTR) {
                // When enforcement starts the early kernel context loses
                // kmsg access. The recovery service will reopen it.
                if (!late) return;
                kmsg = -1;
            }
            if (n <= 0) {
                skip_early = false;
                break;
            }
            buf[n] = 0;
            char *msg = strchr(buf, ';');
            if (!msg) continue;
            ++msg;
            if (strstr(msg, "init second stage started")) {
                if (!late) return;
                skip_early = false;
            }
            if (skip_early) continue;
            if (!private_line(msg) && (strstr(msg, "init:") || strstr(msg, "ueventd:") ||
                strstr(msg, "SELinux:") || strstr(msg, "linker") || strstr(msg, "recovery") ||
                strstr(msg, "CANNOT LINK") || strstr(msg, "avc: denied") || strstr(msg, "Fatal signal"))) {
                if (!emit(fd, "kernel", msg)) return;
            }
        }
        if (late && !fox) {
            int f = open("/tmp/recovery.log", O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
            if (f >= 0) {
                fox = fdopen(f, "r");
                if (!fox) close(f);
                else if (!emit(fd, "stage", "recovery.log opened")) return;
            }
        }
        if (fox) {
            clearerr(fox);
            for (int i = 0; i < 32 && fgets(buf, 960, fox); ++i)
                if (!private_line(buf) && !emit(fd, "fox", buf)) return;
        }
        if (written != last && fdatasync(fd)) return;
        usleep(50000);
    }
    emit(fd, "stage", written >= LIMIT - 1024 ? "limit" : "timeout");
}

int q20_collect_log(void) {
    int fd = open(SINK, O_WRONLY | O_NOFOLLOW | O_APPEND | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return 1;
    struct stat st, expected;
    if (flock(fd, LOCK_EX) || fstat(fd, &st) || lstat("/metadata/" CURRENT, &expected) ||
        !S_ISREG(st.st_mode) || st.st_uid || st.st_nlink != 1 ||
        st.st_dev != expected.st_dev || st.st_ino != expected.st_ino || st.st_size >= LIMIT)
        return 1;
    written = st.st_size;
    umount2(SINK, MNT_DETACH);
    unlink(SINK);
    int kmsg = open("/dev/kmsg", O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    if (!emit(fd, "stage", kmsg < 0 ? "early-init without kmsg" : "early-init handoff") ||
        fdatasync(fd)) return 1;
    collect(fd, kmsg, true);
    return fdatasync(fd) != 0;
}

int q20_start_log(void) {
    char cmd[4096];
    if (mount("proc", "/proc", "proc", MS_RDONLY, NULL)) return -1;
    bool ok = read_text(AT_FDCWD, "/proc/cmdline", cmd, sizeof(cmd));
    umount("/proc");
    if (!ok) return -1;
    bool slot_b = false, normal = false, twrp = false;
    for (char *arg = strtok(cmd, " \n"); arg; arg = strtok(NULL, " \n")) {
        if (!strncmp(arg, "androidboot.slot_suffix=", sizeof("androidboot.slot_suffix=") - 1)) {
            if (strcmp(arg, "androidboot.slot_suffix=_b")) return -1;
            slot_b = true;
        }
        normal |= !strcmp(arg, "androidboot.force_normal_boot=1");
        twrp |= !strcmp(arg, "twrpfastboot=1");
    }
    if (!slot_b || mount("sysfs", "/sys", "sysfs", MS_RDONLY, NULL)) return -1;
    int fd = open_log(!normal || twrp);
    umount("/sys");
    if (fd < 0) return -1;
    char start[128];
    snprintf(start, sizeof(start), "q20-fox-v1 slot=_b force_normal_boot=%d twrpfastboot=%d wall=%lld",
             normal, twrp, (long long)time(NULL));
    if (!emit(fd, "pid1", start) || fdatasync(fd) || (normal && !twrp)) {
        close(fd);
        return -1;
    }
    int kmsg = -1;
    if (!mknod("/dev/kmsg", S_IFCHR | 0600, makedev(1, 11)) || errno == EEXIST) {
        kmsg = open("/dev/kmsg", O_RDONLY | O_NONBLOCK | O_CLOEXEC);
        if (kmsg >= 0) lseek(kmsg, 0, SEEK_END);
    }
    pid_t child = fork();
    if (!child) {
        if (flock(fd, LOCK_EX | LOCK_NB)) _exit(1);
        emit(fd, "stage", kmsg >= 0 ? "watching kmsg" : "kmsg unavailable");
        fdatasync(fd);
        if (kmsg >= 0) collect(fd, kmsg, false);
        fdatasync(fd);
        _exit(0);
    }
    if (child < 0) {
        emit(fd, "stage", "fork failed");
        fdatasync(fd);
    }
    if (kmsg >= 0) close(kmsg);
    return fd;
}
