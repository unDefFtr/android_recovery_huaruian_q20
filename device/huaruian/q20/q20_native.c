// The ROM's first gzip member stays intact. The second supplies this PID 1,
// the original init entry and a locator for the signed, slot-local recovery.
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <Sha256.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#define ROOT "/q20-recovery-root"
#define BOOT_SIZE (32U << 20)
#define PAYLOAD_END (BOOT_SIZE - 69632U)
#define NODE "/dev/q20-boot"

// Little endian ARM64. See patch_boot.py.
struct locator {
    uint32_t offset;
    uint32_t size;
    unsigned char sha256[SHA256_DIGEST_SIZE];
};
_Static_assert(sizeof(struct locator) == 40, "payload locator ABI");
bool q20_unpack(const void *src, size_t packed, const char *root);

static int error(const char *message) {
    int saved = errno;
    int fd = open("/dev/kmsg", O_WRONLY | O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW);
    if (fd < 0 && !mknod("/dev/q20-kmsg", S_IFCHR | 0600, makedev(1, 11))) {
        fd = open("/dev/q20-kmsg", O_WRONLY | O_CLOEXEC | O_NONBLOCK);
        unlink("/dev/q20-kmsg");
    }
    if (fd >= 0) dprintf(fd, "<3>q20-native: %s (errno %d)\n", message, saved);
    return 126;
}

static bool read_text(int dir, const char *name, char *buf, size_t size) {
    int fd = openat(dir, name, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return false;
    ssize_t n = TEMP_FAILURE_RETRY(read(fd, buf, size - 1));
    close(fd);
    if (n <= 0 || (size_t)n == size - 1) return false;
    buf[n] = 0;
    return true;
}

// No ueventd, devtmpfs or by-name symlinks are required at this point.
static dev_t boot_device(const char *part) {
    DIR *blocks = opendir("/sys/class/block");
    if (!blocks) return 0;
    dev_t dev = 0;
    struct dirent *entry;
    while ((entry = readdir(blocks))) {
        if (entry->d_name[0] == '.') continue;
        int dir = openat(dirfd(blocks), entry->d_name, O_DIRECTORY | O_RDONLY | O_CLOEXEC);
        if (dir < 0) continue;
        char event[1024];
        unsigned major_num, minor_num;
        bool match = read_text(dir, "uevent", event, sizeof(event)) && strstr(event, part) &&
                     sscanf(event, "MAJOR=%u\nMINOR=%u", &major_num, &minor_num) == 2;
        close(dir);
        if (!match) continue;
        if (dev) {
            dev = 0;
            break;
        }
        dev = makedev(major_num, minor_num);
    }
    closedir(blocks);
    return dev;
}

static bool read_payload(const char *part, const struct locator *loc, unsigned char *payload) {
    if (mount("sysfs", "/sys", "sysfs", 0, NULL)) return false;
    dev_t dev = 0;
    for (int i = 0; i < 80 && !(dev = boot_device(part)); ++i) usleep(25000);
    if (umount("/sys") || !dev || mknod(NODE, S_IFBLK | 0600, dev)) return false;
    int fd = open(NODE, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    unlink(NODE);
    if (fd < 0) return false;
    uint64_t bytes;
    uint32_t done = 0;
    if (!ioctl(fd, BLKGETSIZE64, &bytes) && bytes == BOOT_SIZE) {
        while (done < loc->size) {
            ssize_t n = TEMP_FAILURE_RETRY(pread(fd, payload + done, loc->size - done,
                                                 loc->offset + done));
            if (n <= 0) break;
            done += n;
        }
    }
    close(fd);
    return done == loc->size;
}

static int recovery(const char *part, char **argv) {
    struct locator loc;
    int fd = open("/.q20-fox", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0 || TEMP_FAILURE_RETRY(read(fd, &loc, sizeof(loc))) != sizeof(loc))
        return error("cannot read locator");
    close(fd);
    // The slot-local XZ is read after boot. Only the gzip ramdisk occupies LK's window.
    if (!loc.size || loc.size >= PAYLOAD_END || !loc.offset ||
        loc.offset != ((PAYLOAD_END - loc.size) & ~4095U))
        return error("invalid locator");
    unsigned char *xz = malloc(loc.size);
    if (!xz || !read_payload(part, &loc, xz)) return error("cannot read slot payload");
    unsigned char digest[SHA256_DIGEST_SIZE];
    CSha256 hash;
    Sha256Prepare();
    Sha256_Init(&hash);
    Sha256_Update(&hash, xz, loc.size);
    Sha256_Final(&hash, digest);
    if (memcmp(digest, loc.sha256, sizeof(digest))) return error("invalid payload digest");

    // Bind an empty subtree of the kernel rootfs, as Android does for
    // first_stage_ramdisk. A new tmpfs labels the linker as tmpfs, not rootfs.
    if (mkdir(ROOT, 0755) || mount(ROOT, ROOT, NULL, MS_BIND, NULL))
        return error("cannot create recovery root");
    if (!q20_unpack(xz, loc.size, ROOT)) return error("recovery extraction failed");
    free(xz);
    // Only installer builds contain this directory. Keep the verified 40-byte
    // locator, not a second copy of the entire XZ in RAM. Failure disables the
    // optional OTA action; it must never prevent Recovery from starting.
    fd = open(ROOT "/q20-keep/locator", O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC, 0400);
    if (fd >= 0) {
        if (TEMP_FAILURE_RETRY(write(fd, &loc, sizeof(loc))) != sizeof(loc))
            unlink(ROOT "/q20-keep/locator");
        close(fd);
    }
    if (mkdir(ROOT "/metadata", 0755) || symlink("/system/bin/init", ROOT "/init"))
        return error("cannot prepare recovery init");
    if (chdir(ROOT) || mount(".", "/", NULL, MS_MOVE, NULL) || chroot(".") || chdir("/"))
        return error("cannot switch recovery root");
    execv("/init", argv);
    return error("recovery init exec failed");
}

int main(int argc, char **argv) {
    if (getpid() != 1 || !argc) return 1;
    char cmd[8192];
    if (mount("proc", "/proc", "proc", 0, NULL)) return error("cannot mount proc");
    bool ok = read_text(AT_FDCWD, "/proc/cmdline", cmd, sizeof(cmd));
    if (umount("/proc") || !ok) return error("cannot obtain boot mode");
    bool normal = false, a = false, b = false;
    for (char *arg = strtok(cmd, " \t\n"); arg; arg = strtok(NULL, " \t\n")) {
        normal |= !strcmp(arg, "androidboot.force_normal_boot=1");
        a |= !strcmp(arg, "androidboot.slot_suffix=_a");
        b |= !strcmp(arg, "androidboot.slot_suffix=_b");
    }
    argv[0] = "/init";
    if (normal) {
        if (rename("/.q20-init", "/init") || unlink("/.q20-fox"))
            return error("cannot restore native init");
        execv("/init", argv);
        return error("native init exec failed");
    }
    if (a == b) return error("missing or conflicting boot slot");
    return recovery(a ? "\nPARTNAME=boot_a\n" : "\nPARTNAME=boot_b\n", argv);
}
