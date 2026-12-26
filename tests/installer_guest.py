#!/usr/bin/env python3
"""Exercise the arm64 installer patch operation in an isolated QEMU TCG guest."""
import argparse
import gzip
import os
from pathlib import Path
import shlex
import shutil
import sys
import subprocess as sp
import tempfile

REPO = Path(__file__).resolve().parents[1]
INPUTS = REPO / 'inputs'
QEMU_TREE = INPUTS / 'qemu-arm64'
MIB = 1 << 20


def run(root, out, current=None):
    root = root.resolve()
    out.mkdir(parents=True, exist_ok=False)
    qemu = Path(os.environ.get('QEMU', 'qemu-system-aarch64'))
    kernel = QEMU_TREE / 'Image.gz'
    modules = QEMU_TREE / 'patch/lib/modules'
    cc = shlex.split(os.environ.get('CROSS_CC', 'aarch64-linux-gnu-gcc'))
    cases = {'stock': INPUTS / 'stock-boot_a.img', 'alternate': QEMU_TREE / 'inputs/boot.img'}
    if current:
        cases['current'] = current.resolve()
    v0 = INPUTS / 'legacy/boot-v0.img'

    with tempfile.TemporaryDirectory(prefix='installer-guest-') as td:
        work = Path(td)
        initrd = work / 'initrd'
        for name in ('system', 'q20-install'):
            shutil.copytree(root/name, initrd/name, symlinks=True)
        # This guest replaces PID 1, so reproduce the installer's loader step:
        # mkbootfs normalizes non-system executables in the outer archive to 0644.
        (initrd / 'q20-install/install').chmod(0o755)
        for name in ('dev', 'proc', 'sys'):
            (initrd/name).mkdir()
        inputs = work / 'inputs'
        inputs.mkdir()
        for name, path in {**cases, 'v0': v0}.items():
            if not path.is_file():
                raise SystemExit(f'missing input fixture: {path}')
            shutil.copyfile(path, inputs/f'{name}.img')
        for mod in modules.glob('virtio*.ko'):
            shutil.copy2(mod, initrd / mod.name)
        sp.run([*cc, '-static', '-Os', '-s', '-Wall', '-Werror', REPO / 'tests/installer_guest.c', '-o', initrd / 'init'], check=True)
        entries = [str(p.relative_to(initrd)) for p in initrd.rglob('*')]
        archive = sp.check_output(['cpio', '-o', '--quiet', '-R', '0:0', '-H', 'newc'], cwd=initrd,
                                  input=('\n'.join(entries) + '\n').encode())
        ramdisk = work / 'ramdisk.gz'
        ramdisk.write_bytes(gzip.compress(archive, compresslevel=1, mtime=0))
        scratch = work / 'scratch.ext4'
        with scratch.open('wb') as image:
            image.truncate(384 * MIB)
        sp.run(['mke2fs', '-t', 'ext4', '-q', '-F', '-d', inputs, scratch], check=True)
        log = out / 'qemu.log'
        command = [str(qemu), '-machine', 'virt,gic-version=3', '-cpu', 'max', '-accel', 'tcg,thread=multi',
                   '-smp', '2', '-m', '2048', '-nographic', '-monitor', 'none', '-no-reboot', '-nic', 'none',
                   '-kernel', str(kernel), '-initrd', str(ramdisk), '-append', 'console=ttyAMA0 rdinit=/init panic=1',
                   '-drive', f'if=none,format=raw,id=scratch,file={scratch}', '-device', 'virtio-blk-pci,drive=scratch']
        with log.open('wb') as stream:
            try:
                result = sp.run(command, stdout=stream, stderr=sp.STDOUT, timeout=180)
            except sp.TimeoutExpired:
                raise SystemExit(f'QEMU guest did not power off; see {log}')
        text = log.read_text(errors='replace')
        if result.returncode:
            raise SystemExit(f'QEMU guest failed ({result.returncode}); see {log}')
        if 'INSTALLER_GUEST_PASS' not in text or text.count('PATCH_OK:') != len(cases):
            raise SystemExit(f'guest did not report success; see {log}')
        # Recover outputs only from the disposable virtio scratch disk.
        for name in cases:
            destination = out / f'{name}.patched.img'
            sp.run(['debugfs', '-R', f'dump /{name}.patched.img {destination}', str(scratch)],
                   check=True, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        # Reuse the existing image-level contract and test-key AVB verifier.
        from patch_matrix import validate
        for name, source in cases.items():
            image_dir = out / name
            image_dir.mkdir()
            image = image_dir / 'boot.img'
            shutil.move(out / f'{name}.patched.img', image)
            validate(source, image, REPO/'out/OrangeFox-q20-Installer.zip', 'q20/')
        print(f'arm64 installer guest passed: {out}')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', required=True, type=Path, help='extracted installer image root')
    p.add_argument('--out', required=True, type=Path)
    p.add_argument('--current', type=Path)
    args = p.parse_args()
    if not (args.root / 'system/bin/linker64').is_file() or not (args.root / 'q20-install/install').is_file():
        p.error('--root must contain system/bin/linker64 and q20-install/install')
    run(args.root, args.out.resolve(), args.current)


if __name__ == '__main__':
    main()
