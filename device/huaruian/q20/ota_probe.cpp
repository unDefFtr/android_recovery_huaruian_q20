#include "ota_probe.h"

#include <android-base/file.h>
#include <android-base/unique_fd.h>
#include <endian.h>
#include <fcntl.h>
#include <openssl/base64.h>
#include <openssl/sha.h>
#include <sys/stat.h>
#include <update_engine/update_metadata.pb.h>
#include <ziparchive/zip_archive.h>

#include <cstring>
#include <memory>
#include <string_view>

namespace q20 {
namespace {
using View = std::string_view;

bool read_text(ZipArchiveHandle zip, View name, std::string* text) {
    ZipEntry64 entry;
    if (FindEntry(zip, name, &entry) || !entry.uncompressed_length || entry.uncompressed_length > 65536)
        return false;
    text->resize(entry.uncompressed_length);
    return !ExtractToMemory(zip, &entry, reinterpret_cast<uint8_t*>(text->data()), text->size());
}

// Reject duplicate or contradictory settings rather than guessing which one
// the updater will use. Metadata and payload_properties are separate files.
bool property(View text, View key, View expected, bool required = true) {
    bool found = false;
    while (!text.empty()) {
        const auto end = text.find('\n');
        auto line = text.substr(0, end);
        if (!line.empty() && line.back() == '\r') line.remove_suffix(1);
        const auto eq = line.find('=');
        if (line.substr(0, eq) == key) {
            if (found || eq == View::npos || line.substr(eq + 1) != expected) return false;
            found = true;
        }
        if (end == View::npos) break;
        text.remove_prefix(end + 1);
    }
    return found || !required;
}
}  // namespace

std::string OtaBootHash(const char* path) {
    android::base::unique_fd fd(open(path, O_RDONLY | O_CLOEXEC | O_NONBLOCK));
    struct stat st;
    if (fd < 0 || fstat(fd, &st) || !S_ISREG(st.st_mode)) return {};
    ZipArchiveHandle zip = nullptr;
    const int rc = OpenArchiveFd(fd, path, &zip, false);
    std::unique_ptr<ZipArchive, decltype(&CloseArchive)> guard(zip, CloseArchive);
    if (rc) return {};
    // Match TWinstall_zip's priority: a legacy updater wins even in a hybrid ZIP.
    ZipEntry64 payload;
    std::string metadata, props;
    if (!FindEntry(zip, "META-INF/com/google/android/update-binary", &payload) ||
        FindEntry(zip, "payload.bin", &payload) || payload.method != kCompressStored ||
        payload.compressed_length != payload.uncompressed_length || payload.uncompressed_length < 24 ||
        !read_text(zip, "META-INF/com/android/metadata", &metadata) || !property(metadata, "ota-type", "AB") ||
        !property(metadata, "ota-wipe", "no", false) || !property(metadata, "ota-downgrade", "no", false) ||
        !read_text(zip, "payload_properties.txt", &props) || !property(props, "POWERWASH", "0", false) ||
        !property(props, "SWITCH_SLOT_ON_REBOOT", "1", false) ||
        !property(props, "FILE_SIZE", std::to_string(payload.uncompressed_length))) return {};

    // Only the fixed CrAU v2 header and bounded manifest, never image blobs.
    uint8_t header[24];
    if (!android::base::ReadFullyAtOffset(fd, header, sizeof(header), payload.offset) ||
        memcmp(header, "CrAU", 4)) return {};
    uint64_t version, length;
    uint32_t signature;
    memcpy(&version, header + 4, 8);
    memcpy(&length, header + 12, 8);
    memcpy(&signature, header + 20, 4);
    length = be64toh(length);
    signature = be32toh(signature);
    if (be64toh(version) != 2 || !length || length > (16u << 20) || !signature ||
        sizeof(header) + length + signature >= payload.uncompressed_length ||
        !property(props, "METADATA_SIZE", std::to_string(sizeof(header) + length))) return {};
    std::string bytes(length, '\0');
    if (!android::base::ReadFullyAtOffset(fd, bytes.data(), bytes.size(), payload.offset + sizeof(header))) return {};
    SHA256_CTX ctx;
    uint8_t digest[SHA256_DIGEST_LENGTH], encoded[45];
    SHA256_Init(&ctx);
    SHA256_Update(&ctx, header, sizeof(header));
    SHA256_Update(&ctx, bytes.data(), bytes.size());
    SHA256_Final(digest, &ctx);
    EVP_EncodeBlock(encoded, digest, sizeof(digest));
    if (!property(props, "METADATA_HASH", reinterpret_cast<const char*>(encoded))) return {};

    chromeos_update_engine::DeltaArchiveManifest manifest;
    if (!manifest.ParseFromString(bytes) || manifest.partial_update() || manifest.minor_version() ||
        !manifest.signatures_size() || manifest.dynamic_partition_metadata().snapshot_enabled() ||
        manifest.dynamic_partition_metadata().vabc_enabled()) return {};
    const auto blobs = payload.uncompressed_length - sizeof(header) - length - signature;
    if (manifest.signatures_offset() >= blobs || manifest.signatures_size() != blobs - manifest.signatures_offset())
        return {};
    std::string result;
    for (const auto& part : manifest.partitions()) {
        if (part.partition_name() != "boot") continue;
        const auto& info = part.new_partition_info();
        if (!result.empty() || !part.operations_size() || info.size() != (32u << 20) ||
            info.hash().size() != SHA256_DIGEST_LENGTH) return {};
        constexpr char hex[] = "0123456789abcdef";
        for (unsigned char c : info.hash()) {
            result += hex[c >> 4];
            result += hex[c & 15];
        }
    }
    return result;
}
}  // namespace q20
