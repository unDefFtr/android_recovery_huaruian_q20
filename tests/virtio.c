// QEMU virt has modular block drivers, unlike the Q20's built-in UFS driver.
// This is appended to the VM initrd only, never to a distributed boot image.
#include <fcntl.h>
#include <stdio.h>
#include <sys/syscall.h>
#include <unistd.h>

int main(void) {
    const char *modules[] = {"/virtio_pci_legacy_dev.ko", "/virtio_pci_modern_dev.ko",
                             "/virtio_pci.ko", "/virtio_blk.ko"};
    for (unsigned i = 0; i < sizeof(modules) / sizeof(*modules); i++) {
        int fd = open(modules[i], O_RDONLY | O_CLOEXEC);
        if (fd < 0 || syscall(SYS_finit_module, fd, "", 0)) {
            perror(modules[i]);
            return 1;
        }
        close(fd);
        unlink(modules[i]);
    }
    // QEMU's GKI has no fbdev. Exercise the production DRM path with a
    // virtual KMS connector rather than letting gr_init fail without a screen.
    if (access("/vkms.ko", F_OK) == 0) {
        int fd = open("/vkms.ko", O_RDONLY | O_CLOEXEC);
        if (fd < 0 || syscall(SYS_finit_module, fd, "create_default_dev=1", 0)) {
            perror("vkms");
            return 1;
        }
        close(fd);
        unlink("/vkms.ko");
    }
    unlink("/load");
    execl("/init", "/init", NULL);
    perror("exec /init");
    return 1;
}
