#!/usr/bin/env python3
"""Offline inputs and boot-v2 packaging for HuaRuiAn Q20. No device I/O."""
import filecmp
import functools
import io
import gzip
import hashlib
import lzma
import os
import re
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
TOP = Path(os.environ.get('FOX_TOP', ROOT / 'upstream/fox_16.0')).resolve()
DEVICE = Path('device/huaruian/q20')
PRODUCT = TOP / 'out/target/product/q20'
INPUTS = ROOT / 'inputs'
STOCK = INPUTS / 'stock-boot_a.img'
STOCK_VENDOR = INPUTS / 'stock-vendor_a.img'
BOOT_SHA = '6843ad9dcb985335c2f35af4e5ab74969a14f0aa32b25e62f1f3325d028aed6c'
VENDOR_SHA = '9001ba5eb677284a1240d977b5b07d9b6b8becbc167ee94c48cc90c24da0a1b8'
FW_SHA = 'd7212ab807b090f28a287ef3c9731ea3990c5023c6c36108eab5f0816b929657'
HALS = ('system/lib64/hw/android.hardware.boot@1.0-impl-1.1-mtkimpl.so',
        'system/lib64/hw/android.hardware.fastboot@1.0-impl-mtk.so')
# Recovery runs the system hwservicemanager. It reads separate framework
# and device manifests, not the merged VintfObjectRecovery fragment view.
MANIFESTS = {
    'system/etc/vintf/manifest.xml': TOP / 'system/hwservicemanager/hwservicemanager_no_max.xml',
    'vendor/etc/vintf/manifest.xml': TOP / 'hardware/interfaces/boot/1.1/default/android.hardware.boot@1.1.xml',
}
SIZE = 33554432
# LK reserves [0x55000000, 0x56000000) immediately below its own code.
# Leave 1 MiB free, independently of the boot partition and AVB limits.
RAMDISK_LIMIT = 15 * 1024 * 1024
CPIO_LIMIT = 80 * 1024 * 1024
PAYLOAD = 'recovery.cpio.xz'
PAGE = 2048
IMAGE = ROOT / 'out/OrangeFox-q20-boot.img'
AONLY_IMAGE = ROOT / 'out/OrangeFox-q20-aonly-recovery.img'
DIAG_IMAGE = ROOT / 'out/OrangeFox-q20-diag-b.img'
NORMAL_INIT = PRODUCT / 'system/bin/q20_fox_init'
DIAG_INIT = PRODUCT / 'system/bin/q20_fox_diag'
NATIVE_INIT = PRODUCT / 'system/bin/q20_fox_native'
INSTALLER_INIT = PRODUCT / 'system/bin/q20_fox_installer_init'
INSTALLER = PRODUCT / 'system/bin/q20_fox_install'
INSTALLER_IMAGE = ROOT / 'out/OrangeFox-q20-installer.img'
# Only this public AOSP fixture may be distributed with the installer.
TEST_KEY = TOP / 'external/avb/test/data/testkey_rsa2048.pem'
TEST_KEY_SHA = 'f1d5765a2bdfb92fb08aee021107c7ac1a7a3f590dafd853771c85375ef0fbd7'
FBE = sys.argv[1:2] in (['prepare-fbe'], ['payload-fbe'], ['verify-fbe'])
DIST = ROOT / ('out/OrangeFox-q20-fbe' if FBE else 'out/OrangeFox-q20')
BUNDLE = DIST / 'payload.zip'
DIAG_RC = ROOT / DEVICE / 'q20-fox-log.rc'
AVB = [sys.executable, TOP / 'external/avb/avbtool.py']


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            sha.update(block)
    return sha.hexdigest()


def check_ramdisk(size):
    require(0 < size <= RAMDISK_LIMIT, f'Compressed ramdisk {size} bytes outside 15 MiB LK budget')


