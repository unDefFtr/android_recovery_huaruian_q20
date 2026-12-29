#!/usr/bin/env python3
"""Install OrangeFox in a copy of a signed Q20 boot-v2 partition. No device I/O."""
import argparse
import gzip
import hashlib
import importlib.util
import lzma
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib

PAGE = 2048
SIZE = 32 << 20
AVB_RESERVE = 69632
RAMDISK_LIMIT = 15 << 20
CPIO_LIMIT = 80 << 20
PAYLOAD = 'recovery.cpio.xz'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def align(n, unit=PAGE):
    return (n + unit - 1) // unit * unit


def newc(blob):
    """Parse one archive, never extracting untrusted filenames onto the host."""
    pos = 0
    while True:
        require(blob[pos:pos+6] == b'070701', 'Expected a single newc ramdisk')
        fields = [int(blob[j:j+8], 16) for j in range(pos+6, pos+110, 8)]
        require(all(0 <= x <= 0xffffffff for x in fields), 'Bad newc field')
        _, mode, uid, gid, links, mtime, size, _, _, _, _, namesize, _ = fields
        start = pos + 110
        end = start + namesize
        require(1 < namesize <= 4096 and blob[end-1:end] == b'\0', 'Bad newc filename')
        name = blob[start:end-1].decode()
        start = align(end, 4)
        pos = align(start + size, 4)
        require(pos <= len(blob), 'Truncated newc entry')
        if name == 'TRAILER!!!':
            require(size == 0 and not any(blob[pos:]), 'Unexpected extra ramdisk data')
            return
        require(not name.startswith('/') and '\0' not in name and
                not set(name.split('/')) & {'', '.', '..'}, 'Noncanonical ramdisk path')
        yield name, (mode, uid, gid, links, mtime), memoryview(blob)[start:start+size]


def record(name, mode, data=b'', uid=0, gid=0, mtime=0):
    path = name.encode() + b'\0'
    fields = (1, mode, uid, gid, 1, mtime, len(data), 0, 0, 0, 0, len(path), 0)
    header = b'070701' + b''.join(f'{v:08x}'.encode() for v in fields) + path
    return header.ljust(align(len(header), 4), b'\0') + data + b'\0' * (-len(data) % 4)


def arm64(data, static=False):
    require(len(data) >= 64 and data[:6] == b'\x7fELF\x02\x01' and
            struct.unpack_from('<H', data, 18)[0] == 183, 'Expected ARM64 ELF')
    off = struct.unpack_from('<Q', data, 32)[0]
    stride, count = struct.unpack_from('<HH', data, 54)
    require(stride == 56 and off + stride * count <= len(data), 'Bad ELF program headers')
    types = {struct.unpack_from('<I', data, off+i*stride)[0] for i in range(count)}
    require(1 in types and not (static and 3 in types), 'Unsupported ELF interpreter or segments')


def saved_init(compressed):
    decoder = zlib.decompressobj(31)
    raw = decoder.decompress(compressed, CPIO_LIMIT + 1)
    require(decoder.eof and not decoder.unused_data and len(raw) <= CPIO_LIMIT,
            'Expected a single bounded gzip member; already patched or unsupported boot')
    reserved = {'.q20-init', '.q20-fox', 'q20-recovery-root', PAYLOAD, '.backup',
                '.magisk', 'magisk', 'init.magisk.rc', 'overlay.d', 'twres'}
    dirs = {'dev', 'proc', 'sys'}
    init = target = None
    for name, meta, data in newc(raw):
        require(name.split('/', 1)[0] not in reserved, f'Conflicting ramdisk entry: {name}')
        if name in ('dev', 'proc', 'sys'):
            require(meta[0] & 0o170000 == 0o040000, f'Not a directory: {name}')
            dirs.discard(name)
        elif name == 'init':
            require(init is None and meta[3] == 1, 'Duplicate or hardlinked init')
            init = meta, data
        elif name == 'system/bin/init':
            require(target is None, 'Duplicate system init')
            target = meta, data
    require(not dirs and init, 'Missing init or dev/proc/sys directories')
    (mode, uid, gid, _, mtime), data = init
    if mode & 0o170000 == 0o120000:
        require(data == b'/system/bin/init' and target and target[0][0] & 0o111,
                'Unsupported or dangling init symlink')
        arm64(target[1])
    else:
        require(mode & 0o170000 == 0o100000 and mode & 0o111, 'Expected executable init')
        arm64(data, static=True)
    return record('.q20-init', mode, bytes(data), uid, gid, mtime)


