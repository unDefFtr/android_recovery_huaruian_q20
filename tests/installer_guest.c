#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/sysmacros.h>
#include <sys/wait.h>
#include <unistd.h>

static int copy_file(const char *src, const char *dst) {
    int in = open(src, O_RDONLY), out = open(dst, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (in < 0 || out < 0) return -1;
    char b[65536]; ssize_t n;
    while ((n = read(in, b, sizeof b)) > 0) {
        ssize_t off = 0;
        while (off < n) { ssize_t w = write(out, b + off, (size_t)(n-off)); if (w <= 0) return -1; off += w; }
    }
    close(in); close(out); return n < 0 ? -1 : 0;
}

static int invoke(char *const argv[]) {
    pid_t pid = fork();
    if (pid == 0) { execv(argv[0], argv); _exit(127); }
    int status;
    return pid > 0 && waitpid(pid, &status, 0) == pid && WIFEXITED(status) ? WEXITSTATUS(status) : 255;
}

int main(void) {
    mkdir("/dev", 0755);
    mknod("/dev/console", S_IFCHR | 0600, makedev(5, 1));
    int console = open("/dev/console", O_RDWR);
    if (console >= 0) { dup2(console, 0); dup2(console, 1); dup2(console, 2); }
    const char *mods[] = {"/virtio_pci_legacy_dev.ko", "/virtio_pci_modern_dev.ko", "/virtio_pci.ko", "/virtio_blk.ko"};
    for (unsigned i=0; i<sizeof(mods)/sizeof(mods[0]); ++i) {
        int fd=open(mods[i], O_RDONLY|O_CLOEXEC);
        if (fd < 0 || syscall(SYS_finit_module, fd, "", 0)) { perror(mods[i]); return 1; }
        close(fd);
    }
    if (mount("sysfs", "/sys", "sysfs", 0, NULL) || mount("proc", "/proc", "proc", 0, NULL)) return 1;
    FILE *dev = NULL;
    for (int i = 0; i < 80 && !(dev = fopen("/sys/block/vda/dev", "r")); ++i) usleep(25000);
    unsigned major_num, minor_num;
    if (!dev || fscanf(dev, "%u:%u", &major_num, &minor_num) != 2) return 1;
    fclose(dev);
    if (mknod("/dev/vda", S_IFBLK | 0600, makedev(major_num, minor_num))) return 1;
    mknod("/dev/null", S_IFCHR | 0666, makedev(1, 3));
    mknod("/dev/urandom", S_IFCHR | 0666, makedev(1, 9));
    mkdir("/scratch", 0700);
    if (mount("/dev/vda", "/scratch", "ext4", 0, "") != 0) { perror("mount scratch"); return 1; }
    const char *names[] = {"stock", "alternate", "current"};
    const int count = access("/scratch/current.img", R_OK) == 0 ? 3 : 2;
    for (int i=0; i<count; ++i) {
        char input[128], output[128];
        snprintf(input,sizeof input,"/scratch/%s.img",names[i]);
        snprintf(output,sizeof output,"/scratch/%s.patched.img",names[i]);
        char *args[] = {"/q20-install/install", "--patch", input, output, NULL};
        if (invoke(args) != 0 || access(output, R_OK) != 0) { fprintf(stderr,"patch failed: %s\n",names[i]); return 1; }
        char *again[] = {"/q20-install/install", "--patch", output, "/scratch/rejected.img", NULL};
        if (invoke(again) != 1 || access("/scratch/rejected.img", F_OK) == 0) { fprintf(stderr,"accepted prepatched input\n"); return 1; }
        printf("PATCH_OK: %s\n", names[i]);
    }
    // No running Recovery or Boot HAL in this guest. Neither label authorizes a write.
    for (char slot = 'A'; slot <= 'B'; ++slot) {
        char label[] = {slot, 0};
        char *guard[] = {"/q20-install/install", "--install", label, NULL};
        if (invoke(guard) != 1) { fprintf(stderr,"transaction guard failed\n"); return 1; }
    }
    char *v0[] = {"/q20-install/install", "--patch", "/scratch/v0.img", "/scratch/v0-out.img", NULL};
    if (invoke(v0) != 1 || access("/scratch/v0-out.img", F_OK) == 0) {
        fprintf(stderr,"accepted v0 input\n"); return 1;
    }
    {
        char *overwrite[] = {"/q20-install/install", "--patch", "/scratch/stock.img", "/scratch/stock.img", NULL};
        if (invoke(overwrite) != 1) { fprintf(stderr,"overwrote input\n"); return 1; }
        if (copy_file("/scratch/stock.img", "/scratch/tampered.img")) return 1;
        int fd = open("/scratch/tampered.img", O_RDWR);
        unsigned char byte;
        if (fd < 0 || pread(fd, &byte, 1, 4096) != 1) return 1;
        byte ^= 1;
        if (pwrite(fd, &byte, 1, 4096) != 1) return 1;
        close(fd);
        char *bad[] = {"/q20-install/install", "--patch", "/scratch/tampered.img", "/scratch/tampered-out.img", NULL};
        if (invoke(bad) != 1 || access("/scratch/tampered-out.img", F_OK) == 0) {
            fprintf(stderr,"accepted tampered input\n"); return 1;
        }
    }
    if (umount("/scratch")) return 1;
    puts("INSTALLER_GUEST_PASS");
    fflush(stdout);
    reboot(RB_POWER_OFF);
    for (;;) pause();
}