def parts(img):
    require(img[:8] == b'ANDROID!', 'Not an Android boot image')
    k, ka, r, ra, second, _, tags, page, version = struct.unpack_from('<9I', img, 8)
    check_ramdisk(r)
    require((ka, ra, second, tags, page, version) ==
            (0x40080000, 0x55000000, 0, 0x54000000, PAGE, 2), 'Wrong Q20 boot geometry')
    dt_size, dt_addr = struct.unpack_from('<IQ', img, 1648)
    require(dt_addr == 0x54000000, 'Wrong DTB address')
    rd = PAGE + (k + PAGE - 1) // PAGE * PAGE
    dt = rd + (r + PAGE - 1) // PAGE * PAGE
    require(img[dt:dt + 4] == bytes.fromhex('d7b7ab1e') and dt + dt_size <= len(img),
            'Missing Q20 DT table')
    return img[PAGE:PAGE + k], gzip.decompress(img[rd:rd + r]), img[dt:dt + dt_size]


def stock_parts():
    img = STOCK.read_bytes()
    require(digest(img) == BOOT_SHA, 'Not the audited stock boot_a.img')
    return parts(img)


def extract(cpio, dest, *names):
    subprocess.run(['cpio', '-idmu', '--quiet', '--no-absolute-filenames', *names],
                   input=cpio, cwd=dest, check=True)


def install_chinese(root):
    # Use the same font as OrangeFox, limited to UI glyphs for the 32 MiB boot.
    sys.path.insert(0, str(TOP / 'external/fonttools/Lib'))
    from fontTools import subset
    from fontTools.ttLib import TTFont

    extra = TOP / 'bootable/recovery/gui/theme/extra-languages'
    language = extra / 'languages/zh_CN.xml'
    font = extra / 'fonts/wqy-microhei.ttf'
    dest = root / 'twres'
    (dest / 'languages').mkdir(parents=True, exist_ok=True)
    (dest / 'fonts').mkdir(exist_ok=True)
    shutil.copy2(language, dest / 'languages')
    with TTFont(font, fontNumber=0, recalcTimestamp=False) as face:
        glyphs = subset.Subsetter()
        glyphs.populate(text=language.read_text(), unicodes=range(32, 127))
        glyphs.subset(face)
        face.save(dest / 'fonts' / font.name)


GATEKEEPER = 'android.hardware.gatekeeper@1.0-service'
KEYMINT = 'android.hardware.security.keymint-service'
FBE_OEM = {
    'bin/teed': 'bin/teed',
    'bin/hw/' + GATEKEEPER: 'bin/' + GATEKEEPER,
    'lib64/libteec.so': 'lib64/libteec.so',
    'lib64/hw/gatekeeper.trustkernel.so': 'lib64/hw/gatekeeper.trustkernel.so',
    'lib64/hw/android.hardware.gatekeeper@1.0-impl.so': 'lib64/hw/android.hardware.gatekeeper@1.0-impl.so',
    'app/t6/cfg.ini': 'etc/t6/cfg.ini',
    'app/t6/02662e8e-e126-11e5-b86d9a79f06e9478.ta': 'etc/t6/02662e8e-e126-11e5-b86d9a79f06e9478.ta',
}


def vendor_file(name):
    data = subprocess.check_output(['debugfs', '-R', 'cat /' + name, STOCK_VENDOR],
                                   stderr=subprocess.DEVNULL)
    require(data, f'Missing stock vendor file: {name}')
    return data


def fbe_manifest():
    manifest = ET.parse(MANIFESTS['vendor/etc/vintf/manifest.xml']).getroot()
    manifest.set('version', '5.0')
    oem = ET.fromstring(vendor_file('etc/vintf/manifest.xml'))
    gatekeeper, = oem.findall("hal[name='android.hardware.gatekeeper']")
    manifest.append(gatekeeper)
    base = TOP / 'hardware/interfaces/security/keymint/aidl/default'
    for service in ('keymint', 'secureclock', 'sharedsecret'):
        fragment = base / f'android.hardware.security.{service}-service.xml'
        manifest.extend(ET.parse(fragment).getroot().findall('hal'))
    ET.indent(manifest)
    return ET.tostring(manifest)


