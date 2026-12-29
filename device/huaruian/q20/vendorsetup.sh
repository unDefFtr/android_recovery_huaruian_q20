if [[ ${FOX_BUILD_DEVICE:-} == q20 ]]; then
    if [[ -e device/huaruian/q20/.q20-aonly ]]; then
        unset FOX_AB_DEVICE FOX_VIRTUAL_AB_DEVICE
    else
        export FOX_AB_DEVICE=1 FOX_VIRTUAL_AB_DEVICE=1
    fi
    export FOX_VANILLA_BUILD=1
    export FOX_COMPRESS_EXECUTABLES=0 FOX_DELETE_MAGISK_ADDON=1
    export FOX_DISABLE_UPDATEZIP=1 FOX_EXCLUDE_NANO_EDITOR=1 FOX_EXCLUDE_ZIP=1
    export OF_FORCE_PREBUILT_KERNEL=1
    if [[ -e device/huaruian/q20/.q20-fbe ]]; then
        unset OF_SKIP_FBE_DECRYPTION
    else
        export OF_SKIP_FBE_DECRYPTION=1
    fi
    export OF_NO_REFLASH_CURRENT_ORANGEFOX=1
    export FOX_DRASTIC_SIZE_REDUCTION=1 FOX_EXTREME_SIZE_REDUCTION=1
fi
