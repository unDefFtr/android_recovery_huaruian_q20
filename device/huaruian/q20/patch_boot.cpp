// Device counterpart of patch_boot.py. No partition I/O, no changes to AVB policy.
#include "patch_boot.h"

#include <android-base/file.h>
#include <elf.h>
#include <endian.h>
#include <libavb/libavb.h>
#include <openssl/evp.h>
#include <openssl/pem.h>
#include <openssl/sha.h>
#include <sys/stat.h>
#include <zlib.h>

#include <charconv>
#include <cstdio>
#include <cstring>
#include <string_view>

namespace q20 {
namespace {
using View = std::string_view;
constexpr size_t kPage = 2048, kSize = 32u << 20, kReserve = 69632;
constexpr size_t kRamdiskLimit = 15u << 20, kCpioLimit = 80u << 20;
size_t align(size_t n, size_t a = kPage) { return (n + a - 1) & ~(a - 1); }
const uint8_t* bytes(View s) { return reinterpret_cast<const uint8_t*>(s.data()); }

// boot-v2 and the selector locator are little endian on ARM64.
template <typename T> T load(View s, size_t pos) {
    T value;
    memcpy(&value, s.data() + pos, sizeof(value));
    return value;
}

bool elf(View data, bool dynamic_ok) {
    if (data.size() < sizeof(Elf64_Ehdr)) return false;
    auto h = load<Elf64_Ehdr>(data, 0);
    if (memcmp(h.e_ident, "\x7f" "ELF\x02\x01", 6) || h.e_machine != EM_AARCH64 ||
        h.e_phentsize != sizeof(Elf64_Phdr) || h.e_phoff > data.size() ||
        h.e_phnum > (data.size() - h.e_phoff) / sizeof(Elf64_Phdr)) return false;
    bool loaded = false;
    for (size_t i = 0; i < h.e_phnum; ++i) {
        auto ph = load<Elf64_Phdr>(data, h.e_phoff + i * sizeof(Elf64_Phdr));
        if (!dynamic_ok && ph.p_type == PT_INTERP) return false;
        loaded |= ph.p_type == PT_LOAD;
    }
    return loaded;
}

bool gzip(View src, std::string* dst, bool compress) {
    z_stream z{};
    int rc = compress ? deflateInit2(&z, 9, Z_DEFLATED, 31, 8, Z_DEFAULT_STRATEGY)
                      : inflateInit2(&z, 31);
    if (rc != Z_OK) return false;
    z.next_in = const_cast<Bytef*>(bytes(src));
    z.avail_in = src.size();
    char block[65536];
    do {
        z.next_out = reinterpret_cast<Bytef*>(block);
        z.avail_out = sizeof(block);
        rc = compress ? deflate(&z, Z_FINISH) : inflate(&z, Z_NO_FLUSH);
        dst->append(block, sizeof(block) - z.avail_out);
    } while (rc == Z_OK && dst->size() <= kCpioLimit);
    bool complete = rc == Z_STREAM_END && !z.avail_in && dst->size() <= kCpioLimit;
    if (compress) deflateEnd(&z); else inflateEnd(&z);
    return complete;
}

void record(std::string& out, const char* name, unsigned mode, View data = {},
            unsigned uid = 0, unsigned gid = 0, unsigned mtime = 0) {
    char h[111];
    snprintf(h, sizeof(h), "070701%08x%08x%08x%08x%08x%08x%08x%08x%08x%08x%08x%08x%08x",
             1u, mode, uid, gid, 1u, mtime, unsigned(data.size()), 0u, 0u, 0u, 0u,
             unsigned(strlen(name) + 1), 0u);
    out.append(h, 110).append(name, strlen(name) + 1);
    out.resize(align(out.size(), 4));
    out.append(data);
    out.resize(align(out.size(), 4));
}

// Walk newc boundaries, not substrings inside executables. The original gzip
// remains untouched; only init is copied into the additional cpio member.
bool append_original(View archive, std::string* overlay) {
    bool dev = false, proc = false, sys = false, seen = false, link = false, target = false;
    while (archive.size() >= 110 && archive.substr(0, 6) == "070701") {
        unsigned f[13];
        const char* p = archive.data() + 6;
        for (auto& field : f) {
            auto parsed = std::from_chars(p, p + 8, field, 16);
            if (parsed.ec != std::errc() || parsed.ptr != p + 8) return false;
            p += 8;
        }
        if (f[11] < 2 || f[11] > 4096) return false;
        size_t start = align(110 + f[11], 4), end = align(start + f[6], 4);
        if (end > archive.size() || archive[110 + f[11] - 1]) return false;
        auto name = archive.substr(110, f[11] - 1), data = archive.substr(start, f[6]);
        archive.remove_prefix(end);
        if (name == "TRAILER!!!") {
            return data.empty() && archive.find_first_not_of('\0') == View::npos &&
                   dev && proc && sys && seen && (!link || target);
        }
        if (name.find('\0') != View::npos) return false;
        for (size_t i = 0; i <= name.size();) {
            auto slash = name.find('/', i);
            auto part = name.substr(i, slash - i);
            if (part.empty() || part == "." || part == "..") return false;
            if (slash == View::npos) break;
            i = slash + 1;
        }
        auto first = name.substr(0, name.find('/'));
        for (auto conflict : {".q20-init", ".q20-fox", "q20-recovery-root", "q20-install",
                              "recovery.cpio.xz", ".backup", ".magisk", "magisk", "init.magisk.rc",
                              "overlay.d", "twres"}) if (first == conflict) return false;
        if (name == "dev" || name == "proc" || name == "sys") {
            if (!S_ISDIR(f[1])) return false;
            dev |= name == "dev";
            proc |= name == "proc";
            sys |= name == "sys";
        } else if (name == "system/bin/init") {
            if (target || !S_ISREG(f[1]) || !(f[1] & 0111) || !elf(data, true)) return false;
            target = true;
        } else if (name == "init") {
            if (seen || f[4] != 1) return false;
            seen = true;
            link = S_ISLNK(f[1]);
            if (link ? data != "/system/bin/init" :
                (!S_ISREG(f[1]) || !(f[1] & 0111) || !elf(data, false))) return false;
            record(*overlay, ".q20-init", f[1], data, f[2], f[3], f[5]);
        }
    }
    return false;
}

struct AvbLayout {
    AvbFooter footer{};
    AvbVBMetaImageHeader header{};
    const AvbHashDescriptor* hash = nullptr;
    View salt, digest;
};

bool descriptor(const AvbDescriptor* raw, void* context) {
    auto& avb = *static_cast<AvbLayout*>(context);
    AvbDescriptor d;
    if (!avb_descriptor_validate_and_byteswap(raw, &d)) return false;
    size_t length = sizeof(d) + d.num_bytes_following;
    if (d.tag == AVB_DESCRIPTOR_TAG_PROPERTY) {
        AvbPropertyDescriptor prop;
        return length >= sizeof(prop) && avb_property_descriptor_validate_and_byteswap(
                reinterpret_cast<const AvbPropertyDescriptor*>(raw), &prop);
    }
    if (d.tag != AVB_DESCRIPTOR_TAG_HASH || avb.hash || length < sizeof(AvbHashDescriptor)) return false;
    avb.hash = reinterpret_cast<const AvbHashDescriptor*>(raw);
    AvbHashDescriptor hash;
    if (!avb_hash_descriptor_validate_and_byteswap(avb.hash, &hash) || hash.flags ||
        hash.image_size != avb.footer.original_image_size || hash.partition_name_len != 4 ||
        hash.digest_len != SHA256_DIGEST_LENGTH || memcmp(hash.hash_algorithm, "sha256", 7)) return false;
    View tail(reinterpret_cast<const char*>(avb.hash + 1), length - sizeof(hash));
    if (tail.size() < 4ULL + hash.salt_len + hash.digest_len || tail.substr(0, 4) != "boot") return false;
    avb.salt = tail.substr(4, hash.salt_len);
    avb.digest = tail.substr(4 + hash.salt_len, hash.digest_len);
    return true;
}

std::string digest(View a, View b) {
    SHA256_CTX ctx;
    SHA256_Init(&ctx);
    SHA256_Update(&ctx, a.data(), a.size());
    SHA256_Update(&ctx, b.data(), b.size());
    unsigned char hash[SHA256_DIGEST_LENGTH];
    SHA256_Final(hash, &ctx);
    return {reinterpret_cast<const char*>(hash), sizeof(hash)};
}

bool verify(View image, AvbLayout* avb, View expected_key = {}) {
    auto& f = avb->footer;
    auto& h = avb->header;
    auto raw = load<AvbFooter>(image, kSize - sizeof(f));
    if (!avb_footer_validate_and_byteswap(&raw, &f) || f.vbmeta_offset % 4096 ||
        f.original_image_size > f.vbmeta_offset || f.vbmeta_offset > kSize - sizeof(f) ||
        f.vbmeta_size > kSize - sizeof(f) - f.vbmeta_offset || f.vbmeta_size < sizeof(h)) return false;
    const auto vb = image.substr(f.vbmeta_offset, f.vbmeta_size);
    const auto end = f.vbmeta_offset + vb.size();
    if (image.substr(f.original_image_size, f.vbmeta_offset - f.original_image_size).find_first_not_of('\0') != View::npos ||
        image.substr(end, kSize - sizeof(f) - end).find_first_not_of('\0') != View::npos) return false;
    const uint8_t* key = nullptr;
    size_t key_size = 0;
    if (avb_vbmeta_image_verify(bytes(vb), vb.size(), &key, &key_size) != AVB_VBMETA_VERIFY_RESULT_OK ||
        key_size != 520 || (!expected_key.empty() && View(reinterpret_cast<const char*>(key), key_size) != expected_key)) return false;
    avb_vbmeta_image_header_to_host_byte_order(reinterpret_cast<const AvbVBMetaImageHeader*>(vb.data()), &h);
    if (h.algorithm_type != AVB_ALGORITHM_TYPE_SHA256_RSA2048 || h.required_libavb_version_minor ||
        h.public_key_metadata_size || h.hash_size != 32 || h.signature_size != 256 ||
        h.authentication_data_block_size != 320 || h.hash_offset != 0 || h.signature_offset != 32 ||
        h.auxiliary_data_block_size != vb.size() - sizeof(h) - h.authentication_data_block_size ||
        !avb_descriptor_foreach(bytes(vb), vb.size(), descriptor, avb) || !avb->hash) return false;
    return digest(avb->salt, image.substr(0, f.original_image_size)) == avb->digest;
}

// Reuse the verified AVB metadata, including properties, salt, rollback index
// and flags. Only the image size, image hash, public key and authentication change.
bool sign(View source, const AvbLayout& avb, const std::string& assets, std::string* out) {
    std::string pub, pem;
    if (!android::base::ReadFileToString(assets + "/testkey.avbpubkey", &pub) || pub.size() != 520 ||
        !android::base::ReadFileToString(assets + "/testkey.pem", &pem)) return false;
    const auto& h = avb.header;
    auto f = avb.footer;
    const size_t size = out->size(), off = align(size, 4096);
    if (off + f.vbmeta_size > kSize - 4096) return false;
    out->resize(kSize);
    char* vb = out->data() + off;
    memcpy(vb, source.data() + f.vbmeta_offset, f.vbmeta_size);
    const auto* old = source.data() + f.vbmeta_offset;
    auto* hash = reinterpret_cast<AvbHashDescriptor*>(vb + (reinterpret_cast<const char*>(avb.hash) - old));
    hash->image_size = htobe64(size);
    auto value = digest(avb.salt, View(*out).substr(0, size));
    memcpy(vb + (avb.digest.data() - old), value.data(), value.size());
    char* auth = vb + sizeof(h);
    char* aux = auth + h.authentication_data_block_size;
    memcpy(aux + h.public_key_offset, pub.data(), pub.size());
    View header(vb, sizeof(h)), extra(aux, h.auxiliary_data_block_size);
    memcpy(auth, digest(header, extra).data(), h.hash_size);
    bssl::UniquePtr<BIO> bio(BIO_new_mem_buf(pem.data(), pem.size()));
    if (!bio) return false;
    bssl::UniquePtr<EVP_PKEY> key(PEM_read_bio_PrivateKey(bio.get(), nullptr, nullptr, nullptr));
    bssl::UniquePtr<EVP_MD_CTX> ctx(EVP_MD_CTX_new());
    size_t len = h.signature_size;
    if (!key || !ctx || !EVP_DigestSignInit(ctx.get(), nullptr, EVP_sha256(), nullptr, key.get()) ||
        !EVP_DigestSignUpdate(ctx.get(), header.data(), header.size()) ||
        !EVP_DigestSignUpdate(ctx.get(), extra.data(), extra.size()) ||
        !EVP_DigestSignFinal(ctx.get(), reinterpret_cast<uint8_t*>(auth + h.signature_offset), &len) ||
        len != h.signature_size) return false;
    auto footer = load<AvbFooter>(source, kSize - sizeof(AvbFooter));
    footer.original_image_size = htobe64(size);
    footer.vbmeta_offset = htobe64(off);
    memcpy(out->data() + kSize - sizeof(footer), &footer, sizeof(footer));
    AvbLayout check;
    return verify(*out, &check, pub);
}

bool valid_cmdline(View image) {
    std::string cmd(image.data() + 64, strnlen(image.data() + 64, 512));
    cmd.append(image.data() + 608, strnlen(image.data() + 608, 1024));
    View rest(cmd);
    while (!rest.empty()) {
        auto end = rest.find_first_of(" \n\t\r");
        auto token = rest.substr(0, end);
        auto key = token.substr(0, token.find('='));
        for (auto bad : {"init", "rdinit", "twrpfastboot", "androidboot.force_normal_boot",
                         "androidboot.slot_suffix", "skip_initramfs"}) if (key == bad) return false;
        if (end == View::npos) break;
        rest.remove_prefix(end + 1);
    }
    return true;
}
}  // namespace

bool PatchBoot(const std::string& source, const std::string& assets,
               std::string* result, std::string* error, std::string xz, bool same_key) {
    const View image(source);
    auto fail = [error](const char* why) { *error = why; return false; };
    if (image.size() != kSize || image.substr(0, 8) != "ANDROID!") return fail("Not a Q20 boot image");
    auto word = [&](size_t at) { return load<uint32_t>(image, at); };
    if (word(40) != 2 || word(1644) != 1660 || word(36) != kPage || word(12) != 0x40080000 ||
        word(20) != 0x55000000 || word(32) != 0x54000000 || load<uint64_t>(image, 1652) != 0x54000000 ||
        word(24) || word(1632) || load<uint64_t>(image, 1636) || !valid_cmdline(image))
        return fail("Unsupported boot layout or cmdline");
    AvbLayout avb;
    std::string expected_key;
    if (same_key && (!android::base::ReadFileToString(assets + "/testkey.avbpubkey", &expected_key) ||
                     expected_key.size() != 520)) return fail("Missing OTA boot key");
    if (!verify(image, &avb, expected_key)) return fail("Input boot AVB validation failed");
    size_t k = word(8), r = word(16), dt = word(1648);
    size_t rd = kPage + align(k), table = rd + align(r);
    if (!k || !r || r > kRamdiskLimit || dt < 32 || table + align(dt) != avb.footer.original_image_size ||
        image.substr(table, 4) != "\xd7\xb7\xab\x1e" ||
        image.substr(rd+r, table-rd-r).find_first_not_of('\0') != View::npos ||
        image.substr(table+dt, align(dt)-dt).find_first_not_of('\0') != View::npos)
        return fail("Unexpected components or image already patched");
    std::string loader;
    if (!android::base::ReadFileToString(assets + "/init", &loader) || !elf(loader, false) ||
        (xz.empty() && !android::base::ReadFileToString(assets + "/recovery.cpio.xz", &xz)) ||
        xz.empty() || xz.size() > kRamdiskLimit) return fail("Invalid recovery assets");
    std::string overlay, member;
    record(overlay, "init", 0100750, loader);
    {
        std::string raw;
        if (!gzip(image.substr(rd, r), &raw, false) || !append_original(raw, &overlay))
            return fail("Need a native, unpatched gzip/newc ROM ramdisk");
    }
    uint32_t locator[] = {uint32_t((kSize - kReserve - xz.size()) & ~size_t(4095)), uint32_t(xz.size())};
    std::string marker(reinterpret_cast<const char*>(locator), sizeof(locator));
    marker += digest(xz, {});
    record(overlay, ".q20-fox", 0100400, marker);
    record(overlay, "TRAILER!!!", 0);
    if (!gzip(overlay, &member, true)) return fail("Cannot compress overlay");
    uint32_t length = r + member.size();
    size_t new_table = rd + align(length);
    if (length > kRamdiskLimit || new_table + align(dt) > locator[0])
        return fail("Insufficient boot space or LK ramdisk limit");
    result->assign(image.data(), rd + r);
    result->append(member);
    result->resize(new_table);
    result->append(image.data()+table, dt);
    result->resize(locator[0]);
    result->append(xz);
    memcpy(result->data() + 16, &length, sizeof(length));
    SHA_CTX id;
    SHA1_Init(&id);
    auto feed = [&](View part) {
        uint32_t size = part.size();
        if (size) SHA1_Update(&id, part.data(), size);
        SHA1_Update(&id, &size, sizeof(size));
    };
    feed(image.substr(kPage, k));
    feed(View(*result).substr(rd, length));
    feed({});  // second
    feed({});  // recovery_dtbo
    feed(image.substr(table, dt));
    memset(result->data()+576, 0, 32);
    SHA1_Final(reinterpret_cast<uint8_t*>(result->data()+576), &id);
    if (!sign(image, avb, assets, result)) return fail("AOSP signing or output AVB verification failed");
    return true;
}
}  // namespace q20