def prepare_fbe(dest, overlay):
    (dest / '.q20-fbe').touch()
    fstab = dest / 'recovery.fstab'
    # Data needs its ext4 journal for the remount after CE unlock. Keep metadata read-only.
    fstab.write_text(fstab.read_text().replace('/metadata ext4 ro,', '/metadata ext4 ro,noload,').replace(
        'aes-256-cts:v2', 'aes-256-cts:v2,keydirectory=/metadata/vold/q20_d12_b'))
    flags = dest / 'recovery/root/system/etc/twrp.flags'
    lines = flags.read_text().splitlines(keepends=True)
    for i, line in enumerate(lines):
        if line.startswith('/metadata '):
            lines[i] = line.replace('fsflags=ro;', 'fsflags=ro,noload;')
        elif line.startswith('/data '):
            lines[i] = line.replace('fsflags=ro;', 'fsflags=ro,inlinecrypt;').replace(
                'canbewiped=1', 'canbewiped=0')
    flags.write_text(''.join(lines))
    target = overlay / 'system/etc/init'
    target.mkdir(parents=True, exist_ok=True)
    for rc in ('q20-crypto.rc', 'q20-mtp.rc'):
        shutil.copy2(dest / 'fbe' / rc, target)
    for src, dst in FBE_OEM.items():
        path = overlay / 'system' / dst
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(vendor_file(src))
        path.chmod(0o755 if dst.startswith('bin/') else 0o644)
    (overlay / 'vendor/etc/vintf/manifest.xml').write_bytes(fbe_manifest())


def prepare(aonly=False):
    kernel, ramdisk, dtb = stock_parts()
    require(STOCK_VENDOR.is_file(), f'Missing required stock vendor image: {STOCK_VENDOR}')
    require(file_digest(STOCK_VENDOR) == VENDOR_SHA, 'Not the audited stock vendor_a.img')
    firmware = subprocess.check_output(['debugfs', '-R', 'cat /firmware/Himax_firmware.bin',
                                        STOCK_VENDOR])
    require(digest(firmware) == FW_SHA, 'Unexpected Himax firmware')
    dest = TOP / DEVICE
    require(not dest.exists() or (dest / '.q20-managed').is_file(),
            f'Refusing to overwrite unmanaged tree {dest}')
    dest.mkdir(parents=True, exist_ok=True)
    (dest / '.q20-managed').touch()
    subprocess.run(['rsync', '-a', '--delete', '--exclude=.q20-managed', '--exclude=prebuilt',
                    str(ROOT / DEVICE) + '/', dest], check=True)
    pre = dest / 'prebuilt'
    overlay = pre / 'recovery/root'
    overlay.mkdir(parents=True, exist_ok=True)
    if aonly:
        (dest / '.q20-aonly').touch()
        for name in ('recovery.fstab', 'recovery/root/init.recovery.mt6771.rc',
                     'recovery/root/system/etc/twrp.flags'):
            shutil.copy2(dest / 'aonly' / Path(name).name, dest / name)
    else:
        extract(ramdisk, overlay, 'first_stage_ramdisk', 'first_stage_ramdisk/*', *HALS)
    shutil.copy2(dest / 'recovery/root/init.recovery.mt6771.rc', overlay / 'init.recovery.mt8788.rc')
    install_chinese(overlay)
    for name, source in MANIFESTS.items():
        if aonly and name.startswith('vendor/'):
            continue
        target = overlay / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    if FBE:
        prepare_fbe(dest, overlay)
    for path, data in [('Image.gz', kernel), ('dtb', dtb),
                       ('recovery/root/system/etc/firmware/Himax_firmware.bin', firmware)]:
        target = pre / path
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_bytes() != data:
            target.write_bytes(data)
    print('Q20 stock kernel, DT table and Himax firmware ready:', 'A-only' if aonly else 'A/B')


