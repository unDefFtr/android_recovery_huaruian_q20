#!/usr/bin/env python3
"""Exercise OrangeFox Format_Data on a throwaway VirtIO disk, never on USB."""
import argparse
import gzip
import lzma
import os
from pathlib import Path
import shlex
import shutil
import subprocess as sp
import tempfile
import zipfile

from qemu_boot import ROOT, QEMU, WS, disk, MIB

# Only init inside this guest sees the test service. Wait for the GUI command
# FIFO, not just the start of the recovery process.
SERVICE = '''
service format-test /system/bin/sh /format-test.sh
    disabled
    oneshot
    seclabel u:r:recovery:s0

on property:init.svc.recovery=running
    wait /system/bin/foxin 40
    start format-test
'''
SCRIPT = '''
exec >/dev/console 2>&1
set -eu
export PATH=/system/bin
trap 'tail -65 /tmp/recovery.log; sync; reboot -p' EXIT
cd /dev/block/by-name
[ "$(readlink -f userdata)" = /dev/block/vda3 ]
[ "$(readlink -f md_udc)" = /dev/block/vda2 ]
[ "$(getprop fstab.additional)" = 0 ]
[ -p /system/bin/foxin ]
sha256sum md_udc metadata > /tmp/preserved
if tune2fs -l userdata >/dev/null 2>&1; then exit 1; fi
timeout 30 fox format_data --yes
sync
tune2fs -l userdata | grep 'Filesystem magic number:.*0xEF53'
sha256sum -c /tmp/preserved
echo Q20_FORMAT_DATA_PASS
'''


def run(super_image, log):
    meta = Path('md.img')
    with meta.open('xb') as stream:
        stream.truncate(24*MIB)
    sp.run(['mke2fs', '-t', 'ext4', '-q', '-F', '-L', 'preserve', meta], check=True)
    disk([('para', 1, None), ('md_udc', 24, meta), ('userdata', 256, None),
          ('metadata', 24, meta), ('super', 6144, None)])
    # Copy only LP metadata and D12 vendor_b. The vendor fstab includes the
    # real keydirectory that must not replace the recovery's wipe policy.
    with super_image.open('rb') as src, open('disk.raw', 'r+b') as dst:
        for start, length in ((0, 1), (5513, 432)):
            src.seek(start*MIB)
            dst.seek((306+start)*MIB)
            for _ in range(length):
                data = src.read(MIB)
                if len(data) != MIB:
                    raise ValueError('Truncated D12 test super')
                dst.write(data)
    extra = Path('extra')
    extra.mkdir()
    modules = QEMU/'goldfish_modules'
    shutil.copyfile(modules/'vkms.ko', extra/'vkms.ko')
    for mod in (QEMU/'patch/lib/modules').glob('virtio*.ko'):
        shutil.copyfile(mod, extra/mod.name)
    cc = shlex.split(os.getenv('CROSS_CC', 'aarch64-linux-gnu-gcc'))
    sp.run([*cc, '-static', '-Os', '-s', '-Wall', '-Werror', ROOT/'tests/virtio.c', '-o', extra/'load'], check=True)
    (extra/'format-test.sh').write_text(SCRIPT)
    (extra/'init.recovery.mt6771.rc').write_text(
        (ROOT/'device/huaruian/q20/recovery/root/init.recovery.mt6771.rc').read_text() + SERVICE)
    overlay = sp.check_output(['cpio', '-o', '--quiet', '-R', '0:0', '-H', 'newc'], cwd=extra,
                              input=''.join(p.name+'\n' for p in extra.iterdir()).encode())
    with zipfile.ZipFile(ROOT/'out/OrangeFox-q20-Installer.zip') as bundle:
        recovery = lzma.decompress(bundle.read('q20/recovery.cpio.xz'))
    Path('ramdisk.gz').write_bytes(gzip.compress(recovery + overlay, compresslevel=1, mtime=0))
    cmd = ['qemu-system-aarch64', '-machine', 'virt,gic-version=3', '-cpu', 'max', '-accel', 'tcg,thread=multi',
           '-smp', '4', '-m', '2048', '-nographic', '-monitor', 'none', '-no-reboot', '-nic', 'none',
           '-kernel', QEMU/'Image.gz', '-initrd', 'ramdisk.gz', '-append',
           'console=ttyAMA0 printk.devkmsg=on panic=1 rdinit=/load androidboot.hardware=mt6771 '
           'androidboot.slot_suffix=_b androidboot.slot=b androidboot.boot_devices=4010000000.pcie,pci0000:00',
           '-drive', 'if=none,format=raw,id=q20,file=disk.raw,snapshot=on', '-device', 'virtio-blk-pci,drive=q20,addr=0x2']
    with log.open('xb') as output:
        sp.run(cmd, stdout=output, stderr=sp.STDOUT, timeout=105, check=True)
    text = log.read_text(errors='replace')
    if 'Q20_FORMAT_DATA_PASS' not in text or 'mke2fs command:' not in text:
        raise SystemExit(f'Format Data regression: see {log}')
    print('Guest created userdata ext4; both metadata partitions byte-identical')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('super_image', type=Path, help='offline Q20 dynamic partition test image')
    parser.add_argument('log', type=Path)
    args = parser.parse_args()
    image, log = args.super_image.resolve(), args.log.resolve()
    if not image.is_file() or image.stat().st_size != 6144*MIB:
        parser.error('expected D12 regular test image')
    with tempfile.TemporaryDirectory(dir=log.parent) as tmp:
        os.chdir(tmp)
        run(image, log)
