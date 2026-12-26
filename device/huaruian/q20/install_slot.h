#pragma once

#include <array>
#include <string_view>

namespace q20 {

using Control = std::array<unsigned char, 4096>;

struct BootSlot {
    int index;
    const char* suffix;
    const char* label;
    const char* partition;
    const char* start;  // sysfs sectors (512 bytes)
};

inline constexpr BootSlot slots[] = {
    {0, "_a", "A", "boot_a", "1069056\n"},
    {1, "_b", "B", "boot_b", "1691648\n"},
};

// The confirmation is a cross-check, never a user-selectable write target.
inline const BootSlot* install_target(std::string_view boot_suffix, int hal_slot,
                                      std::string_view confirmed) {
    if (hal_slot != 0 && hal_slot != 1) return nullptr;
    const auto& other = slots[1 - hal_slot];
    if (boot_suffix != slots[hal_slot].suffix || confirmed != other.label) return nullptr;
    return &other;
}

// Q20 uses bootloader_control v1 at offset 2048, with two bytes per slot.
// Call only after validating the magic, version, number of slots and CRC.
inline bool selected_for_next_boot(const Control& data, const BootSlot& target) {
    const auto* info = data.data() + 2048 + 12;
    const auto* next = info + 2 * target.index;
    const auto* running = info + 2 * (1 - target.index);
    return (next[0] & 15) > (running[0] & 15) && (next[0] & 0x70) && !(next[1] & 1);
}

// A completed A/B OTA normally selects the new, not-yet-successful slot.
// A staged ROM can instead leave it disabled and identify the verified boot
// in a volatile receipt. Never infer a target from an unsuccessful slot alone.
inline bool new_rom_target(const Control& data, const BootSlot& target,
                           bool bootable, bool successful, bool receipt) {
    if (successful) return false;
    if (receipt) return !bootable;
    return bootable && selected_for_next_boot(data, target);
}

}  // namespace q20