def check_dependencies(root):
    files = [f for directory in ('system/bin', 'system/lib64', 'sbin', 'q20-keep')
             for f in (root / directory).rglob('*') if not f.is_symlink() and f.is_file()]
    libraries = {p.name for p in files if p.suffix == '.so'}
    for path in files:
        with path.open('rb') as f:
            if f.read(4) != b'\x7fELF':
                continue
        output = subprocess.check_output(['readelf', '-dW', path], text=True)
        needed = set(re.findall(r'NEEDED.*?\[(.*?)\]', output))
        require(needed <= libraries, f'{path.name}: missing {needed - libraries}')


def cmdline(diagnostic):
    extra = ' twrpfastboot=1' if diagnostic else ''
    return f'bootopt=64S3,32N2,64N2{extra} buildvariant=user'


def check_loader(path):
    elf = subprocess.check_output(['readelf', '-hlW', path], text=True)
    require('AArch64' in elf and 'INTERP' not in elf, 'Initial loader must be static ARM64')


def check_recovery(payload, stock, installer=False, *, aonly=False):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        ref = root / 'stock'
        ref.mkdir()
        if not aonly:
            extract(stock, ref, 'first_stage_ramdisk/*', *HALS)
        decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=128 << 20)
        cpio = decoder.decompress(payload, max_length=CPIO_LIMIT + 1)
        require(decoder.eof and not decoder.unused_data and decoder.check == lzma.CHECK_CRC32
                and len(cpio) <= CPIO_LIMIT, 'Invalid XZ recovery archive')
        extract(cpio, root, 'first_stage_ramdisk/*', 'init', 'init.recovery.mt*.rc', 'q20-keep/*',
                'system/bin/*', 'system/lib64/*', 'sbin/*', 'system/etc/*', 'twres/ui.xml',
                'vendor/etc/vintf/*', 'prop.default',
                'twres/languages/zh_CN.xml', 'twres/fonts/wqy-microhei.ttf',
                'twres/pages/advanced.xml', 'twres/pages/install.xml', 'twres/languages/en.xml')
        if installer:
            for name, data in keep_assets().items():
                require((root / 'q20-keep' / name).read_bytes() == data, f'Wrong retention asset: {name}')
            require(os.access(root / 'q20-keep/install', os.X_OK), 'Retention helper is not executable')
            require('q20_keep_ota' in (root / 'twres/pages/install.xml').read_text(), 'Missing OTA option')
            for path in ('pages/advanced.xml', 'languages/en.xml', 'languages/zh_CN.xml'):
                text = (root / 'twres' / path).read_text()
                require('q20_install' in text and '%q20_target_slot%' in text,
                        f'Stale installer UI: {path}')
        else:
            require(not (root / 'q20-keep').exists(), 'Test-key assets in regular recovery')
        require(os.readlink(root / 'init') == '/system/bin/init', 'Unexpected inner init link')
        require(not (root / 'system/etc/init' / DIAG_RC.name).exists(), 'Unexpected inner logger')
        for name, source in MANIFESTS.items():
            if aonly and name.startswith('vendor/'):
                require(not (root / name).exists(), 'A/B HAL manifest in standalone recovery')
            else:
                expected = fbe_manifest() if FBE and name.startswith('vendor/') else source.read_bytes()
                require((root / name).read_bytes() == expected, f'Wrong manifest: {name}')
        require(not (root / 'system/etc/vintf/manifest/android.hardware.boot@1.1.xml').exists(),
                'Device HAL fragment conflicts with the framework manifest')
        require('ro.minui.pixel_format=BGRA_8888' in (root / 'prop.default').read_text().splitlines(),
                'Wrong recovery framebuffer format')
        graphics = 'system/lib64/libminuitwrp.so'
        require(filecmp.cmp(root / graphics, PRODUCT / graphics, shallow=False),
                'Stale recovery graphics library: rebuild relink_libraries')
        check_dependencies(root)
        for p in ref.rglob('*'):
            if p.is_file():
                require((root / p.relative_to(ref)).read_bytes() == p.read_bytes(), f'Changed {p.name}')
        binaries = ['init', 'recovery', 'adbd', 'fox', 'lptools']
        if aonly:
            for name in (*HALS, 'system/bin/bootctl', 'system/bin/update_engine_sideload',
                         'system/bin/android.hardware.boot@1.1-service'):
                require(not (root / name).exists(), f'A/B component in standalone recovery: {name}')
            require(not list((root / 'first_stage_ramdisk').glob('fstab.*')), 'A/B first stage in recovery')
            props = (root / 'prop.default').read_text().splitlines()
            require('ro.virtual_ab.enabled=true' not in props and 'ro.build.ab_update=true' not in props,
                    'Unexpected A/B properties')
            for page in ('advanced', 'install'):
                require('q20_' not in (root / f'twres/pages/{page}.xml').read_text(), 'A/B installer UI')
        else:
            binaries += ['fastbootd', 'hwservicemanager', 'android.hardware.boot@1.1-service', 'bootctl']
        if FBE:
            binaries += [KEYMINT, 'keystore2', 'teed', GATEKEEPER]
            for src, dst in FBE_OEM.items():
                require((root / 'system' / dst).read_bytes() == vendor_file(src), f'Wrong {dst}')
            init = root / 'system/etc/init'
            for rc in ('q20-crypto.rc', 'q20-mtp.rc'):
                require((init / rc).read_bytes() == (ROOT / DEVICE / 'fbe' / rc).read_bytes(),
                        f'Wrong FBE init configuration: {rc}')
            require((root / 'system/lib64/libtwrpmtp-ffs.so').is_file(), 'Missing MTP FunctionFS library')
            require('start q20-keymint' in (init / 'keystore2.rc').read_text(), 'Missing KeyMint trigger')
            require('keydirectory=/metadata/vold/q20_d12_b' in (root / 'system/etc/recovery.fstab').read_text(),
                    'Wrong metadata key directory')
        for binary in binaries:
            p = root / 'system/bin' / binary
            with p.open('rb') as f:
                hdr = f.read(20)
            require(hdr[:5] == b'\x7fELF\x02' and hdr[18:20] == b'\xb7\0' and os.access(p, os.X_OK),
                    f'Not executable ARM64: {binary}')
        for asset in ('ui.xml', 'languages/zh_CN.xml', 'fonts/wqy-microhei.ttf'):
            require((root / 'twres' / asset).stat().st_size, f'Missing {asset}')
        require('FOX_CODE_BASE=' in (root / 'system/etc/fox.cfg').read_text(), 'Missing OrangeFox ID')
        require(digest((root / 'system/etc/firmware/Himax_firmware.bin').read_bytes()) == FW_SHA,
                'Missing touch firmware')
        for name, src in [('system/etc/recovery.fstab', 'recovery.fstab'),
                          ('system/etc/twrp.flags', 'recovery/root/system/etc/twrp.flags'),
                          ('init.recovery.mt6771.rc', 'recovery/root/init.recovery.mt6771.rc'),
                          ('init.recovery.mt8788.rc', 'recovery/root/init.recovery.mt6771.rc')]:
            if aonly:
                src = Path('aonly') / Path(src).name
            require((root / name).read_bytes() == ((TOP if FBE else ROOT) / DEVICE / src).read_bytes(), name)


