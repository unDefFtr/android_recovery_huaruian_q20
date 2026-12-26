#!/usr/bin/env python3
"""Run one boot path under ARM64 TCG; no USB, host block devices or writable source disks."""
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
import zlib

ROOT = Path(__file__).resolve().parents[1]
TOP = Path(os.environ.get('FOX_TOP', ROOT / 'upstream/fox_16.0')).resolve()
WS = ROOT / 'inputs'
QEMU = WS / 'qemu-arm64'
KEY = TOP / 'external/avb/test/data/testkey_rsa2048.pem'
AVB = [sys.executable, TOP / 'external/avb/avbtool.py']
MIB = 1 << 20


def disk(parts):
    # All offsets in this synthetic GPT are in MiB. No physical partition table is used.
    offset, layout, images = 1, ['label: gpt'], []
    for name, size, path in parts:
        layout.append(f'start={offset*2048},size={size*2048},name="{name}"')
        if path:
            assert path.is_file() and path.stat().st_size <= size*MIB
            images.append((path, offset*MIB))
        offset += size
    with open('disk.raw', 'xb') as out:
        out.truncate((offset+1)*MIB)
    sp.run(['sfdisk', '--no-reread', '--no-tell-kernel', 'disk.raw'], check=True,
           input='\n'.join(layout)+'\n', text=True, stdout=sp.DEVNULL)
    with open('disk.raw', 'r+b') as out:
        for path, start in images:
            out.seek(start)
            with path.open('rb') as src:
                shutil.copyfileobj(src, out, 4*MIB)


