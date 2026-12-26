// Q20 LK reserves only 16 MiB for the compressed ramdisk. The stock kernel
// unpacks the outer gzip; PID 1 expands the signed XZ payload into rootfs.
#include <archive.h>
#include <archive_entry.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

#include <7zCrc.h>
#include <Alloc.h>
#include <Xz.h>

#ifdef Q20_INSTALLER
#define PAYLOAD "/q20-install/recovery.cpio.xz"
#else
#define PAYLOAD "/recovery.cpio.xz"
#endif
#define MAX_CPIO (80U << 20)

struct buffer {
    const void *bytes;
    size_t size;
};

static la_ssize_t read_buffer(struct archive *a, void *opaque, const void **out) {
    (void)a;
    struct buffer *b = opaque;
    *out = b->bytes;
    size_t n = b->size;
    b->size = 0;
    return n;
}

static bool populate_root(struct buffer *cpio) {
    struct archive *in = archive_read_new();
    struct archive *disk = archive_write_disk_new();
    struct archive_entry *entry;
    bool ok = false;
    if (!in || !disk || archive_read_support_format_cpio(in) != ARCHIVE_OK ||
        archive_read_open(in, cpio, NULL, read_buffer, NULL) != ARCHIVE_OK ||
        archive_write_disk_set_options(disk, ARCHIVE_EXTRACT_PERM | ARCHIVE_EXTRACT_OWNER |
            ARCHIVE_EXTRACT_SECURE_SYMLINKS | ARCHIVE_EXTRACT_SECURE_NODOTDOT |
            ARCHIVE_EXTRACT_SECURE_NOABSOLUTEPATHS | ARCHIVE_EXTRACT_NO_OVERWRITE) != ARCHIVE_OK)
        goto done;

    int status;
    while ((status = archive_read_next_header(in, &entry)) == ARCHIVE_OK) {
        const char *name = archive_entry_pathname(entry);
        // Never extract to the diagnostic metadata mount or replace PID 1.
        if (!strcmp(name, "init") || !strcmp(name, "metadata")) continue;
        if (!strncmp(name, "metadata/", 9) || archive_write_header(disk, entry) != ARCHIVE_OK)
            goto done;
        const void *data;
        size_t n;
        la_int64_t pos;
        while ((status = archive_read_data_block(in, &data, &n, &pos)) == ARCHIVE_OK) {
            if (archive_write_data_block(disk, data, n, pos) != ARCHIVE_OK) goto done;
        }
        if (status != ARCHIVE_EOF || archive_write_finish_entry(disk) != ARCHIVE_OK) goto done;
    }
    ok = status == ARCHIVE_EOF && archive_write_close(disk) == ARCHIVE_OK;
done:
    archive_write_free(disk);
    archive_read_free(in);
    return ok;
}

bool q20_unpack(const void *src, size_t packed, const char *root) {
    SizeT input_size = packed, output_size = MAX_CPIO;
    void *dst = mmap(NULL, output_size, PROT_READ | PROT_WRITE,
                     MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (dst == MAP_FAILED) return false;

    CrcGenerateTable();
    CXzUnpacker decoder;
    ECoderStatus status;
    XzUnpacker_Construct(&decoder, &g_Alloc);
    SRes result = XzUnpacker_CodeFull(&decoder, dst, &output_size,
                                      src, &input_size, CODER_FINISH_END, &status);
    bool valid = result == SZ_OK && input_size == packed &&
                 XzUnpacker_IsStreamWasFinished(&decoder);
    XzUnpacker_Free(&decoder);
    bool ok = false;
    if (valid && chdir(root) == 0) {
        struct buffer cpio = {dst, output_size};
        ok = populate_root(&cpio) && access("system/bin/init", X_OK) == 0 &&
             access("system/bin/recovery", X_OK) == 0;
    }
    munmap(dst, MAX_CPIO);
    return ok;
}

#ifndef Q20_NATIVE
static bool unpack(void) {
    int fd = open(PAYLOAD, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || st.st_size <= 0 || st.st_size > (15 << 20)) return false;
    void *src = mmap(NULL, st.st_size, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    if (src == MAP_FAILED) return false;
#ifdef Q20_INSTALLER
    // Retain the exact compressed recovery for installation to the other slot.
    bool ok = !chmod("/q20-install/install", 0755) && q20_unpack(src, st.st_size, "/");
#else
    bool ok = !unlink(PAYLOAD) && q20_unpack(src, st.st_size, "/");
#endif
    munmap(src, st.st_size);
    return ok;
}

#ifdef Q20_DIAGNOSTIC
int q20_start_log(void);
int q20_collect_log(void);
#endif

int main(int argc, char **argv) {
    int log = -1;
#ifdef Q20_DIAGNOSTIC
    if (getpid() != 1)
        return argc == 2 && !strcmp(argv[1], "--q20-log") ? q20_collect_log() : 1;
    log = q20_start_log();
#else
    (void)argc;
    if (getpid() != 1) return 1;
#endif
    if (!unpack()) {
        if (log >= 0) {
            dprintf(log, "pid1: ramdisk expansion failed\n");
            fdatasync(log);
        }
        return 126;
    }
#ifndef Q20_DIAGNOSTIC
    // The diagnostic build keeps /init for its second-stage service.
    if (unlink("/init") || symlink("/system/bin/init", "/init")) return 126;
#endif
    if (log >= 0) {
        dprintf(log, "pid1: ramdisk expanded, starting Android init\n");
        fdatasync(log);
    }
    execv("/system/bin/init", argv);
    if (log >= 0) {
        dprintf(log, "pid1: exec init failed: %m\n");
        fdatasync(log);
    }
    return 127;
}
#endif