def checksums(files):
    return ''.join(f'{digest(data)}  {name}\n' for name, data in files.items()).encode()


@functools.cache
def keep_assets():
    require(digest(TEST_KEY.read_bytes()) == TEST_KEY_SHA, 'Not the AOSP RSA2048 test key')
    assets = {'init': NATIVE_INIT.read_bytes(), 'testkey.pem': TEST_KEY.read_bytes(),
              'testkey.avbpubkey': subprocess.check_output(
                  [*AVB, 'extract_public_key', '--key', TEST_KEY, '--output', '/dev/stdout'])}
    assets['SHA256SUMS'] = checksums(assets)
    assets['install'] = INSTALLER.read_bytes()
    return assets


@functools.cache
def installer_assets():
    # A single self-contained XZ: read its original bytes from the running
    # boot when retaining OrangeFox. Never nest another recovery in it.
    from patch_boot import record
    keep = keep_assets()
    prefix = record('q20-keep', 0o40700) + b''.join(
        record('q20-keep/' + name, 0o100700 if name == 'install' else 0o100600, data)
        for name, data in keep.items())
    with io.BytesIO() as packed:
        compress_recovery(packed, prefix)
        xz = packed.getvalue()
    check_ramdisk(len(xz))
    check_recovery(xz, stock_parts()[1], installer=True)
    assets = {'init': keep['init'], PAYLOAD: xz, 'testkey.pem': keep['testkey.pem'],
              'testkey.avbpubkey': keep['testkey.avbpubkey']}
    assets['SHA256SUMS'] = checksums(assets)
    assets['install'] = keep['install']
    return assets


