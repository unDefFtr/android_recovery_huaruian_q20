#!/usr/bin/env python3
"""Boot OrangeFox in disposable ARM64 QEMU and capture the OTA confirmation UI."""
import argparse
import base64
import json
import gzip
import lzma
import os
from pathlib import Path
import shlex
import shutil
import subprocess as sp
import tempfile
import zipfile

from PIL import Image
from qemu_boot import ROOT, QEMU, WS, disk

SERVICE = '''
service keep-ui-test /system/bin/sh /keep-ui-test.sh
    disabled
    oneshot
    seclabel u:r:recovery:s0

on property:init.svc.recovery=running
    wait /system/bin/foxin 45
    start keep-ui-test
'''

# Inline screencap uses the GUI control channel. A file-based screenshot
# would show the RPC progress screen instead of the current page.
SCRIPT = r'''#!/system/bin/sh
exec >/dev/console 2>&1
set -eu
export PATH=/system/bin:/system/xbin:/sbin
trap 'echo KEEP_UI_GUEST_END; tail -60 /tmp/recovery.log; sync; reboot -p' EXIT
mkdir /tmp/choose
cp /ota.zip /tmp/choose/OTA.zip
cp /ordinary.zip /tmp/choose/Z.zip
test -x /q20-install/install
echo 0 0 0 0 > /proc/sys/kernel/printk
fox internal set fm_auto_open 1
fox internal set tw_file_location1 /tmp/choose
capture() {
    echo '{"v":1,"op":"screencap","args":{"base64":true}}' > /system/bin/foxin
    cat /system/bin/foxout
}
tap() {
    fox fifo send input tap "$1" "$2"
    sleep 2
}
# Let recovery enumerate its virtual input device before the first tap.
fox fifo send input up
sleep 2
capture
tap 300 243
capture
tap 78 461
capture
[ "$(timeout 12 fox internal get q20_keep_ota)" = 1 ]
sleep 1
# Adding another ZIP invalidates the previous single-OTA consent.
tap 720 593
tap 301 350
capture
# Remove the last ZIP: the choice must reappear, still unchecked.
tap 240 592
tap 721 708
capture
fox fifo send input key back
sleep 2
tap 302 314
capture
[ "$(timeout 12 fox internal get q20_offer_keep)" = 0 ]
echo KEEP_UI_GUEST_CAPTURED
'''


