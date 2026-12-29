DEVICE_PATH := device/huaruian/q20

$(call inherit-product, $(SRC_TARGET_DIR)/product/core_64_bit_only.mk)
$(call inherit-product, $(SRC_TARGET_DIR)/product/base.mk)
ifeq ($(wildcard $(DEVICE_PATH)/.q20-aonly),)
$(call inherit-product, $(SRC_TARGET_DIR)/product/virtual_ab_ota.mk)
PRODUCT_PACKAGES += fastbootd update_engine_sideload
endif
$(call inherit-product, vendor/twrp/config/common.mk)

PRODUCT_NAME := twrp_q20
PRODUCT_DEVICE := q20
PRODUCT_BRAND := YCXQ
PRODUCT_MANUFACTURER := HuaRuiAn
PRODUCT_MODEL := PF135
PRODUCT_SHIPPING_API_LEVEL := 30
PRODUCT_USE_DYNAMIC_PARTITIONS := true
PRODUCT_OTA_ENFORCE_VINTF_KERNEL_REQUIREMENTS := false

# The normal boot first-stage tree comes from boot_a, not the DSU vendor.
TARGET_RECOVERY_DEVICE_DIRS += $(DEVICE_PATH) $(DEVICE_PATH)/prebuilt