def installer_zip():
    check_loader(NATIVE_INIT)
    assets = installer_assets().copy()
    assets['files.sha256'] = checksums(assets)
    target = ROOT / 'out/OrangeFox-q20-Installer.zip'
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        path = Path(tmp) / target.name
        with zipfile.ZipFile(path, 'w') as bundle:
            bundle.write(ROOT / DEVICE / 'after-rom.sh', 'META-INF/com/google/android/update-binary')
            for name, data in assets.items():
                bundle.writestr('q20/' + name, data)
        with zipfile.ZipFile(path) as bundle:
            require(bundle.testzip() is None, 'Corrupt installer ZIP')
        path.replace(target)
    target.with_suffix('.zip.sha256').write_text(f'{digest(target.read_bytes())}  {target.name}\n')
    print(target, 'flash after ROM, before leaving OrangeFox')


def verify(path, diagnostic=False, installer=False, *, aonly=False):
    img = path.read_bytes()
    kernel, ramdisk, dtb = parts(img)
    k, stock, d = stock_parts()
    require(k == kernel and d == dtb, 'Stock kernel/DTB mismatch')
    require(img[64:576].split(b'\0')[0] == cmdline(diagnostic or installer).encode(),
            'Unexpected kernel cmdline')
    with tempfile.TemporaryDirectory() as tmp:
        outer = Path(tmp)
        extract(ramdisk, outer, 'init', PAYLOAD, 'dev', 'proc', 'sys', 'metadata',
                'system/etc/init/*', 'q20-install/*')
        for name in ('dev', 'proc', 'sys', 'metadata'):
            require((outer / name).is_dir(), f'Missing early /{name}')
        init = outer / 'init'
        require(not init.is_symlink() and os.access(init, os.X_OK), 'Missing static init')
        loader = INSTALLER_INIT if installer else DIAG_INIT if diagnostic else NORMAL_INIT
        require(init.read_bytes() == loader.read_bytes(), 'Unexpected static init')
        check_loader(init)
        service = outer / 'system/etc/init' / DIAG_RC.name
        if diagnostic:
            require(service.read_bytes() == DIAG_RC.read_bytes(), 'Missing logger service')
        else:
            require(not service.exists(), 'Logger service in regular recovery')
        if installer:
            assets = installer_assets()
            dest = outer / 'q20-install'
            for name, data in assets.items():
                require((dest / name).read_bytes() == data, f'Wrong installer asset: {name}')
            require({p.name for p in dest.iterdir()} == set(assets), 'Unexpected installer files')
            require(img[-64:-60] == b'AVBf', 'Unsigned installer')
            check_loader(NATIVE_INIT)
        else:
            require(not (outer / 'q20-install').exists(), 'Installer files outside installer image')
            check_recovery((outer / PAYLOAD).read_bytes(), stock, aonly=aonly)
    if aonly:
        require(img[-64:-60] == b'AVBf', 'Missing recovery AVB footer')
        info = subprocess.check_output([*AVB, 'info_image', '--image', path], text=True)
        require(re.search(r'Partition Name:\s+recovery\s+Salt:.*?Flags:\s+1\b', info, re.S),
                'Expected a non-A/B recovery hash descriptor')
    if img[-64:-60] == b'AVBf':
        require(len(img) == SIZE, 'Wrong signed partition size')
        # avbtool opens <partition>.img next to its input for the hash descriptor.
        with tempfile.TemporaryDirectory() as tmp:
            boot = Path(tmp) / ('recovery.img' if aonly else 'boot.img')
            boot.symlink_to(path.resolve())
            key_args = ['--key', TEST_KEY] if installer or aonly else []
            subprocess.run([*AVB, 'verify_image', '--image', boot, *key_args], check=True)
    else:
        require(len(img) <= SIZE - 69632, 'No room for AVB footer')
    return digest(img)


