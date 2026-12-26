#include "../device/huaruian/q20/install_slot.h"

#include <cassert>

int main() {
    using namespace q20;
    const BootSlot* a = install_target("_b", 1, "A");
    const BootSlot* b = install_target("_a", 0, "B");
    assert(a && a->index == 0 && std::string_view(a->partition) == "boot_a");
    assert(b && b->index == 1 && std::string_view(b->partition) == "boot_b");
    assert(std::string_view(a->start) == "1069056\n");
    assert(std::string_view(b->start) == "1691648\n");
    for (auto confirmation : {"A", "B"}) {
        assert(!install_target("_a", 1, confirmation));
        assert(!install_target("_b", 0, confirmation));
        assert(!install_target("", 0, confirmation));
        assert(!install_target("_c", 1, confirmation));
        assert(!install_target("_a", -1, confirmation));
        assert(!install_target("_b", 2, confirmation));
    }
    assert(!install_target("_a", 0, "A"));
    assert(!install_target("_b", 1, "B"));
    assert(!install_target("_a", 0, ""));

    Control record{};
    for (auto target : {a, b}) {
        auto i = target == a ? 2060 : 2062;
        auto j = target == a ? 2062 : 2060;
        record[i] = 0xef;  // priority 15, six attempts, marked successful
        record[j] = 0x1e;
        assert(selected_for_next_boot(record, *target));
        assert(!new_rom_target(record, *target, true, true, false));
        record[i] &= 0x7f;
        assert(new_rom_target(record, *target, true, false, false));
        assert(!new_rom_target(record, *target, true, false, true));
        assert(!new_rom_target(record, *target, false, false, false));
        assert(new_rom_target(record, *target, false, false, true));
        assert(!new_rom_target(record, *target, false, true, true));
        assert(!selected_for_next_boot(record, target == a ? *b : *a));
        record[i + 1] = 1;
        assert(!selected_for_next_boot(record, *target));
        record[i + 1] = 0;
        record[i] = 0x0f;
        assert(!selected_for_next_boot(record, *target));
        record[i] = record[j];
        assert(!selected_for_next_boot(record, *target));
        assert(!new_rom_target(record, *target, true, false, false));
    }
}
