// Q20 installer media: never write the running slot, vbmeta or slot metadata directly.
#include "install_slot.h"
#include "ota_probe.h"
#include "patch_boot.h"

#include <BootControlClient.h>
#include <android-base/file.h>
#include <android-base/properties.h>
#include <android-base/unique_fd.h>
#include <fcntl.h>
#include <linux/fs.h>
#include <openssl/sha.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>
#include <zlib.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <utility>

using android::base::GetProperty;
using android::base::ReadFileToString;
using android::base::unique_fd;
using android::hal::BootControlClient;
using q20::Control;

namespace {
constexpr size_t kSize = 32u << 20;
constexpr const char* kAssets = "/q20-install";
constexpr const char* kKeep = "/q20-keep";
constexpr const char* kPara = "/dev/block/by-name/para";

// The UI reads a language resource ID from stdout. Leave technical details
// on stderr (/tmp/recovery.log), not on the installation result screen.
int fail(const char* message, const char* reason = nullptr) {
    fprintf(stderr, "Q20: %s\n", message);
    if (reason) fputs(reason, stdout);
    return 1;
}

std::string sha(const std::string& data) {
    unsigned char hash[SHA256_DIGEST_LENGTH];
    SHA256(reinterpret_cast<const unsigned char*>(data.data()), data.size(), hash);
    char hex[2 * sizeof(hash) + 1];
    for (size_t i = 0; i < sizeof(hash); ++i) snprintf(hex + 2*i, 3, "%02x", hash[i]);
    return hex;
}

bool read_image(int fd, std::string* data) {
    data->resize(kSize);
    return android::base::ReadFullyAtOffset(fd, data->data(), data->size(), 0);
}

bool matches(int fd, const std::string& data) {
    char block[65536];
    for (size_t pos = 0; pos < data.size(); pos += sizeof(block)) {
        if (!android::base::ReadFullyAtOffset(fd, block, sizeof(block), pos) ||
            memcmp(block, data.data() + pos, sizeof(block))) return false;
    }
    return true;
}

bool create_image(const char* path, const std::string& data) {
    unique_fd fd(open(path, O_RDWR | O_CREAT | O_CLOEXEC | O_EXCL | O_NOFOLLOW, 0600));
    if (fd < 0) return false;
    if (data.size() == kSize && android::base::WriteFully(fd, data.data(), data.size()) &&
        !fsync(fd) && matches(fd, data)) return true;
    unlink(path);
    return false;
}

bool partition(int fd, const char* part, const char* start, uint64_t expected) {
    struct stat st;
    uint64_t size;
    if (fd < 0 || fstat(fd, &st) || !S_ISBLK(st.st_mode) || ioctl(fd, BLKGETSIZE64, &size) ||
        size != expected) return false;
    const auto sys = "/sys/dev/block/" + std::to_string(major(st.st_rdev)) + ":" +
                     std::to_string(minor(st.st_rdev));
    std::string event, first;
    return ReadFileToString(sys + "/uevent", &event) &&
           event.find(std::string("\nPARTNAME=") + part + "\n") != std::string::npos &&
           ReadFileToString(sys + "/start", &first) && first == start;
}

// The MTK 1.1 HAL has no getActiveBootSlot. Check the real control record, not
// the running slot (unchanged until reboot) or the UI's partition override.
bool control(int fd, Control* data) {
    if (!android::base::ReadFullyAtOffset(fd, data->data(), data->size(), 0)) return false;
    const auto* p = data->data() + 2048;
    uint32_t stored;
    memcpy(&stored, p + 28, sizeof(stored));
    return !memcmp(p + 4, "BCAB", 4) && p[8] == 1 && (p[9] & 7) == 2 &&
           stored == crc32(0, p, 28) && data->front() == 0;
}

bool power_ok() {
    std::string online, voltage;
    return ReadFileToString("/sys/class/power_supply/usb/online", &online) && online == "1\n" &&
           ReadFileToString("/sys/class/power_supply/battery/voltage_now", &voltage) &&
           strtol(voltage.c_str(), nullptr, 10) >= 3700000;
}

bool running_payload(const q20::BootSlot& running, std::string* xz) {
    struct {
        uint32_t offset, size;
        unsigned char hash[SHA256_DIGEST_LENGTH];
    } loc;
    static_assert(sizeof(loc) == 40);
    unique_fd marker(open("/q20-keep/locator", O_RDONLY | O_CLOEXEC | O_NOFOLLOW));
    if (marker < 0 || !android::base::ReadFully(marker, &loc, sizeof(loc)) ||
        !loc.size || loc.size > (15u << 20) ||
        loc.offset != ((kSize - 69632 - loc.size) & ~size_t(4095))) return false;
    const std::string path = std::string("/dev/block/by-name/") + running.partition;
    unique_fd fd(open(path.c_str(), O_RDONLY | O_CLOEXEC));
    if (!partition(fd, running.partition, running.start, kSize)) return false;
    xz->resize(loc.size);
    if (!android::base::ReadFullyAtOffset(fd, xz->data(), loc.size, loc.offset)) return false;
    unsigned char hash[SHA256_DIGEST_LENGTH];
    SHA256(reinterpret_cast<const unsigned char*>(xz->data()), xz->size(), hash);
    return !memcmp(hash, loc.hash, sizeof(hash));
}

bool assets_ok(const std::string& dir) {
    std::string expected, contents;
    if (!ReadFileToString(dir + "/SHA256SUMS", &expected)) return false;
    std::string actual;
    for (const char* file : {"init", "recovery.cpio.xz", "testkey.pem", "testkey.avbpubkey"}) {
        if (dir == kKeep && !strcmp(file, "recovery.cpio.xz")) continue;
        if (!ReadFileToString(dir + "/" + file, &contents)) return false;
        actual += sha(contents) + "  " + file + "\n";
    }
    return actual == expected;
}

int install(const char* confirmed, const char* zip_dir = nullptr, const char* ota_hash = nullptr) {
    const char* assets = zip_dir ? zip_dir : kAssets;
    if (getuid() || GetProperty("ro.product.device", "") != "q20" ||
        GetProperty("ro.boot.verifiedbootstate", "") != "orange" ||
        GetProperty("init.svc.recovery", "") != "running" ||
        GetProperty("init.svc.boot-hal-1-1", "") != "running")
        return fail("Use unlocked Q20 installer recovery with a working Boot HAL", "q20_unavailable");
    unique_fd lock(open("/tmp", O_RDONLY | O_DIRECTORY | O_CLOEXEC));
    if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB)) return fail("Installer is busy", "q20_busy");
    if (!power_ok()) return fail("USB disconnected or battery below 3.7 V", "q20_charge");
    if (!assets_ok(assets)) return fail("Damaged installation files", "q20_bad_files");
    auto hal = BootControlClient::WaitForService();
    if (!hal || hal->GetNumSlots() != 2) return fail("Cannot determine A/B layout", "q20_slot_error");
    const auto resolve = [&]() {
        return q20::install_target(GetProperty("ro.boot.slot_suffix", ""),
                                   hal->GetCurrentSlot(), confirmed);
    };
    const auto* slot = resolve();
    if (!slot || hal->GetSuffix(0) != q20::slots[0].suffix || hal->GetSuffix(1) != q20::slots[1].suffix)
        return fail("Unknown slot or conflicting boot property, HAL and confirmation", "q20_slot_error");
    const int next = slot->index;
    const std::string name = slot->partition;
    const std::string path = "/dev/block/by-name/" + name;
    fprintf(stderr, "Running %s; target %s\n", q20::slots[1 - next].label, name.c_str());
    Control before, after;
    std::string source, candidate, error;
    bool staged = false;
    const auto eligible = [&]() {
        auto bootable = hal->IsSlotBootable(next);
        auto successful = hal->IsSlotMarkedSuccessful(next);
        if (!bootable || !successful) return false;
        if (!zip_dir) return *bootable && *successful;
        if (!hal->IsSlotMarkedSuccessful(1 - next).value_or(false) ||
            !hal->IsSlotBootable(1 - next).value_or(false)) return false;
        if (ota_hash) return q20::new_rom_target(before, *slot, *bootable, *successful, false);
        std::string receipt;
        staged = ReadFileToString("/tmp/q20-new-boot", &receipt);
        if (!staged && errno != ENOENT) return false;
        if (staged && receipt != name + " " + sha(source) + "\n") return false;
        return q20::new_rom_target(before, *slot, *bootable, *successful, staged);
    };
    const auto no_update = [&]() {
        return hal->getSnapshotMergeStatus() == BootControlClient::MergeStatus::NONE;
    };
    if (!no_update()) return fail("Pending or unknown OTA state", "q20_update");
    unique_fd para(open(kPara, O_RDONLY | O_CLOEXEC));
    unique_fd input(open(path.c_str(), O_RDONLY | O_CLOEXEC));
    if (!partition(para, "para", "2112\n", 524288) || !control(para, &before) ||
        !partition(input, slot->partition, slot->start, kSize))
        return fail("Unexpected Q20 partition layout or pending boot command", "q20_slot_error");
    if (!read_image(input, &source)) return fail("Cannot read target boot partition", "q20_read_error");
    input.reset();
    if (!eligible()) return fail("Target slot or ROM receipt mismatch", "q20_not_bootable");
    const auto source_hash = sha(source);
    fprintf(stderr, "%s SHA256: %s\n", name.c_str(), source_hash.c_str());
    std::string xz;
    if (ota_hash) {
        if (source_hash != ota_hash)
            return fail("Boot does not match the OTA manifest", "q20_incompatible");
        if (assets == kKeep && !running_payload(q20::slots[1-next], &xz))
            return fail("Running recovery payload changed", "q20_bad_files");
    }
    if (!q20::PatchBoot(source, assets, &candidate, &error, std::move(xz), ota_hash != nullptr))
        return fail(error.c_str(), "q20_incompatible");
    if (candidate.size() != kSize || candidate == source)
        return fail("Invalid patch result", "q20_incompatible");
    fprintf(stderr, "Signed with AOSP test key. New %s SHA256: %s\n", name.c_str(), sha(candidate).c_str());
    unique_fd target(open(path.c_str(), O_RDWR | O_CLOEXEC | O_EXCL));
    if (!partition(target, slot->partition, slot->start, kSize) || !matches(target, source) ||
        !control(para, &after) || after != before || resolve() != slot || !eligible())
        return fail("Target changed; no write performed", "q20_slot_error");
    if (!power_ok()) return fail("Power changed; no write performed", "q20_charge");
    if (!no_update()) return fail("OTA state changed; no write performed", "q20_update");
    if (!android::base::WriteFullyAtOffset(target, candidate.data(), candidate.size(), 0) ||
        fsync(target) || ioctl(target, BLKFLSBUF) || !matches(target, candidate))
        return fail("Write or readback failed; slot not changed", "q20_write_error");
    target.reset();
    if (!control(para, &after) || after != before || resolve() != slot || !eligible() || !no_update())
        return fail("Slot state changed during write", "q20_activation_error");
    if (zip_dir) {
        fprintf(stderr, "%s verified; leaving slot selection to ROM installer.\n", name.c_str());
        fputs(staged ? "q20_staged" : "q20_selected", stdout);
        return 0;
    }
    if (!hal->SetActiveBootSlot(next).success || !control(para, &after) ||
        !q20::selected_for_next_boot(after, *slot) || !hal->IsSlotBootable(next).value_or(false))
        return fail("Image verified but slot selection NOT confirmed", "q20_activation_error");
    fprintf(stderr, "%s verified; next boot %s. Running recovery remains %s.\n",
           name.c_str(), slot->label, q20::slots[1 - next].label);
    return 0;
}
}  // namespace