def compress_recovery(target, prefix=b''):
    raw = PRODUCT / 'ramdisk-recovery.cpio'
    require(len(prefix) + raw.stat().st_size <= CPIO_LIMIT, 'Recovery exceeds static loader memory budget')
    with raw.open('rb') as src, lzma.open(target, 'wb', format=lzma.FORMAT_XZ,
                                         check=lzma.CHECK_CRC32, preset=7) as dst:
        if prefix:
            dst.write(prefix)
        shutil.copyfileobj(src, dst, 1024 * 1024)


def verify_payload(path):
    check_loader(NATIVE_INIT)
    with zipfile.ZipFile(path) as bundle:
        require(bundle.namelist() == ['init', PAYLOAD], 'Unexpected payload contents')
        require(bundle.read('init') == NATIVE_INIT.read_bytes(), 'Stale native loader')
        require(0 < bundle.getinfo(PAYLOAD).file_size <= SIZE - 69632, 'XZ exceeds boot partition budget')
        check_recovery(bundle.read(PAYLOAD), stock_parts()[1])


def release():
    DIST.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DIST) as tmp:
        target = Path(tmp) / BUNDLE.name
        with zipfile.ZipFile(target, 'w') as bundle:
            bundle.writestr('init', NATIVE_INIT.read_bytes())
            with bundle.open(PAYLOAD, 'w') as stream:
                compress_recovery(stream)
        verify_payload(target)
        target.replace(BUNDLE)
    tools = (ROOT / 'patch_boot.py', AVB[1], ROOT / 'README.md')
    for src in tools:
        shutil.copyfile(src, DIST / src.name)
    with (DIST / 'SHA256SUMS').open('w') as sums:
        for src in (BUNDLE, *tools):
            print(digest((DIST / src.name).read_bytes()), src.name, sep='  ', file=sums)
    print(DIST, 'PC installer and payload (not a flashable ZIP)')


def compact_ramdisk(directory, diagnostic, installer=False):
    tree = directory / 'outer'
    tree.mkdir()
    for name in ('dev', 'proc', 'sys', 'metadata'):
        (tree / name).mkdir()
    loader = INSTALLER_INIT if installer else DIAG_INIT if diagnostic else NORMAL_INIT
    shutil.copy2(loader, tree / 'init')
    if diagnostic:
        service = tree / 'system/etc/init' / DIAG_RC.name
        service.parent.mkdir(parents=True)
        shutil.copyfile(DIAG_RC, service)

    # Only the static userspace loader decodes XZ. MTK 4.14 needs gzip.
    if installer:
        dest = tree / 'q20-install'
        dest.mkdir()
        for name, data in installer_assets().items():
            (dest / name).write_bytes(data)
        (dest / 'install').chmod(0o755)
    else:
        compress_recovery(tree / PAYLOAD)
    outer = subprocess.check_output([TOP / 'out/host/linux-x86/bin/mkbootfs',
                                     '-d', PRODUCT / 'system', tree])
    rd = directory / 'ramdisk.gz'
    rd.write_bytes(gzip.compress(outer, compresslevel=9, mtime=0))
    size = rd.stat().st_size
    check_ramdisk(size)
    print(f'LK ramdisk: {size} bytes ({size / 1048576:.2f} MiB), end 0x{0x55000000 + size:x}')
    return rd


