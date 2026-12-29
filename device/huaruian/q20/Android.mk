# OrangeFox's relink_libraries makes its inputs order-only dependencies.
# Re-stage device-specific libraries after an incremental build.
ifeq ($(TARGET_DEVICE),q20)
$(TARGET_RECOVERY_ROOT_OUT)/relink_libraries-timestamp: $(TARGET_OUT_SHARED_LIBRARIES)/libminuitwrp.so
ifeq ($(TW_INCLUDE_CRYPTO),true)
$(TARGET_RECOVERY_ROOT_OUT)/relink_libraries-timestamp: $(TARGET_OUT_SHARED_LIBRARIES)/libtwrpmtp-ffs.so
endif
endif
