#!/usr/bin/env python3
"""Exercise both A/B directions using signed scaled images and disposable GPTs."""
import argparse
import gzip
import lzma
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess as sp
import sys
import tempfile
import zipfile
import zlib

from qemu_boot import ROOT, QEMU, WS, disk, MIB
# Only the optional cross-project OTA test needs the ROM release tools.
sys.path.insert(0, str(Path(os.environ['Q20_RELEASE_TOOLS']).resolve()))
import ab_ota

SERVICE = '''
service ab-test /system/bin/sh /ab-test.sh
    disabled
    oneshot
    seclabel u:r:recovery:s0

on property:init.svc.recovery=running
    wait /system/bin/foxin 45
    start ab-test
'''
SCRIPT = '''
exec >/dev/console 2>&1
set -eu
export PATH=/system/bin
trap 'tail -100 /tmp/recovery.log; sync; reboot -p' EXIT
cd /dev/block/by-name
[ "$(readlink -f super)" = /dev/block/vda4 ]
[ "$(readlink -f para)" = /dev/block/vda1 ]
[ -p /system/bin/foxin ]
echo Q20_HAL=$(bootctl get-current-slot) VAB=$(getprop ro.virtual_ab.enabled)
[ "$(bootctl is-slot-marked-successful @INDEX@)" = 1 ]
[ "$(bootctl get-current-slot)" = @INDEX@ ]
[ "$(getprop ro.virtual_ab.enabled)" = true ]
sha256sum boot_@SOURCE@ vbmeta_@SOURCE@ vbmeta_system_@SOURCE@ vbmeta_vendor_@SOURCE@ > /tmp/original
dd if=super bs=4096 skip=@SOURCE_LP@ count=16 status=none | sha256sum > /tmp/source-lp.sha
sha256sum boot_@TARGET@
timeout 75 fox flash --no-reflash /test-ota.zip
sha256sum -c /expected
sha256sum -c /tmp/original
dd if=super bs=4096 skip=@SOURCE_LP@ count=16 status=none | sha256sum | cmp - /tmp/source-lp.sha
[ "$(bootctl is-slot-bootable @OTHER@)" = 1 ]
dd if=para bs=1 skip=2060 count=4 status=none | od -An -tx1
echo Q20_AB_PASS_@SOURCE@_@TARGET@
'''


def small_package(work, system):
    tools = ab_ota.load_tools(work)
    meta = ab_ota.metadata(tools, system)
    images = {}
    for index, name in enumerate(ab_ota.PARTITIONS):
        path = work/(name+'.img')
        images[name] = path
        size = index+1 if name in ab_ota.DYNAMIC else (32 if name == 'boot' else 8)
        with path.open('xb') as out:
            out.write(name.encode()*512)
            out.truncate(size*MIB)
    payload, props = ab_ota.generate(work, images, meta)
    ab_ota.verify(payload, props, images)
    ab_ota.package(tools, work, work/'test-ota.zip', meta, payload, props)
    return images


