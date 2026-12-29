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
    fbe) targets+=(q20_fox_native); pack=payload-fbe ;;
    installer) targets+=(q20_fox_native q20_fox_installer_init q20_fox_install); pack=installer ;;
    installer-zip) targets+=(q20_fox_native q20_fox_install); pack=installer-zip ;;
    standalone) targets+=(q20_fox_init); pack=pack ;;
    aonly) targets+=(q20_fox_init); pack=pack-aonly ;;
    diag) targets+=(q20_fox_diag); pack=pack-diag ;;
    prepare) pack=prepare ;;
    payload|payload-fbe|verify-fbe|verify-payload|verify|verify-diag|verify-installer|pack|pack-diag|pack-installer|pack-aonly|verify-aonly) exec python3 q20.py "$1" ;;
    *) echo 'Usage: build.sh [build|fbe|installer[-zip]|payload[-fbe]|verify-payload|standalone|aonly|diag|prepare|pack[-diag|-installer|-aonly]|verify[-diag|-installer|-aonly|-fbe]]' >&2; exit 2 ;;
esac
if [[ ! -f $FOX_TOP/bootable/recovery/orangefox.mk ]]; then
    echo 'Sync OrangeFox fox_16.0 into upstream/fox_16.0 first (or set FOX_TOP).' >&2
    exit 1
fi
command -v unzip >/dev/null || { echo 'OrangeFox requires unzip in PATH' >&2; exit 1; }
cd "$FOX_TOP"
prepare=prepare
fox_options=()
if [[ $pack == payload-fbe ]]; then
    prepare=prepare-fbe
    if [[ -d device/huaruian/q20 && ! -e device/huaruian/q20/.q20-fbe ]]; then
        echo 'Use a separate clean FOX_TOP for the A/B FBE build.' >&2
        exit 1
    fi
elif [[ -e device/huaruian/q20/.q20-fbe || -f .q20-fbe-tree ]]; then
    echo 'Use a separate FOX_TOP without FBE patches.' >&2
    exit 1
elif [[ $pack == pack-aonly ]]; then
    prepare=prepare-aonly
    fox_options=(--include='minuitwrp/*' --include=partitionmanager.cpp --include=twrpRepacker.cpp)
    if grep -q q20_keep_ota bootable/recovery/data.cpp; then
        echo 'Use a separate clean FOX_TOP for A-only, without the Q20 A/B installer patch.' >&2
        exit 1
    fi
elif [[ -e device/huaruian/q20/.q20-aonly ]]; then
    echo 'Use a separate FOX_TOP for Q20 A/B builds.' >&2
    exit 1
fi
# The locked tree mixes Android 16 and Lineage prebuilt revisions. Align
# Blueprint interfaces before adding Q20 display and installer support.
for patch in "$root"/patches/{soong-16,framework-16,api-16,binder-ndk,fox-16-q20}.patch; do
    dir=.
    opts=()
    if [[ $patch == */fox-16-q20.patch ]]; then
        dir=bootable/recovery
        opts=("${fox_options[@]}")
    fi
    if ! git -C "$dir" apply "${opts[@]}" --reverse --check "$patch" 2>/dev/null; then
        git -C "$dir" apply "${opts[@]}" "$patch"
    fi
done
if [[ $pack == payload-fbe ]]; then
    touch .q20-fbe-tree
    # Rust bindgen defaults to r530567, absent from the pinned Clang checkout.
    export LLVM_BINDGEN_PREBUILTS_VERSION=clang-r547379
    # soong-16.patch expects flat profiles. The locked PGO tree versions them.
    profiles=toolchain/pgo-profiles/sampling
    if [[ ! -e $profiles/keystore2.afdo ]]; then
        ln -s 13903149-trunk/keystore2.afdo "$profiles/keystore2.afdo"
    fi
    patch="$root/patches/q20-fbe.patch"
    if ! git apply --reverse --check "$patch" 2>/dev/null; then
        git apply "$patch"
    fi
fi
# Prepare the Chinese overlay and font subset from the patched translations.
python3 "$root/q20.py" "$prepare"
if [[ $pack == prepare ]]; then exit 0; fi
source device/huaruian/q20/vendorsetup.sh
set +e
source build/envsetup.sh || exit 1
lunch twrp_q20-bp2a-eng || exit 1
set -e
m -j"${JOBS:-12}" "${targets[@]}"
cd "$root"
python3 q20.py "$pack"