def pack(diagnostic=False, installer=False, *, aonly=False):
    pre = TOP / DEVICE / 'prebuilt'
    partition = 'recovery' if aonly else 'boot'
    target = AONLY_IMAGE if aonly else INSTALLER_IMAGE if installer else DIAG_IMAGE if diagnostic else IMAGE
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        img = Path(tmp) / f'{partition}.img'
        rd = compact_ramdisk(Path(tmp), diagnostic, installer)
        subprocess.run([sys.executable, TOP / 'system/tools/mkbootimg/mkbootimg.py',
                        '--kernel', pre / 'Image.gz', '--ramdisk', rd, '--dtb', pre / 'dtb',
                        '--header_version', '2', '--base', '0x40000000', '--pagesize', str(PAGE),
                        '--kernel_offset', '0x80000', '--ramdisk_offset', '0x15000000',
                        '--tags_offset', '0x14000000', '--dtb_offset', '0x14000000',
                        '--cmdline', cmdline(diagnostic or installer),
                        '--os_version', '11.0.0', '--os_patch_level', '2021-12', '-o', img], check=True)
        require(img.stat().st_size <= SIZE - 69632, f'Boot too large: {img.stat().st_size} bytes')
        key = TEST_KEY if installer or aonly else os.environ.get('Q20_AVB_BOOT_KEY')
        if key:
            if aonly:
                require(file_digest(key) == TEST_KEY_SHA, 'Not the AOSP RSA2048 test key')
            flags = ['--do_not_use_ab'] if aonly else []
            subprocess.run([*AVB, 'add_hash_footer', '--image', img, '--partition_name', partition, *flags,
                            '--partition_size', str(SIZE), '--algorithm', 'SHA256_RSA2048',
                            '--key', key, '--hash_algorithm', 'sha256'], check=True)
        checksum = verify(img, diagnostic, installer, aonly=aonly)
        img.replace(target)
        target.with_suffix('.img.sha256').write_text(f'{checksum}  {target.name}\n')
        print(target, target.stat().st_size, 'bytes', 'AVB signed' if key else 'UNSIGNED')


if __name__ == '__main__':
    require(len(sys.argv) == 2 and sys.argv[1] in (
        'prepare', 'payload', 'verify-payload', 'pack', 'pack-diag', 'verify', 'verify-diag',
        'installer', 'installer-zip', 'pack-installer', 'verify-installer',
        'prepare-aonly', 'pack-aonly', 'verify-aonly', 'prepare-fbe', 'payload-fbe', 'verify-fbe'),
        'Usage: q20.py prepare[-aonly]|payload|verify-payload|installer[-zip]|pack[-diag|-installer|-aonly]|verify[-diag|-installer|-aonly]')
    diag = sys.argv[1].endswith('-diag')
    if sys.argv[1] in ('installer', 'pack-installer'):
        if sys.argv[1] == 'installer':
            release()
        pack(installer=True)
        installer_zip()
    elif sys.argv[1] == 'installer-zip':
        installer_zip()
    elif sys.argv[1] == 'verify-installer':
        print(f'{verify(INSTALLER_IMAGE, installer=True)}  {INSTALLER_IMAGE}')
    elif sys.argv[1] in ('payload', 'payload-fbe'):
        release()
    elif sys.argv[1] in ('verify-payload', 'verify-fbe'):
        verify_payload(BUNDLE)
        print(f'{digest(BUNDLE.read_bytes())}  {BUNDLE}')
    elif sys.argv[1] == 'verify-aonly':
        print(f'{verify(AONLY_IMAGE, aonly=True)}  {AONLY_IMAGE}')
    elif sys.argv[1] == 'pack-aonly':
        pack(aonly=True)
    elif sys.argv[1].startswith('verify'):
        image = DIAG_IMAGE if diag else IMAGE
        print(f'{verify(image, diag)}  {image}')
    elif sys.argv[1].startswith('prepare'):
        prepare(aonly=sys.argv[1] == 'prepare-aonly')
    else:
        pack(diag)