def load_payload(path):
    with zipfile.ZipFile(path) as bundle:
        require(sorted(bundle.namelist()) == ['init', PAYLOAD], 'Unexpected payload ZIP members')
        for entry in bundle.infolist():
            # The XZ lives after the DT table. patch() checks its exact available space.
            limit = RAMDISK_LIMIT if entry.filename == 'init' else SIZE - AVB_RESERVE
            require(entry.compress_type == zipfile.ZIP_STORED and 0 < entry.file_size <= limit,
                    'Expected bounded, stored ZIP members')
        loader, xz = bundle.read('init'), bundle.read(PAYLOAD)
    arm64(loader, static=True)
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 << 20)
    raw = decoder.decompress(xz, max_length=CPIO_LIMIT + 1)
    require(decoder.eof and not decoder.unused_data and decoder.check == lzma.CHECK_CRC32
            and len(raw) <= CPIO_LIMIT, 'Invalid or oversized recovery XZ')
    needed = {'system/bin/init', 'system/bin/recovery', 'twres/ui.xml', 'system/etc/recovery.fstab'}
    for name, meta, data in newc(raw):
        if name in needed:
            if name.startswith('system/bin/'):
                arm64(data)
                require(meta[0] & 0o111, f'Not executable: {name}')
            needed.remove(name)
    require(not needed, f'Incomplete recovery: {sorted(needed)}')
    return loader, xz


def patch(image, original_size, payload):
    require(image[:8] == b'ANDROID!', 'Not an Android boot image')
    k, ka, r, ra, second, _, tags, page, version = struct.unpack_from('<9I', image, 8)
    recovery, roff, header, dt, da = struct.unpack_from('<IQIIQ', image, 1632)
    require((version, header, page, ka, ra, tags, da) ==
            (2, 1660, PAGE, 0x40080000, 0x55000000, 0x54000000, 0x54000000),
            'Not a compatible Q20 boot-v2 image')
    require(not (second or recovery or roff), 'Unsupported second stage or recovery DTBO')
    cmd = image[64:576].split(b'\0')[0] + image[608:1632].split(b'\0')[0]
    conflicts = {b'init', b'rdinit', b'twrpfastboot', b'androidboot.force_normal_boot',
                 b'androidboot.slot_suffix', b'skip_initramfs'}
    require(not any(arg.partition(b'=')[0] in conflicts for arg in cmd.split()),
            'Existing cmdline overrides boot selection')
    rd = PAGE + align(k)
    table = rd + align(r)
    require(k and 0 < r <= RAMDISK_LIMIT and dt >= 32 and table+align(dt) == original_size,
            'Unexpected component sizes or extra data after DTB')
    require(image[table:table+4] == bytes.fromhex('d7b7ab1e') and
            not any(image[rd+r:table]) and not any(image[table+dt:original_size]),
            'Missing Q20 DT table or nonzero component padding')
    ramdisk = image[rd:rd+r]
    original = saved_init(ramdisk)
    loader, xz = load_payload(payload)
    offset = (SIZE - AVB_RESERVE - len(xz)) & ~4095
    marker = struct.pack('<II32s', offset, len(xz), hashlib.sha256(xz).digest())
    overlay = (record('init', 0o100750, loader) + original + record('.q20-fox', 0o100400, marker)
               + record('TRAILER!!!', 0))
    # Linux initramfs accepts concatenated archives. Never round-trip the ROM's cpio.
    ramdisk += gzip.compress(overlay, mtime=0)
    require(len(ramdisk) <= RAMDISK_LIMIT, 'Ramdisk exceeds Q20 LK 15 MiB limit')
    new_table = rd + align(len(ramdisk))
    require(new_table + align(dt) <= offset, 'Insufficient space for recovery before AVB')
    result = bytearray(offset + len(xz))
    result[:rd] = image[:rd]
    struct.pack_into('<I', result, 16, len(ramdisk))
    result[rd:rd+len(ramdisk)] = ramdisk
    result[new_table:new_table+dt] = image[table:table+dt]
    result[offset:] = xz
    boot_id = hashlib.sha1()
    for part in (memoryview(image)[PAGE:PAGE+k], ramdisk, b'', b'', memoryview(image)[table:table+dt]):
        boot_id.update(part)
        boot_id.update(struct.pack('<I', len(part)))
    result[576:608] = boot_id.digest().ljust(32, b'\0')
    return result