def normal_parts(stock, suffix, boot):
    # A temporary test trust chain, never written to the Q20. Preserve the signed
    # child vbmetas and actual partition contents; sign only the VM root with the test key.
    boot_link = Path('boot.img')
    boot_link.symlink_to(boot)
    parts = []
    chains = []
    for name, location in [('boot', 3), ('vbmeta_system', 2), ('vbmeta_vendor', 4)]:
        file = Path(name+'.img')
        if name != 'boot':
            file.symlink_to(WS / f'stock-{name}_a.img' if stock else QEMU / 'inputs' / file)
            parts.append((name+suffix, 12, file))
        data = file.read_bytes()
        off = struct.unpack_from('>Q', data, len(data)-44)[0] if name == 'boot' else 0
        assert data[off:off+4] == b'AVB0'
        start = off + 256 + struct.unpack_from('>Q', data, off+12)[0]
        pos, length = struct.unpack_from('>QQ', data, off+64)
        Path(name+'.pub').write_bytes(data[start+pos:start+pos+length])
        chains.extend(['--chain_partition', f'{name}:{location}:{name}.pub'])
    sp.run([*AVB, 'make_vbmeta_image', '--algorithm', 'SHA256_RSA2048', '--key', KEY,
            *chains, '--output', 'vbmeta.img'], check=True)
    digest = sp.check_output([*AVB, 'calculate_vbmeta_digest', '--image', 'vbmeta.img'], text=True).strip()
    total = 0
    for name in ('boot', 'vbmeta', 'vbmeta_system', 'vbmeta_vendor'):
        data = Path(name+'.img').read_bytes()
        off = struct.unpack_from('>Q', data, len(data)-44)[0] if name == 'boot' else 0
        total += 256 + sum(struct.unpack_from('>QQ', data, off+12))
    super_image = WS / 'stock-super.img' if stock else QEMU / 'super.raw'
    parts.extend([('vbmeta'+suffix, 1, Path('vbmeta.img')), ('para', 1, None),
                  ('md_udc', 32, QEMU / 'inputs/md_udc.img'), ('userdata', 128, None),
                  ('super', super_image.stat().st_size//MIB, super_image)])
    return parts, f'androidboot.vbmeta.size={total} androidboot.vbmeta.digest={digest}'


def run(image, rom, mode, log):
    stock = rom == 'stock'
    suffix = '_a' if stock else '_b'
    data = image.read_bytes()
    ksize, _, rsize = struct.unpack_from('<III', data, 8)
    start = 2048 + ((ksize+2047)//2048)*2048
    ramdisk = data[start:start+rsize]
    parts = [('boot'+suffix, 32, image)]
    cmdline = ('console=ttyAMA0 earlycon=pl011,0x09000000 printk.devkmsg=on loglevel=8 '
               'ignore_loglevel panic=1 rdinit=/load androidboot.hardware=mt6771 '
               f'androidboot.slot_suffix={suffix} androidboot.slot={suffix[1]} ')
    android = mode in ('normal', 'legacy')
    if android:
        extra, args = normal_parts(stock, suffix, image)
        parts.extend(extra)
        cmdline += ('androidboot.force_normal_boot=1 androidboot.fstab_suffix=q20virt '
                    'androidboot.verifiedbootstate=green androidboot.vbmeta.device_state=locked '
                    'androidboot.veritymode=enforcing androidboot.vbmeta.hash_alg=sha256 '+args)
        # VirtIO has no MTK platform/bootdevice. Override only this physical path in the VM.
        first = zlib.decompress(ramdisk, 31)
        if mode == 'legacy':
            first = lzma.decompress(sp.check_output(['cpio','-i','--quiet','--to-stdout',
                                                     'recovery.cpio.xz'], input=first))
        fstab = sp.check_output(['cpio','-i','--quiet','--to-stdout','first_stage_ramdisk/fstab.mt6771'], input=first)
        assert b'first_stage_mount' in fstab
        virt = Path('extra/first_stage_ramdisk/fstab.q20virt')
        virt.parent.mkdir(parents=True)
        virt.write_bytes(fstab.replace(b'/dev/block/platform/bootdevice/by-name/', b'/dev/block/by-name/'))
    elif mode == 'recovery':
        super_image = WS / 'stock-super.img' if stock else QEMU / 'super.raw'
        parts.extend([('super', super_image.stat().st_size//MIB, super_image),
                      ('md_udc', 32, QEMU/'inputs/md_udc.img'), ('para', 1, None)])
    elif mode == 'damaged':
        parts.extend([('super', 64, None), ('userdata', 16, None), ('md_udc', 16, None),
                      ('metadata', 16, None), ('para', 1, None)])
    cmdline += ' androidboot.boot_devices=' + ('4010000000.pcie,pci0000:00' if stock or not android else 'any')
    disk(parts)
    extra = Path('extra')
    extra.mkdir(exist_ok=True)
    if not android:
        modules = QEMU/'goldfish_modules'
        shutil.copyfile(modules/'vkms.ko', extra/'vkms.ko')
        cmdline += ' drm.debug=0x4'
    for mod in (QEMU / 'patch/lib/modules').glob('virtio*.ko'):
        shutil.copyfile(mod, extra/mod.name)
    compiler = shlex.split(os.getenv('CROSS_CC', 'aarch64-linux-gnu-gcc'))
    sp.run([*compiler, '-static','-Os','-s','-Wall','-Werror',ROOT/'tests/virtio.c','-o',extra/'load'],check=True)
    files = [str(p.relative_to(extra)) for p in extra.rglob('*')]
    overlay = sp.check_output(['cpio','-o','--quiet','-R','0:0','-H','newc'], cwd=extra,
                              input=('\n'.join(files)+'\n').encode())
    Path('ramdisk.gz').write_bytes(ramdisk + gzip.compress(overlay,mtime=0))
    cmd = ['qemu-system-aarch64','-machine','virt,gic-version=3','-cpu','max','-accel','tcg,thread=multi',
           '-smp','4','-m','3072','-nographic','-monitor','none','-no-reboot','-nic','none',
           '-kernel',QEMU/'Image.gz','-initrd','ramdisk.gz','-append',cmdline,
           '-drive','if=none,format=raw,id=q20,file=disk.raw,snapshot=on','-device','virtio-blk-pci,drive=q20,addr=0x2']
    with log.open('wb') as output:
        try:
            sp.run(cmd, stdout=output, stderr=sp.STDOUT, timeout=68 if android else 56)
        except sp.TimeoutExpired:
            pass  # Android doesn't exit on success. Require real milestones from this run below.
    text = log.read_text(errors='replace')
    milestones = ['init first stage started!']
    if mode == 'legacy':
        milestones += ["Switching root to '/system'", "Unable to move mount at '/second_stage_resources'"]
    elif mode == 'normal':
        milestones += ["Switching root to '/system'", 'init second stage started!',
                       "Service 'apexd-bootstrap'", 'processing action (late-init)']
    else:
        milestones += ['Initialized vkms', 'First stage mount skipped (recovery mode)',
                       'init second stage started!', "started service 'recovery' has pid", 'drm_mode_addfb2']
        if any(x in text for x in ("Service 'recovery' (pid", 'Kernel panic', 'reboot: Restarting')):
            raise SystemExit(f'{log}: recovery did not stay running')
    missing = [m for m in milestones if m not in text]
    if missing:
        raise SystemExit(f'{log}: did not reach {missing}')
    print(rom, mode, 'milestones reached:', ', '.join(milestones), log)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('rom', choices=['stock','alternate'])
    parser.add_argument('mode', choices=['normal','legacy','recovery','missing','damaged'])
    parser.add_argument('log', type=Path)
    args = parser.parse_args()
    image, log = args.image.resolve(), args.log.resolve()
    if not image.is_file() or image.stat().st_size != 32*MIB or log.exists():
        parser.error('use a 32 MiB regular boot file and a fresh log path')
    with tempfile.TemporaryDirectory(dir=log.parent) as tmp:
        os.chdir(tmp)
        run(image,args.rom,args.mode,log)
