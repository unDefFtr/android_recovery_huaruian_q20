DEVICE_PATH := device/huaruian/q20
TARGET_ARCH := arm64
TARGET_ARCH_VARIANT := armv8-a
TARGET_CPU_ABI := arm64-v8a
TARGET_CPU_VARIANT := cortex-a73
TARGET_CPU_VARIANT_RUNTIME := cortex-a73
TARGET_BOARD_PLATFORM := mt6771
TARGET_BOOTLOADER_BOARD_NAME := tb8788p1_64_bsp
TARGET_NO_BOOTLOADER := true
TARGET_NO_RADIOIMAGE := true
TARGET_OTA_ASSERT_DEVICE := q20,Q20,tb8788p1_64_bsp

# LK passes force_normal_boot at runtime. Never bake it into the cmdline.
ifneq ($(wildcard $(DEVICE_PATH)/.q20-aonly),)
AB_OTA_UPDATER := false
BOARD_RECOVERYIMAGE_PARTITION_SIZE := 33554432
BOARD_USES_FULL_RECOVERY_IMAGE := true
# Nominal 3.5 GiB for the build graph only. Read the actual layout from liblp.
BOARD_SUPER_PARTITION_SIZE := 3758096384
BOARD_MAIN_SIZE := 3755999232
OF_QUICK_BACKUP_LIST := /boot;/recovery;/dtbo;
else
BOARD_USES_RECOVERY_AS_BOOT := true
AB_OTA_UPDATER := true
AB_OTA_PARTITIONS := boot dtbo system vendor product vbmeta vbmeta_system vbmeta_vendor
BOARD_USES_METADATA_PARTITION := true
BOARD_SUPER_PARTITION_SIZE := 6442450944
BOARD_MAIN_SIZE := 6440353792
TW_INCLUDE_FASTBOOTD := true
ifneq ($(wildcard $(DEVICE_PATH)/.q20-fbe),)
TW_INCLUDE_CRYPTO := true
TW_RECOVERY_ADDITIONAL_RELINK_LIBRARY_FILES = $(addprefix $(TARGET_OUT_SHARED_LIBRARIES)/,libsysutils.so dropboxmanager_aidl-cpp.so)
TW_RECOVERY_ADDITIONAL_RELINK_BINARY_FILES = $(TARGET_OUT_VENDOR_EXECUTABLES)/hw/android.hardware.security.keymint-service
endif
OF_QUICK_BACKUP_LIST := /boot;/dtbo;
endif
BOARD_BOOTIMAGE_PARTITION_SIZE := 33554432
BOARD_BOOT_HEADER_VERSION := 2
BOARD_KERNEL_PAGESIZE := 2048
BOARD_KERNEL_BASE := 0x40000000
BOARD_KERNEL_CMDLINE := bootopt=64S3,32N2,64N2
BOARD_MKBOOTIMG_ARGS := --header_version 2 --kernel_offset 0x80000     --ramdisk_offset 0x15000000 --tags_offset 0x14000000     --dtb_offset 0x14000000 --dtb $(DEVICE_PATH)/prebuilt/dtb
TARGET_PREBUILT_KERNEL := $(DEVICE_PATH)/prebuilt/Image.gz
BOARD_RAMDISK_USE_LZ4 := false

BOARD_SUPER_PARTITION_GROUPS := main
BOARD_MAIN_PARTITION_LIST := system vendor product
TARGET_COPY_OUT_VENDOR := vendor
TARGET_COPY_OUT_PRODUCT := product
BOARD_SYSTEMIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_VENDORIMAGE_FILE_SYSTEM_TYPE := ext4
BOARD_PRODUCTIMAGE_FILE_SYSTEM_TYPE := ext4
TARGET_USERIMAGES_USE_EXT4 := true
TARGET_RECOVERY_FSTAB := $(DEVICE_PATH)/recovery.fstab
# Only the recovery fstab knows which metadata directory belongs to this ROM.
TW_SKIP_ADDITIONAL_FSTAB := true

TW_THEME := portrait_hdpi
TW_DEFAULT_LANGUAGE := zh_CN
TARGET_SCREEN_WIDTH := 1200
TARGET_SCREEN_HEIGHT := 1920
# mtkfb page 0 corrupts on this panel. Keep the original colour order and
# submit page 1 at yoffset 1920 on every frame (fox-16-fbdev.patch).
TARGET_RECOVERY_PIXEL_FORMAT := BGRA_8888
RECOVERY_GRAPHICS_FORCE_SINGLE_BUFFER := true
TW_BRIGHTNESS_PATH := "/sys/class/leds/lcd-backlight/brightness"
TW_MAX_BRIGHTNESS := 255
TW_DEFAULT_BRIGHTNESS := 128
TW_USE_LEGACY_BATTERY_SERVICES := true
TW_NO_HAPTICS := true
TW_NO_CPU_TEMP := true
TW_EXCLUDE_DEFAULT_USB_INIT := true
ifeq ($(wildcard $(DEVICE_PATH)/.q20-fbe),)
TW_EXCLUDE_MTP := true
endif
TW_NO_USB_STORAGE := true
TW_INCLUDE_LPTOOLS := true
TW_EXCLUDE_LPDUMP := true
TW_NO_FLASH_CURRENT_TWRP := true
TW_EXCLUDE_APEX := true
TW_EXCLUDE_BASH := true
TW_EXCLUDE_NANO := true
TW_EXCLUDE_TZDATA := true
TW_EXCLUDE_ZIP := true
TW_EXCLUDE_BZIP2 := true
TW_NO_EXFAT := true
OF_SCREEN_H := 1920

# The A16 adbd executable already embeds its server and service code.
# Stock e2fsck is static. Don't ship a second libc for first-stage init,
# or the Keystore CLI.
BOARD_RECOVERY_IMAGE_PREPARE += rm -f \
    $(TARGET_RECOVERY_ROOT_OUT)/system/bin/keystore_cli_v2 \
    $(addprefix $(TARGET_RECOVERY_ROOT_OUT)/system/lib64/,$(if $(filter true,$(TW_INCLUDE_CRYPTO)),,libchrome.so libtwrpmtp-ffs.so) \
        libadbd.so libadbd_services.so libadbconnection_server.so libapp_processes_protos_lite.so) \
    $(TARGET_RECOVERY_ROOT_OUT)/first_stage_ramdisk/system/lib64/*.so;