def avb_options(tool, path):
    # Use the same AOSP parser as the signer, not human-readable info_image output.
    reader = tool.ImageHandler(str(path), read_only=True)
    with reader._image:
        footer, header, descriptors, _ = tool.Avb()._parse_image(reader)
    require(footer and not reader.is_sparse and header.algorithm_type == 1 and
            not header.public_key_metadata_size and header.required_libavb_version_minor == 0,
            'Unsupported AVB layout, public-key metadata or algorithm')
    opts = ['--algorithm', 'SHA256_RSA2048', '--rollback_index', str(header.rollback_index),
            '--rollback_index_location', str(header.rollback_index_location), '--flags', str(header.flags),
            '--internal_release_string', header.release_string]
    seen = False
    for desc in descriptors:
        if isinstance(desc, tool.AvbPropertyDescriptor):
            require(':' not in desc.key, 'Unsupported property name')
            opts.extend(['--prop', desc.key + ':' + desc.value.decode()])
        elif isinstance(desc, tool.AvbHashDescriptor):
            require(not seen and desc.partition_name == 'boot' and desc.hash_algorithm == 'sha256'
                    and not desc.flags and desc.image_size == footer.original_image_size,
                    'Unsupported or duplicate AVB hash descriptor')
            seen = True
        else:
            raise ValueError(f'Unsupported AVB descriptor {type(desc).__name__}')
    require(seen, 'Missing AVB boot descriptor')
    return footer, opts


def main():
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('boot', 'payload', 'output', 'key'):
        parser.add_argument('--' + arg, type=Path, required=True)
    parser.add_argument('--avbtool', type=Path, default=here/'avbtool.py')
    args = parser.parse_args()
    require(args.boot.is_file() and args.boot.stat().st_size == SIZE, 'Expected a 32 MiB partition dump')
    require(not os.path.lexists(args.output), 'Output already exists; choose a new file')
    require(args.payload.is_file() and args.key.is_file(), 'Payload or key not found')
    tool_path = args.avbtool.resolve(strict=True)
    spec = importlib.util.spec_from_file_location('avbtool', tool_path)
    require(spec is not None and spec.loader is not None, 'Expected avbtool.py')
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)

    def avb(*opts):
        proc = subprocess.run([sys.executable, tool_path, *opts], capture_output=True, text=True)
        if proc.returncode:
            detail = (proc.stderr or proc.stdout).strip().splitlines()
            raise ValueError('AVB ' + opts[0] + ' failed: ' + (detail[-1] if detail else 'unknown error'))

    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        path = Path(tmp) / 'boot.img'
        image = args.boot.read_bytes()
        require(len(image) == SIZE and image[:8] == b'ANDROID!' and image[-64:-60] == b'AVBf',
                'Expected raw Android boot with AVB footer')
        path.write_bytes(image)
        try:
            footer, options = avb_options(tool, path)
            require(0 < footer.original_image_size <= footer.vbmeta_offset and
                    footer.vbmeta_offset + footer.vbmeta_size <= SIZE - 64 and
                    not any(image[footer.original_image_size:footer.vbmeta_offset]) and
                    not any(image[footer.vbmeta_offset+footer.vbmeta_size:-64]), 'Unrecognized AVB padding')
            avb('verify_image', '--image', path)
            result = patch(image, footer.original_image_size, args.payload)
            path.write_bytes(result)
            avb('add_hash_footer', '--image', path, '--partition_name', 'boot', '--partition_size', str(SIZE),
                '--hash_algorithm', 'sha256', '--key', args.key, *options)
            avb('verify_image', '--image', path, '--key', args.key)
            new_footer, new_options = avb_options(tool, path)
        except tool.AvbError as exc:
            raise ValueError(str(exc)) from exc
        signed = path.read_bytes()
        require(len(signed) == SIZE and signed.startswith(result) and new_footer.original_image_size == len(result)
                and new_options == options, 'Re-signing changed image content or AVB metadata')
        path.chmod(0o600)
        os.link(path, args.output)  # Atomic publication, never replace a backup or partial output.
    print(f'{hashlib.sha256(signed).hexdigest()}  {args.output}')
    print('Boot signature replaced. Device trust depends on the signing key and existing vbmeta policy.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, LookupError, struct.error, lzma.LZMAError, zlib.error, zipfile.BadZipFile) as exc:
        sys.exit(f'patch_boot.py: {exc}')
