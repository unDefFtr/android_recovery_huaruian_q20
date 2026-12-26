#pragma once

#include <string>

namespace q20 {

// Return the SHA-256 of the unique, unsuffixed boot image in a safe A/B OTA.
// Invalid or unsupported packages produce an empty string.
std::string OtaBootHash(const char* path);

}  // namespace q20
