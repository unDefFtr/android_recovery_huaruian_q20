#!/usr/bin/env python3
"""Exercise the shipped CLI against immutable local Q20 boot fixtures, without a device."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import struct
import subprocess as sp
import sys
import zipfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
TOP = Path(os.environ.get('FOX_TOP', ROOT / 'upstream/fox_16.0')).resolve()
PC = ROOT / 'out/OrangeFox-q20'
KEY = TOP / 'external/avb/test/data/testkey_rsa2048.pem'
PAYLOAD = PC / 'payload.zip'
QEMU = ROOT / 'inputs/qemu-arm64'


def check(ok, msg):
    if not ok:
        raise AssertionError(msg)


def patch(src, dest, fail=False, payload=PAYLOAD):
    before = dest.read_bytes() if dest.exists() else None
    result = sp.run([sys.executable, PC/'patch_boot.py', '--boot', src, '--payload', payload,
                     '--output', dest, '--key', KEY], stdout=sp.PIPE, stderr=sp.STDOUT, text=True)
    if fail:
        check(result.returncode != 0 and 'Traceback' not in result.stdout, result.stdout)
        check((dest.read_bytes() if dest.exists() else None) == before, 'clobbered destination')
        print('REJECT', src.name, result.stdout.strip().splitlines()[-1][:145])
    else:
        check(result.returncode == 0, result.stdout)
        print('PATCH', dest, hashlib.sha256(dest.read_bytes()).hexdigest())


def components(data):
    ksize, _, rsize = struct.unpack_from('<III', data, 8)
    off = 2048 + (ksize + 2047)//2048*2048
    dtoff = off + (rsize + 2047)//2048*2048
    return data[2048:off], data[off:off+rsize], data[dtoff:dtoff+struct.unpack_from('<I',data,1648)[0]]


def metadata(path):
    out = sp.check_output([sys.executable, PC/'avbtool.py', 'info_image', '--image', path], text=True)
    return [s.strip() for s in out.splitlines() if s.strip().startswith(
        ('Rollback Index', 'Flags:', 'Prop:', 'Algorithm:', 'Hash Algorithm:', 'Partition Name:'))]


def validate(src, new, bundle_path=PAYLOAD, prefix=''):
    a, b = src.read_bytes(), new.read_bytes()
    check(len(a) == len(b) == 32<<20, 'wrong partition length')
    check(a[:16]+a[20:576]+a[608:2048] == b[:16]+b[20:576]+b[608:2048], 'header change')
    check(metadata(src) == metadata(new), 'AVB metadata change')
    k, r, d = components(a)
    k2, r2, d2 = components(b)
    check(k2 == k and d2 == d and r2.startswith(r), 'kernel, DT table or native ramdisk changed')
    check(len(r2) <= 15 << 20, 'ramdisk exceeds LK budget')
    sha = hashlib.sha1()
    for part in [k[:struct.unpack_from('<I',a,8)[0]], r2, b'', b'', d]:
        sha.update(part)
        sha.update(struct.pack('<I',len(part)))
    check(sha.digest() == b[576:596], 'invalid boot header id')
    overlay = gzip.decompress(r2[len(r):]); original = zlib.decompress(r,31)
    def get(cpio, name):
        return sp.check_output(['cpio','--quiet','-i','--to-stdout',name], input=cpio)
    saved = get(overlay,'.q20-init')
    # GNU cpio omits symlink contents with --to-stdout. Compare the actual link targets instead.
    if saved:
        check(saved == get(original,'init'), 'native init ELF changed')
    else:
        for data,name in [(original,'init'),(overlay,'.q20-init')]:
            line = sp.check_output(['cpio','--quiet','-itv',name],input=data)
            check(line.rstrip().endswith(b' -> /system/bin/init'), 'native init link changed')
    offset,size,digest = struct.unpack('<II32s',get(overlay,'.q20-fox'))
    with zipfile.ZipFile(bundle_path) as bundle:
        check(bundle.read(prefix+'init') == get(overlay,'init'), 'selector mismatch')
        check(bundle.read(prefix+'recovery.cpio.xz') == b[offset:offset+size], 'recovery payload mismatch')
    check(hashlib.sha256(b[offset:offset+size]).digest() == digest, 'loader digest mismatch')
    check(offset+size <= struct.unpack_from('>Q', b, len(b)-52)[0], 'payload outside signed image')
    check(new.name == 'boot.img', 'avbtool requires partition filename')
    sp.run([sys.executable,PC/'avbtool.py','verify_image','--image',new,'--key',KEY],check=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('output',type=Path)
    p.add_argument('--current',type=Path,help='optional pre-install dump of the currently installed ROM')
    args = p.parse_args()
    out = args.output.resolve()
    out.mkdir(exist_ok=False)
    cases = {'stock':ROOT/'inputs/stock-boot_a.img','stock_b':ROOT/'inputs/stock-boot_b.img',
             'alternate':QEMU/'inputs/boot.img'}
    if args.current:
        cases['current'] = args.current
    for name, src in cases.items():
        original = src.read_bytes()
        target = out/name/'boot.img'
        target.parent.mkdir()
        patch(src,target)
        validate(src,target)
        check(src.read_bytes() == original, 'input no longer usable as rollback')
    boot = out/'stock/boot.img'
    patch(boot, out/'twice.img', True)
    patch(cases['stock'], boot, True)
    patch(ROOT/'inputs/legacy/boot-v0.img', out/'v0.img', True)
    data = bytearray(boot.read_bytes());data[4096] ^= 1
    bad = out/'tampered.img';bad.write_bytes(data)
    patch(bad,out/'tampered-output.img',True)
    bad.unlink()
    badzip = out/'broken.zip'
    with zipfile.ZipFile(PAYLOAD) as z, zipfile.ZipFile(badzip,'w') as broken:
        broken.writestr('init',z.read('init'))
        broken.writestr('recovery.cpio.xz',z.read('recovery.cpio.xz')[:-24])
    patch(cases['stock'],out/'corrupt-payload.img',True,badzip)
    badzip.unlink()


if __name__ == '__main__':
    main()
