#pragma once

#include <string>

namespace q20 {

bool PatchBoot(const std::string& source, const std::string& assets,
               std::string* result, std::string* error, std::string xz = {}, bool same_key = false);

}  // namespace q20
