# OrangeFox's relink_libraries makes its inputs order-only dependencies.
# Re-stage the fbdev implementation when the device's display flags change.
ifeq ($(TARGET_DEVICE),q20)
$(TARGET_RECOVERY_ROOT_OUT)/relink_libraries-timestamp: $(TARGET_OUT_SHARED_LIBRARIES)/libminuitwrp.so
endif