def run(installer: Path, ota: Path, output: Path):
    output.mkdir(parents=True, exist_ok=True)
    # Tiny, disposable GPT. The VM has no host block-device passthrough.
    disk([('para', 1, None), ('userdata', 128, None), ('metadata', 24, None),
          ('super', 6144, None), ('boot_a', 32, None), ('boot_b', 32, None),
          ('vbmeta_a', 8, None), ('vbmeta_b', 8, None)])
    extra = Path('extra')
    extra.mkdir()
    modules = QEMU/'goldfish_modules'
    shutil.copyfile(modules/'vkms.ko', extra/'vkms.ko')
    for mod in (QEMU/'patch/lib/modules').glob('virtio*.ko'):
        shutil.copyfile(mod, extra/mod.name)
    cc = shlex.split(os.getenv('CROSS_CC', 'aarch64-linux-gnu-gcc'))
    sp.run([*cc, '-static', '-Os', '-s', '-Wall', '-Werror', ROOT/'tests/virtio.c', '-o', extra/'load'], check=True)
    shutil.copyfile(ota, extra/'ota.zip')
    with zipfile.ZipFile(extra/'ordinary.zip', 'w') as ordinary:
        ordinary.writestr('notes.txt', 'Not a system update')
    (extra/'keep-ui-test.sh').write_text(SCRIPT)
    (extra/'init.recovery.mt8788.rc').write_text(
        (ROOT/'device/huaruian/q20/recovery/root/init.recovery.mt6771.rc').read_text() + SERVICE)
    hal = extra/'system/lib64/hw/android.hardware.boot@1.0-impl-1.1-mtkimpl.so'
    hal.parent.mkdir(parents=True)
    shutil.copyfile(os.environ['HALVM'], hal)
    # The installer payload has q20/* at its root; expose it under the path
    # expected by q20/install while still booting recovery.cpio.xz directly.
    (extra/'q20-install').mkdir()
    with zipfile.ZipFile(installer) as bundle:
        recovery = lzma.decompress(bundle.read('q20/recovery.cpio.xz'))
        for member in bundle.namelist():
            if member.startswith('q20/') and not member.endswith('/'):
                dest = extra/'q20-install'/member.removeprefix('q20/')
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(bundle.read(member))
    (extra/'q20-install/install').chmod(0o755)
    overlay = sp.check_output(['cpio', '-o', '--quiet', '-R', '0:0', '-H', 'newc'], cwd=extra,
                              input=('q20-install\n' + ''.join(str(p.relative_to(extra))+'\n'
                                     for p in extra.rglob('*') if p.is_file())).encode())
    Path('rd.gz').write_bytes(gzip.compress(recovery + overlay, compresslevel=1, mtime=0))
    cmd = ['qemu-system-aarch64', '-machine', 'virt,gic-version=3', '-cpu', 'max', '-accel', 'tcg,thread=multi',
           '-smp', '4', '-m', '2048', '-nographic', '-monitor', 'none', '-no-reboot', '-nic', 'none',
           '-kernel', QEMU/'Image.gz', '-initrd', 'rd.gz', '-append',
           'console=ttyAMA0 printk.devkmsg=on panic=1 rdinit=/load androidboot.hardware=mt8788 '
           'androidboot.slot_suffix=_a androidboot.slot=a androidboot.dynamic_partitions=true '
           'androidboot.verifiedbootstate=orange androidboot.boot_devices=4010000000.pcie,pci0000:00',
           '-drive', 'if=none,format=raw,id=q20,file=disk.raw,snapshot=on', '-device', 'virtio-blk-pci,drive=q20,addr=0x2']
    with (output/'guest.log').open('wb') as log:
        sp.run(cmd, stdout=log, stderr=sp.STDOUT, timeout=160, check=True)
    text = (output/'guest.log').read_text(errors='replace')
    names = ('files', 'initial', 'retain', 'queue', 'removed', 'ordinary')
    frames = [json.loads(line)['value']['base64'] for line in text.splitlines()
              if line.startswith('{') and '"screencap"' in line and '"base64"' in line]
    for name, encoded in zip(names, frames):
        (output/f'{name}.png').write_bytes(base64.b64decode(encoded, validate=True))
    if len(frames) != len(names) or 'KEEP_UI_GUEST_CAPTURED' not in text:
        raise SystemExit(f'Guest UI check failed: {output / "guest.log"}')
    # Compare only the controls, not the clock or the file name. VKMS runs at
    # 1024x768. A second ZIP must remove the row and returning must reset it.
    def crop(name, rect):
        with Image.open(output/f'{name}.png') as image:
            return image.crop(rect).tobytes()
    box = (67, 450, 90, 473)
    label = (208, 450, 432, 475)
    if (crop('initial', box) == crop('retain', box) or
            crop('initial', label) != crop('retain', label) or
            crop('initial', label) == crop('ordinary', label) or
            crop('queue', label) != crop('ordinary', label) or
            crop('removed', label) != crop('initial', label) or
            crop('removed', box) != crop('initial', box)):
        raise SystemExit(f'Unexpected visible OTA checkbox state: {output}')
    print(f'OrangeFox GUI screenshots saved in {output}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('installer', type=Path)
    parser.add_argument('ota', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    for path in (args.installer, args.ota):
        if not path.is_file():
            parser.error(f'not a file: {path}')
    installer, ota, output = (args.installer.resolve(), args.ota.resolve(), args.output.resolve())
    with tempfile.TemporaryDirectory(prefix='keep-ui-', dir=output.parent) as temp:
        os.chdir(temp)
        run(installer, ota, output)
