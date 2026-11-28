// SPDX-License-Identifier: GPL-3.0-or-later
// Live controller prompts: every texture the prompts change, in the game's own (PlayStation),
// Xbox and Nintendo styles (tools/controller_glyphs.py swap_textures, file SKYGLYF1). The host
// recognises those textures in guest memory just before the renderer uploads them, and
// rewrites them in the wanted style, so prompts follow the controller without a restart.
#pragma once
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <unordered_map>
#include <vector>

namespace ControllerGlyphSwap {

enum Style { playstation = 0, xbox = 1, nintendo = 2 };
inline constexpr std::size_t key_bytes = 64;
inline constexpr std::size_t max_file = 64u << 20;

inline std::uint64_t key(const unsigned char* data) {
    std::uint64_t hash = 1469598103934665603ull; // FNV-1a over the first bytes
    for (std::size_t i = 0; i < key_bytes; ++i) hash = (hash ^ data[i]) * 1099511628211ull;
    return hash;
}

struct Texture {
    std::size_t length = 0;
    std::size_t first = 0, last = 0; // the bytes the styles differ in: [first, last)
    std::array<std::vector<unsigned char>, 3> copies;
};

class Table {
public:
    /// Parses a swap file; false (and empty) when it is malformed.
    bool load(const std::vector<unsigned char>& file) {
        textures_.clear(); index_.clear();
        auto u32 = [&](std::size_t at) {
            std::uint32_t value; std::memcpy(&value, file.data() + at, 4); return value;
        };
        if (file.size() < 12 || file.size() > max_file || std::memcmp(file.data(), "SKYGLYF1", 8)) return false;
        const auto count = u32(8);
        std::size_t at = 12;
        if (!count || count > 4096) return false;
        for (std::uint32_t i = 0; i < count; ++i) {
            if (file.size() - at < 4) return fail();
            const std::size_t length = u32(at); at += 4;
            if (length < key_bytes || length > max_file || (file.size() - at) / 3 < length) return fail();
            Texture texture; texture.length = length;
            for (auto& copy : texture.copies) {
                copy.assign(file.begin() + static_cast<std::ptrdiff_t>(at), file.begin() + static_cast<std::ptrdiff_t>(at + length));
                at += length;
            }
            const auto& a = texture.copies[0];
            std::size_t first = length, last = 0;
            for (std::size_t k = 0; k < length; ++k)
                if (a[k] != texture.copies[1][k] || a[k] != texture.copies[2][k]) { if (first == length) first = k; last = k + 1; }
            if (first == length) first = 0;
            texture.first = first; texture.last = last;
            textures_.push_back(std::move(texture));
        }
        if (at != file.size()) return fail();
        for (std::size_t t = 0; t < textures_.size(); ++t)
            for (int style = 0; style < 3; ++style)
                index_[key(textures_[t].copies[static_cast<std::size_t>(style)].data())].push_back({t, style});
        return true;
    }
    bool empty() const { return textures_.empty(); }
    std::size_t size() const { return textures_.size(); }
    const Texture& texture(std::size_t index) const { return textures_[index]; }

    /// The style `memory` (an image of `size` bytes) holds one of the textures in, or -1.
    int match(const unsigned char* memory, std::size_t size, std::size_t& texture) const {
        if (size < key_bytes) return -1;
        const auto found = index_.find(key(memory));
        if (found == index_.end()) return -1;
        for (const auto& [t, style] : found->second) {
            const auto& copy = textures_[t].copies[static_cast<std::size_t>(style)];
            if (textures_[t].length <= size && !std::memcmp(memory, copy.data(), textures_[t].length)) {
                texture = t; return style;
            }
        }
        return -1;
    }

private:
    bool fail() { textures_.clear(); index_.clear(); return false; }
    struct Entry { std::size_t texture; int style; };
    std::vector<Texture> textures_;
    std::unordered_map<std::uint64_t, std::vector<Entry>> index_;
};

/// The wanted style. setting: 0 automatic, 1 PlayStation, 2 Xbox, 3 Nintendo (the PC menu's
/// order). family: player 1's controller, 0 none, 1 PlayStation, 2 Xbox, 3 Nintendo, 4 other
/// (a standard pad, Xbox layout). Automatic keeps `current` while no controller is connected.
inline int wanted(int setting, int family, int current) {
    if (setting >= 1 && setting <= 3) return setting - 1;
    switch (family) {
    case 1: return playstation;
    case 2: case 4: return xbox;
    case 3: return nintendo;
    default: return current;
    }
}

inline const char* name(int style) {
    return style == xbox ? "xbox" : style == nintendo ? "nintendo" : "playstation";
}

} // namespace ControllerGlyphSwap
