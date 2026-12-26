#!/usr/bin/env bash
set -eo pipefail
cd "$(dirname "$0")"
root=$PWD
export FOX_TOP=$(realpath "${FOX_TOP:-$root/upstream/fox_16.0}")
export FOX_BUILD_DEVICE=q20
export OUT_DIR=out
targets=(out/target/product/q20/ramdisk-recovery.cpio)
case ${1:-build} in
    build) targets+=(q20_fox_native); pack=payload ;;
    installer) targets+=(q20_fox_native q20_fox_installer_init q20_fox_install); pack=installer ;;
    installer-zip) targets+=(q20_fox_native q20_fox_install); pack=installer-zip ;;
    standalone) targets+=(q20_fox_init); pack=pack ;;
    diag) targets+=(q20_fox_diag); pack=pack-diag ;;
    prepare) pack=prepare ;;
    payload|verify-payload|verify|verify-diag|verify-installer|pack|pack-diag|pack-installer) exec python3 q20.py "$1" ;;
    *) echo 'Usage: build.sh [build|installer[-zip]|payload|verify-payload|standalone|diag|prepare|pack[-diag|-installer]|verify[-diag|-installer]]' >&2; exit 2 ;;
esac
if [[ ! -f $FOX_TOP/bootable/recovery/orangefox.mk ]]; then
    echo 'Sync OrangeFox fox_16.0 into upstream/fox_16.0 first (or set FOX_TOP).' >&2
    exit 1
fi
command -v unzip >/dev/null || { echo 'OrangeFox requires unzip in PATH' >&2; exit 1; }
cd "$FOX_TOP"
# The locked tree mixes Android 16 and Lineage prebuilt revisions. Align
# Blueprint interfaces before adding Q20 display and installer support.
for patch in "$root"/patches/{soong-16,framework-16,api-16,binder-ndk,fox-16-q20}.patch; do
    dir=.
    [[ $patch != */fox-16-q20.patch ]] || dir=bootable/recovery
    if ! git -C "$dir" apply --reverse --check "$patch" 2>/dev/null; then
        git -C "$dir" apply "$patch"
    fi
done
# Prepare the Chinese overlay and font subset from the patched translations.
python3 "$root/q20.py" prepare
if [[ $pack == prepare ]]; then exit 0; fi
source device/huaruian/q20/vendorsetup.sh
set +e
source build/envsetup.sh || exit 1
lunch twrp_q20-bp2a-eng || exit 1
set -e
m -j"${JOBS:-12}" "${targets[@]}"
cd "$root"
python3 q20.py "$pack"