def run(work, args, source, images):
    index = 'ab'.index(source)
    target = 'ba'[index]
    control = bytearray(32)
    control[4:10] = b'BCAB\x01\x02'
    control[12+2*index] = 0xef
    control[14-2*index] = 0x0e
    struct.pack_into('<I', control, 28, zlib.crc32(control[:28]))
    Path('para').write_bytes(bytes(2048)+control)
    md = Path('md.img')
    with md.open('xb') as f:
        f.truncate(24*MIB)
    sp.run(['mke2fs', '-q', '-t', 'ext4', '-F', md], check=True)
    parts = [('para', 1, Path('para')), ('md_udc', 24, md), ('userdata', 128, None), ('super', 6144, None)]
    expected = []
    for name, path in images.items():
        if name in ab_ota.DYNAMIC:
            continue
        for slot in 'ab':
            parts.append((name+'_'+slot, path.stat().st_size//MIB, None))
        expected.append(f'{ab_ota.digest(path).hex()}  {name}_{target}\n')
    disk(parts)
    with open('disk.raw', 'r+b') as out:
        out.seek((1+sum(part[1] for part in parts[:3]))*MIB+4096)
        out.write(args.lp.read_bytes())
    extra = Path('extra')
    extra.mkdir()
    modules = QEMU/'goldfish_modules'
    shutil.copyfile(modules/'vkms.ko', extra/'vkms.ko')
    for mod in (QEMU/'patch/lib/modules').glob('virtio*.ko'):
        shutil.copyfile(mod, extra/mod.name)
    cc = shlex.split(os.getenv('CROSS_CC', 'aarch64-linux-gnu-gcc'))
    sp.run([*cc, '-static', '-Os', '-s', '-Wall', '-Werror', ROOT/'tests/virtio.c', '-o', extra/'load'], check=True)
    (extra/'expected').write_text(''.join(expected))
    shutil.copyfile(work/'test-ota.zip', extra/'test-ota.zip')
    script = SCRIPT.replace('@SOURCE@', source).replace('@TARGET@', target).replace('@INDEX@', str(index))
    script = script.replace('@OTHER@', str(1-index)).replace('@SOURCE_LP@', str(3+index*16))
    (extra/'ab-test.sh').write_text(script)
    (extra/'init.recovery.mt8788.rc').write_text(
        (ROOT/'device/huaruian/q20/recovery/root/init.recovery.mt6771.rc').read_text() + SERVICE)
    # VirtIO has no MTK UFS boot LUN ioctl. Use Android's reference Boot HAL
    # in the VM only, retaining OrangeFox and its actual update_engine_sideload.
    hal = extra/'system/lib64/hw/android.hardware.boot@1.0-impl-1.1-mtkimpl.so'
    hal.parent.mkdir(parents=True)
    shutil.copyfile(os.environ['HALVM'], hal)
    overlay = sp.check_output(['cpio', '-o', '--quiet', '-R', '0:0', '-H', 'newc'], cwd=extra,
                              input=''.join(str(p.relative_to(extra))+'\n' for p in extra.rglob('*') if p.is_file()).encode())
    with zipfile.ZipFile(args.payload) as bundle:
        recovery = lzma.decompress(bundle.read('recovery.cpio.xz'))
    Path('rd.gz').write_bytes(gzip.compress(recovery + overlay, compresslevel=1, mtime=0))
    cmd = ['qemu-system-aarch64', '-machine', 'virt,gic-version=3', '-cpu', 'max', '-accel', 'tcg,thread=multi',
           '-smp', '4', '-m', '2048', '-nographic', '-monitor', 'none', '-no-reboot', '-nic', 'none',
           '-kernel', QEMU/'Image.gz', '-initrd', 'rd.gz', '-append',
           'console=ttyAMA0 printk.devkmsg=on panic=1 rdinit=/load androidboot.hardware=mt8788 '
           f'androidboot.slot_suffix=_{source} androidboot.slot={source} androidboot.dynamic_partitions=true '
           'androidboot.verifiedbootstate=orange androidboot.boot_devices=4010000000.pcie,pci0000:00',
           '-drive', 'if=none,format=raw,id=q20,file=disk.raw', '-device', 'virtio-blk-pci,drive=q20,addr=0x2']
    log = args.out/f'{source}.log'
    with log.open('xb') as output:
        sp.run(cmd, stdout=output, stderr=sp.STDOUT, timeout=155, check=True)
    if f'Q20_AB_PASS_{source}_{target}' not in log.read_text(errors='replace'):
        raise SystemExit(f'Guest did not finish {source} -> {target}: {log}')
    with open('disk.raw', 'rb') as diskfile:
        diskfile.seek(MIB+2048)
        result = diskfile.read(32)
        if zlib.crc32(result[:28]) != int.from_bytes(result[28:], 'little') or not (
                (result[14-2*index] & 15) > (result[12+2*index] & 15) and result[12+2*index] & 128):
            raise SystemExit('Incorrect next slot or damaged fallback')
        super_start = (1+sum(part[1] for part in parts[:3]))*MIB
        diskfile.seek(super_start+12288+(1-index)*65536)
        table = diskfile.read(65536)
        header, = struct.unpack_from('<I', table, 8)
        po, np, ps, eo, _, es = struct.unpack_from('<6I', table, 80)
        checked = set()
        for i in range(np):
            raw, _, first, count, _ = struct.unpack_from('<36s4I', table, header+po+i*ps)
            name = raw.rstrip(b'\0').decode()
            if not name.endswith('_'+target):
                continue
            data = bytearray()
            for j in range(first, first+count):
                sectors, kind, start, dev = struct.unpack_from('<QIQI', table, header+eo+j*es)
                if kind or dev or sectors > 6144:
                    raise SystemExit('Unexpected test extent')
                diskfile.seek(super_start+start*512)
                data += diskfile.read(sectors*512)
            if data != images[name[:-2]].read_bytes():
                raise SystemExit(f'Unexpected {name} contents')
            checked.add(name[:-2])
        if checked != set(ab_ota.DYNAMIC):
            raise SystemExit('Missing target logical partitions')
    print(f'OrangeFox + update_engine: {source} -> {target} verified', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('payload', 'lp', 'system', 'out'):
        parser.add_argument(name, type=lambda s: Path(s).resolve())
    args = parser.parse_args()
    if not args.lp.is_file() or args.lp.stat().st_size != 98*4096:
        parser.error('expected Q20 LP metadata without the reserved block')
    args.out.mkdir()
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        work = Path(tmp)
        images = small_package(work, args.system)
        for source in 'ab':
            guest = work/source
            guest.mkdir()
            os.chdir(guest)
            run(work, args, source, images)
