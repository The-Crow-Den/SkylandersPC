// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <cstdint>
namespace SkyHost { struct Fault; }

// The host's view of the optional renderer component (skyrender).
// renderer_adapter.cpp is the one place that calls the library's C API.
namespace Renderer {
struct WindowConfig {
    const char* title;
    const char* serial;          // CUSA id, names the pipeline cache
    const char* user_directory;  // settings, pipeline cache and logs
    std::uint32_t sdk_version;
    std::uint32_t psf_attributes;
    std::int32_t width, height;
};
// The renderer's settings file inside the user directory.
inline constexpr const char* settings_file = "renderer.ini";

void register_kernel();
bool init(const WindowConfig& config);
std::uintptr_t resolve(const char* scoped_nid);
bool handle_fault(void* context, void* address);
// Portable register-only path for the host fault layer; commits only on true.
bool handle_fault(SkyHost::Fault& fault);
bool overlay_captures_input();
bool has_menu_toggle();
void toggle_menu();
using EventFilter = int (*)(const void* sdl_event, void* sdl_window);
void add_event_filter(EventFilter filter);
/// The renderer calls it with an image's guest bytes just before uploading them (they may be rewritten).
using UploadFilter = void (*)(std::uint64_t address, std::uint64_t size);
void set_upload_filter(UploadFilter filter);
/// Texture data at [address, address + size) was rewritten by the host: upload it again.
void invalidate_images(std::uint64_t address, std::uint64_t size);
std::uint32_t draw_init_default_hardware_state(std::uint32_t* command_buffer, std::uint32_t size);

// Renderer options are SKY_RENDERER_<name> environment variables. set_option
// sets one; without overwrite an existing value wins.
void set_option(const char* name, const char* value, bool overwrite);
const char* option(const char* name);
}