int main(int argc, char** argv) {
    if (argc == 3 && !strcmp(argv[1], "--probe-ota")) {
        const auto hash = q20::OtaBootHash(argv[2]);
        if (hash.empty()) return 1;
        fputs(hash.c_str(), stdout);
        return 0;
    }
    if (argc == 4 && !strcmp(argv[1], "--retain")) {
        const char* dir = access("/q20-keep/locator", R_OK) == 0 ? kKeep : kAssets;
        return install(argv[2], dir, argv[3]);
    }
    if (argc == 3 && !strcmp(argv[1], "--install")) return install(argv[2]);
    if (argc == 4 && !strcmp(argv[1], "--after-rom")) return install(argv[2], argv[3]);
    if (argc != 4 || strcmp(argv[1], "--patch"))
        return fail("Usage: install --install SLOT | --after-rom SLOT DIR | --patch INPUT OUTPUT | --probe-ota ZIP | --retain SLOT BOOT_SHA256");
    // Offline file mode never selects a slot or opens any partition for writing.
    unique_fd fd(open(argv[2], O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK));
    struct stat st;
    std::string source, output, error;
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size != off_t(kSize) ||
        !read_image(fd, &source) || !assets_ok(kAssets)) return fail("Invalid input or installer assets");
    if (!q20::PatchBoot(source, kAssets, &output, &error)) return fail(error.c_str());
    return create_image(argv[3], output) ? 0 : fail("Cannot create verified output file");
}
