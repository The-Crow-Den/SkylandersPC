// SPDX-License-Identifier: GPL-2.0-or-later
#include "renderer_overlay.h"

#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <string_view>
#include <vector>

#include <SDL3/SDL.h>
#include "renderer_settings.h"
#include "imgui.h"
#include "imgui_internal.h"
#include "imgui_impl_vulkan.h"
#include "vulkan/instance.h"
#include "render/scheduler.h"

// DejaVu Sans (Cyrillic), embedded (third_party/fonts, Bitstream Vera license).
#ifdef _WIN32
#define SKY_RENDERER_FONT_SECTION ".section .rdata,\"dr\"\n"
#define SKY_RENDERER_FONT_HIDDEN(name) ""
#define SKY_RENDERER_FONT_END ".text\n"
#else
#define SKY_RENDERER_FONT_SECTION ".section .rodata\n"
#define SKY_RENDERER_FONT_HIDDEN(name) ".hidden " name "\n"
#define SKY_RENDERER_FONT_END ".previous\n"
#endif
asm(SKY_RENDERER_FONT_SECTION
    ".balign 16\n"
    SKY_RENDERER_FONT_HIDDEN("sky_font_ttf")
    ".global sky_font_ttf\n"
    "sky_font_ttf:\n"
    ".incbin \"" SKY_RENDERER_FONT_PATH "\"\n"
    SKY_RENDERER_FONT_HIDDEN("sky_font_ttf_end")
    ".global sky_font_ttf_end\n"
    "sky_font_ttf_end:\n"
    SKY_RENDERER_FONT_END);
extern "C" const unsigned char sky_font_ttf[];
extern "C" const unsigned char sky_font_ttf_end[];


extern "C" int sky_pc_external_menu() __attribute__((weak));
extern "C" int sky_pc_fps_counter() __attribute__((weak));
extern "C" int sky_pc_set_fps_counter(int) __attribute__((weak));
extern "C" void sky_pc_report_frame_time(float) __attribute__((weak));
extern "C" void sky_pc_menu_visibility(int) __attribute__((weak));
extern "C" int sky_pc_menu_gamepad(int) __attribute__((weak));
extern "C" int sky_pc_menu_frame(void*,int,int*,int*,unsigned*) __attribute__((weak));

namespace SkyOverlay {

namespace {

bool FpsCounterEnabled() {return sky_pc_fps_counter?sky_pc_fps_counter()!=0:SkySettings::Get().show_fps.load();}

std::mutex imgui_mutex; // the ImGui context: window thread (input) and present thread
bool initialized = false;
std::atomic<bool> menu_open{false};
bool l3_down = false, r3_down = false;
float base_scale = 1.0f;
// The game's text dialog (ImeDialog, the character name), typed on the keyboard: drawn while it
// is open. In fullscreen the window title that showed it is not visible (issues #17, #19).
std::mutex prompt_mutex;
std::atomic<bool> prompt_active{false};
/// A module's line over the game (skyrender_overlay_banner: BBSC's "joining the host" during its
/// loads, where the game itself shows a black screen).
std::mutex banner_mutex;
std::string banner_text;
std::atomic<bool> banner_active{false};
std::string prompt_title, prompt_text;

// Present rate for the FPS counter.
std::chrono::steady_clock::time_point last_present{};
float frame_ms_avg = 0.0f;

float PixelDensity(SDL_WindowID id);

void SetOpen(bool value) {
    if (menu_open.exchange(value) == value) {
        return;
    }
    if(sky_pc_menu_visibility)sky_pc_menu_visibility(value?1:0);
    // The system cursor shows over the menu (window.cpp); ImGui learns where it is now, not at
    // the next motion: mouse motion is not passed on while the menu is closed.
    if (value) {
        if (SDL_Window* window = SDL_GetMouseFocus()) {
            float x = 0.0f, y = 0.0f;
            SDL_GetMouseState(&x, &y);
            const float density = PixelDensity(SDL_GetWindowID(window));
            ImGui::GetIO().AddMousePosEvent(x * density, y * density);
        }
    }
}

ImGuiKey KeyFromSdl(SDL_Keycode key) {
    switch (key) {
    case SDLK_TAB: return ImGuiKey_Tab;
    case SDLK_LEFT: return ImGuiKey_LeftArrow;
    case SDLK_RIGHT: return ImGuiKey_RightArrow;
    case SDLK_UP: return ImGuiKey_UpArrow;
    case SDLK_DOWN: return ImGuiKey_DownArrow;
    case SDLK_PAGEUP: return ImGuiKey_PageUp;
    case SDLK_PAGEDOWN: return ImGuiKey_PageDown;
    case SDLK_HOME: return ImGuiKey_Home;
    case SDLK_END: return ImGuiKey_End;
    case SDLK_DELETE: return ImGuiKey_Delete;
    case SDLK_BACKSPACE: return ImGuiKey_Backspace;
    case SDLK_SPACE: return ImGuiKey_Space;
    case SDLK_RETURN: return ImGuiKey_Enter;
    case SDLK_KP_ENTER: return ImGuiKey_KeypadEnter;
    case SDLK_ESCAPE: return ImGuiKey_Escape;
    case SDLK_LCTRL: return ImGuiKey_LeftCtrl;
    case SDLK_RCTRL: return ImGuiKey_RightCtrl;
    case SDLK_LSHIFT: return ImGuiKey_LeftShift;
    case SDLK_RSHIFT: return ImGuiKey_RightShift;
    case SDLK_LALT: return ImGuiKey_LeftAlt;
    case SDLK_RALT: return ImGuiKey_RightAlt;
    default: return ImGuiKey_None;
    }
}

ImGuiKey KeyFromGamepad(u8 button) {
    switch (button) {
    case SDL_GAMEPAD_BUTTON_SOUTH: return ImGuiKey_GamepadFaceDown;
    case SDL_GAMEPAD_BUTTON_EAST: return ImGuiKey_GamepadFaceRight;
    case SDL_GAMEPAD_BUTTON_WEST: return ImGuiKey_GamepadFaceLeft;
    case SDL_GAMEPAD_BUTTON_NORTH: return ImGuiKey_GamepadFaceUp;
    case SDL_GAMEPAD_BUTTON_DPAD_UP: return ImGuiKey_GamepadDpadUp;
    case SDL_GAMEPAD_BUTTON_DPAD_DOWN: return ImGuiKey_GamepadDpadDown;
    case SDL_GAMEPAD_BUTTON_DPAD_LEFT: return ImGuiKey_GamepadDpadLeft;
    case SDL_GAMEPAD_BUTTON_DPAD_RIGHT: return ImGuiKey_GamepadDpadRight;
    case SDL_GAMEPAD_BUTTON_LEFT_SHOULDER: return ImGuiKey_GamepadL1;
    case SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER: return ImGuiKey_GamepadR1;
    case SDL_GAMEPAD_BUTTON_START: return ImGuiKey_GamepadStart;
    case SDL_GAMEPAD_BUTTON_BACK: return ImGuiKey_GamepadBack;
    default: return ImGuiKey_None;
    }
}

float PixelDensity(SDL_WindowID id) {
    SDL_Window* window = SDL_GetWindowFromID(id);
    const float density = window ? SDL_GetWindowPixelDensity(window) : 1.0f;
    return density > 0.0f ? density : 1.0f;
}

extern "C" int sky_pc_frame_limit() __attribute__((weak));
extern "C" void sky_pc_set_frame_limit(int) __attribute__((weak));
extern "C" int sky_pc_frame_policy() __attribute__((weak));
extern "C" int sky_pc_auto_available() __attribute__((weak));
extern "C" int sky_pc_set_frame_policy(int) __attribute__((weak));
extern "C" int sky_pc_save_settings(int,int,int,int) __attribute__((weak));
extern "C" int sky_portal_count(int) __attribute__((weak));
extern "C" const char* sky_portal_name(int,int) __attribute__((weak));
extern "C" const char* sky_portal_detail(int,int) __attribute__((weak));
extern "C" int sky_portal_state(int,int) __attribute__((weak));
extern "C" int sky_portal_portrait(int,int) __attribute__((weak));
extern "C" const char* sky_portal_status() __attribute__((weak));
extern "C" const char* sky_portal_atlas() __attribute__((weak));
extern "C" int sky_portal_creation_count() __attribute__((weak));
extern "C" int sky_portal_creation_kind(int) __attribute__((weak));
extern "C" int sky_portal_creation_portrait(int) __attribute__((weak));
extern "C" int sky_portal_element_portrait(int) __attribute__((weak));
extern "C" int sky_portal_trap_element_count() __attribute__((weak));
extern "C" const char* sky_portal_trap_element_name(int) __attribute__((weak));
extern "C" int sky_portal_trap_element(int) __attribute__((weak));
extern "C" int sky_portal_trap_capture(int) __attribute__((weak));

extern "C" int sky_controller_family(int) __attribute__((weak));
extern "C" int sky_pc_controller_layout() __attribute__((weak));
extern "C" int sky_pc_controller_glyphs() __attribute__((weak));
extern "C" int sky_pc_set_controller_glyphs(int) __attribute__((weak));
extern "C" const char* sky_active_controller_glyphs() __attribute__((weak));
extern "C" int sky_pc_set_controller_layout(int) __attribute__((weak));
extern "C" const char* sky_portal_creation_name(int) __attribute__((weak));
extern "C" int sky_portal_action(int,int) __attribute__((weak));
extern "C" int sky_portal_volume() __attribute__((weak));
extern "C" void sky_portal_set_volume(int) __attribute__((weak));

// Composite the same HTML/CSS menu into the swapchain. The helper paints offscreen
// and never takes desktop focus; input continues through the game's SDL window.
void HtmlMenu() {
    static std::vector<unsigned char> pixels(3840*2160*4);
    static ImTextureData* texture=nullptr;
    static unsigned generation=0;
    static int width=0,height=0;
    if(sky_pc_menu_frame(pixels.data(),static_cast<int>(pixels.size()),&width,&height,&generation)) {
        if(!texture){
            texture=IM_NEW(ImTextureData)();texture->Create(ImTextureFormat_RGBA32,3840,2160);
            std::memset(texture->Pixels,0,texture->GetSizeInBytes());
            texture->UseColors=true;texture->UniqueID=10002;ImGui::RegisterUserTexture(texture);
        }
        for(int row=0;row<height;++row)std::memcpy(texture->GetPixelsAt(0,row),pixels.data()+row*width*4,width*4);
        if(texture->Status!=ImTextureStatus_WantCreate){
            texture->UpdateRect={0,0,static_cast<unsigned short>(width),static_cast<unsigned short>(height)};
            texture->Updates.clear();texture->Updates.push_back(texture->UpdateRect);
            texture->SetStatus(ImTextureStatus_WantUpdates);
        }
    }
    if(texture){
        const auto* viewport=ImGui::GetMainViewport();
        ImGui::GetBackgroundDrawList()->AddImage(texture->GetTexRef(),viewport->Pos,
            {viewport->Pos.x+viewport->Size.x,viewport->Pos.y+viewport->Size.y},
            {0,0},{float(width)/3840,float(height)/2160});
    }
}

int PcChoice(const char* key,int fallback) {const auto* p=std::getenv(key);return p?std::atoi(p):fallback;}

// The PC menu is the HTML one only. Until its helper is running (its first start can take a
// while on Windows), a notice says so instead.
void Menu() {
    if (sky_pc_external_menu && sky_pc_external_menu()) {
        const auto* embedded=std::getenv("SKY_PC_MENU_EMBEDDED");
        if(embedded&&embedded[0]=='1'&&sky_pc_menu_frame)HtmlMenu();
        return;
    }
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(ImVec2(viewport->WorkPos.x + viewport->WorkSize.x * 0.5f,
                                   viewport->WorkPos.y + viewport->WorkSize.y * 0.5f),
                            ImGuiCond_Always, ImVec2(0.5f, 0.5f));
    ImGui::SetNextWindowBgAlpha(0.8f);
    ImGui::Begin("##pc_menu_starting", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize |
                     ImGuiWindowFlags_NoNav | ImGuiWindowFlags_NoSavedSettings);
    ImGui::TextUnformatted(std::getenv("SKY_PC_OVERLAY_DIR")
        ? "The PC menu is still starting. Try again in a moment."
        : "The PC menu is not available in this session.");
    ImGui::End();
}

void FpsCounter() {
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    const float pad = 12.0f * base_scale;
    ImGui::SetNextWindowPos(
        ImVec2(viewport->WorkPos.x + viewport->WorkSize.x - pad, viewport->WorkPos.y + pad),
        ImGuiCond_Always, ImVec2(1.0f, 0.0f));
    ImGui::SetNextWindowBgAlpha(0.5f);
    ImGui::Begin("##fps", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize |
                     ImGuiWindowFlags_NoInputs | ImGuiWindowFlags_NoNav |
                     ImGuiWindowFlags_NoFocusOnAppearing | ImGuiWindowFlags_NoSavedSettings);
    // The average updates every present; on high-refresh displays the digits
    // then change faster than they can be read and blur together. Show a value
    // that refreshes 4 times a second, padded so the box does not resize.
    static float shown_ms = 0.0f;
    static std::chrono::steady_clock::time_point shown_at{};
    const auto now = std::chrono::steady_clock::now();
    if (shown_ms == 0.0f || now - shown_at >= std::chrono::milliseconds(250)) {
        shown_ms = frame_ms_avg;
        shown_at = now;
    }
    ImGui::Text(SkySettings::MenuText("%3.0f FPS  %5.1f ms", "%3.0f FPS  %5.1f мс"),
                shown_ms > 0.0f ? 1000.0f / shown_ms : 0.0f, shown_ms);
    ImGui::End();
}


// Trophy unlock popups (skyrender_show_toast), queued and shown one at a time.
struct Toast{std::string title,text;int grade;};
std::mutex toast_mutex;std::vector<Toast> toasts;
std::chrono::steady_clock::time_point toast_start;bool toast_showing=false;

void TrophyToast() {
    Toast toast;float t;
    {
        std::scoped_lock lock{toast_mutex};
        if(toasts.empty())return;
        const auto now=std::chrono::steady_clock::now();
        if(!toast_showing){toast_start=now;toast_showing=true;}
        t=std::chrono::duration<float>(now-toast_start).count();
        if(t>5.5f){toasts.erase(toasts.begin());toast_showing=false;return;}
        toast=toasts.front();
    }
    const float in=std::min(1.0f,t/0.35f),out=std::clamp((5.5f-t)/0.5f,0.0f,1.0f);
    const float ease=1.0f-(1.0f-in)*(1.0f-in)*(1.0f-in);
    const float s=base_scale,w=360.0f*s,h=84.0f*s,pad=16.0f*s;
    const ImGuiViewport* viewport=ImGui::GetMainViewport();
    const float top=viewport->WorkPos.y+viewport->WorkSize.y-h-pad-52.0f*s;
    const float x=viewport->WorkPos.x+viewport->WorkSize.x-pad-w*ease;
    const ImU32 accents[]{IM_COL32(160,160,160,255),IM_COL32(120,200,255,255),IM_COL32(240,196,60,255),
                          IM_COL32(200,206,214,255),IM_COL32(205,127,50,255)};
    const ImU32 accent=accents[(toast.grade>=0&&toast.grade<=4)?toast.grade:0];
    const auto alpha=[&](ImU32 c,float a){return (c&0x00FFFFFFu)|(static_cast<ImU32>(((c>>24)&0xFF)*a*out)<<24);};
    ImDrawList* draw=ImGui::GetForegroundDrawList();
    const ImVec2 a{x,top},b{x+w,top+h};
    draw->AddRectFilled(a,b,alpha(IM_COL32(22,26,34,255),0.94f),8.0f*s);
    draw->AddRectFilled(a,ImVec2(x+5.0f*s,top+h),alpha(accent,1),8.0f*s,ImDrawFlags_RoundCornersLeft);
    const ImVec2 c{x+48.0f*s,top+h*0.5f};
    draw->AddCircleFilled(c,26.0f*s,alpha(IM_COL32(40,46,58,255),1));
    draw->AddCircle(c,26.0f*s,alpha(accent,1),0,3.0f*s);
    // A small cup: bowl, stem and base.
    draw->AddRectFilled(ImVec2(c.x-10*s,c.y-13*s),ImVec2(c.x+10*s,c.y+1*s),alpha(accent,1),0,0);
    draw->AddCircleFilled(ImVec2(c.x,c.y+1*s),10*s,alpha(accent,1));
    draw->AddRectFilled(ImVec2(c.x-2.5f*s,c.y+8*s),ImVec2(c.x+2.5f*s,c.y+14*s),alpha(accent,1));
    draw->AddRectFilled(ImVec2(c.x-9*s,c.y+14*s),ImVec2(c.x+9*s,c.y+18*s),alpha(accent,1),2*s);
    ImFont* font=ImGui::GetFont();const float size=ImGui::GetFontSize();
    const float tx=x+88.0f*s,clip=x+w-12.0f*s;
    draw->AddText(font,size*0.85f,ImVec2(tx,top+16*s),alpha(accent,1),toast.title.c_str());
    const ImVec4 rect{tx,top,clip,top+h};
    draw->AddText(font,size*1.05f,ImVec2(tx,top+38*s),alpha(IM_COL32(240,242,246,255),1),
                  toast.text.c_str(),nullptr,clip-tx,&rect);
}
} // namespace

extern "C" void skyrender_show_toast(const char* title,const char* text,int grade) {
    std::scoped_lock lock{toast_mutex};
    if(toasts.size()<16)toasts.push_back({title?title:"",text?text:"",grade});
}

namespace {
void TextPrompt() {
    std::string title, text;
    {
        std::scoped_lock lock{prompt_mutex};
        title = prompt_title;
        text = prompt_text;
    }
    const ImGuiViewport* viewport = ImGui::GetMainViewport();
    ImGui::SetNextWindowPos(ImVec2(viewport->WorkPos.x + viewport->WorkSize.x * 0.5f,
                                   viewport->WorkPos.y + viewport->WorkSize.y * 0.5f),
                            ImGuiCond_Always, ImVec2(0.5f, 0.5f));
    ImGui::SetNextWindowBgAlpha(0.9f);
    ImGui::Begin("##textprompt", nullptr,
                 ImGuiWindowFlags_NoDecoration | ImGuiWindowFlags_AlwaysAutoResize |
                     ImGuiWindowFlags_NoInputs | ImGuiWindowFlags_NoNav |
                     ImGuiWindowFlags_NoFocusOnAppearing);
    ImGui::TextUnformatted(title.c_str());
    ImGui::Separator();
    ImGui::Text("%s_", text.c_str());
    ImGui::Separator();
    ImGui::TextUnformatted("Keyboard: type, Backspace = delete, Enter = OK, Esc = cancel");
    ImGui::End();
}

/// SKY_RENDERER_MENU_KEYS_FILE=<file> (scripted tests): tokens toggle up down left right enter back l1 r1,
/// consumed when the file appears (it is removed), one key press per frame.
void ScriptedKeys() {
    static const char* path = std::getenv("SKY_RENDERER_MENU_KEYS_FILE");
    static std::chrono::steady_clock::time_point last_check{};
    static std::vector<std::string> queue;
    static bool release = false;
    static ImGuiKey held = ImGuiKey_None;
    if (!path) {
        return;
    }
    ImGuiIO& io = ImGui::GetIO();
    if (release) {
        io.AddKeyEvent(held, false);
        release = false;
        return;
    }
    const auto now = std::chrono::steady_clock::now();
    if (queue.empty() && now - last_check > std::chrono::milliseconds(100)) {
        last_check = now;
        if (FILE* f = std::fopen(path, "r")) {
            char token[32];
            while (std::fscanf(f, "%31s", token) == 1) {
                queue.emplace_back(token);
            }
            std::fclose(f);
            std::remove(path);
        }
    }
    if (queue.empty()) {
        return;
    }
    const std::string token = queue.front();
    queue.erase(queue.begin());
    if (token == "toggle") {
        SetOpen(!menu_open);
        return;
    }
    held = token == "up" ? ImGuiKey_GamepadDpadUp : token == "down" ? ImGuiKey_GamepadDpadDown
         : token == "left" ? ImGuiKey_GamepadDpadLeft : token == "right" ? ImGuiKey_GamepadDpadRight
         : token == "enter" ? ImGuiKey_GamepadFaceDown : token == "l1" ? ImGuiKey_GamepadL1
         : token == "r1" ? ImGuiKey_GamepadR1 : token == "kdown" ? ImGuiKey_DownArrow
         : token == "kup" ? ImGuiKey_UpArrow : ImGuiKey_None;
    if (token == "back") {
        SetOpen(false);
        return;
    }
    if (held != ImGuiKey_None) {
        io.AddKeyEvent(held, true);
        release = true;
    }
}

} // namespace

void SetTextPrompt(bool active, const std::string& prompt, const std::string& text) {
    {
        std::scoped_lock lock{prompt_mutex};
        prompt_title = prompt;
        prompt_text = text;
    }
    prompt_active = active;
}

void Init(const Vulkan::Instance& instance, vk::Format format, u32 image_count) {
    std::scoped_lock lock{imgui_mutex};
    if (initialized) {
        return;
    }
    IMGUI_CHECKVERSION();
    ImGui::CreateContext();
    ImGuiIO& io = ImGui::GetIO();
    io.IniFilename = nullptr; // window positions are not kept
    io.ConfigFlags |= ImGuiConfigFlags_NavEnableKeyboard | ImGuiConfigFlags_NavEnableGamepad;
    io.BackendFlags |= ImGuiBackendFlags_HasGamepad;
    io.BackendPlatformName = "renderer";

    ImGui::StyleColorsDark();
    ImGuiStyle& style = ImGui::GetStyle();
    style.WindowRounding = 6.0f;
    style.FrameRounding = 4.0f;
    style.GrabRounding = 4.0f;
    style.Colors[ImGuiCol_WindowBg].w = 0.92f;

    ImFontConfig font_config;
    font_config.FontDataOwnedByAtlas = false;
    io.Fonts->AddFontFromMemoryTTF(const_cast<unsigned char*>(sky_font_ttf),
                                   int(sky_font_ttf_end - sky_font_ttf), 18.0f, &font_config);

    const vk::Instance vk_instance = instance.GetInstance();
    ImGui_ImplVulkan_LoadFunctions(
        instance.ApiVersion(),
        [](const char* name, void* user) {
            return VULKAN_HPP_DEFAULT_DISPATCHER.vkGetInstanceProcAddr(
                *static_cast<const vk::Instance*>(user), name);
        },
        const_cast<vk::Instance*>(&vk_instance));

    const VkFormat color_format = static_cast<VkFormat>(format);
    ImGui_ImplVulkan_InitInfo info{};
    info.ApiVersion = instance.ApiVersion();
    info.Instance = vk_instance;
    info.PhysicalDevice = instance.GetPhysicalDevice();
    info.Device = instance.GetDevice();
    info.QueueFamily = instance.GetGraphicsQueueFamilyIndex();
    info.Queue = instance.GetGraphicsQueue();
    info.DescriptorPoolSize = 16;
    info.MinImageCount = std::max(image_count, 2u);
    info.ImageCount = std::max(image_count, 2u);
    info.UseDynamicRendering = true;
    info.PipelineInfoMain.PipelineRenderingCreateInfo = {
        .sType = VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO_KHR,
        .colorAttachmentCount = 1,
        .pColorAttachmentFormats = &color_format,
    };
    if (!ImGui_ImplVulkan_Init(&info)) {
        std::printf("Overlay: ImGui Vulkan backend init failed\n");
        ImGui::DestroyContext();
        return;
    }
    if(!sky_pc_fps_counter && std::getenv("SKY_FPS_COUNTER"))
        SkySettings::Get().show_fps=PcChoice("SKY_FPS_COUNTER",1)!=0;
    initialized = true;
    std::printf("Overlay: menu ready (Insert or L3+R3)\n");
}

void UpdateTextInput(SDL_Window* window) {
    bool want = false;
    {
        std::scoped_lock lock{imgui_mutex};
        const auto* embedded=std::getenv("SKY_PC_MENU_EMBEDDED");
        want = initialized && menu_open && (ImGui::GetIO().WantTextInput ||
            (embedded&&embedded[0]=='1'&&sky_pc_external_menu&&sky_pc_external_menu()));
    }
    if (want != SDL_TextInputActive(window)) {
        if (want) {
            SDL_StartTextInput(window);
        } else {
            SDL_StopTextInput(window);
        }
    }
}

extern "C" void skyrender_pc_menu_toggle(){std::scoped_lock lock{imgui_mutex};if(initialized)SetOpen(!menu_open);}

bool HandleEvent(const SDL_Event& event) {
    std::scoped_lock lock{imgui_mutex};
    if (!initialized) {
        return false;
    }
    ImGuiIO& io = ImGui::GetIO();
    const bool is_open = menu_open;
    switch (event.type) {
    case SDL_EVENT_KEY_DOWN:
    case SDL_EVENT_KEY_UP: {
        const bool down = event.type == SDL_EVENT_KEY_DOWN;
        if (down && !event.key.repeat &&
            (event.key.key == SDLK_INSERT || (is_open && event.key.key == SDLK_ESCAPE))) {
            SetOpen(event.key.key == SDLK_INSERT ? !is_open : false);
            return true;
        }
        if (!is_open) {
            return false;
        }
        io.AddKeyEvent(ImGuiMod_Ctrl, (event.key.mod & SDL_KMOD_CTRL) != 0);
        io.AddKeyEvent(ImGuiMod_Shift, (event.key.mod & SDL_KMOD_SHIFT) != 0);
        io.AddKeyEvent(ImGuiMod_Alt, (event.key.mod & SDL_KMOD_ALT) != 0);
        if (const ImGuiKey key = KeyFromSdl(event.key.key); key != ImGuiKey_None) {
            io.AddKeyEvent(key, down);
        }
        return true;
    }
    case SDL_EVENT_GAMEPAD_BUTTON_DOWN:
    case SDL_EVENT_GAMEPAD_BUTTON_UP: {
        const bool down = event.type == SDL_EVENT_GAMEPAD_BUTTON_DOWN;
        const u8 button = event.gbutton.button;
        if (button == SDL_GAMEPAD_BUTTON_LEFT_STICK) {
            l3_down = down;
        } else if (button == SDL_GAMEPAD_BUTTON_RIGHT_STICK) {
            r3_down = down;
        }
        if (down && l3_down && r3_down) {
            SetOpen(!is_open);
            return true;
        }
        if (!is_open) {
            return false;
        }
        if(sky_pc_external_menu&&sky_pc_external_menu()&&sky_pc_menu_gamepad){
            const int key=button==SDL_GAMEPAD_BUTTON_DPAD_UP?1:button==SDL_GAMEPAD_BUTTON_DPAD_DOWN?2:button==SDL_GAMEPAD_BUTTON_DPAD_LEFT?3:button==SDL_GAMEPAD_BUTTON_DPAD_RIGHT?4:button==SDL_GAMEPAD_BUTTON_SOUTH?5:button==SDL_GAMEPAD_BUTTON_EAST?6:0;
            if(key)sky_pc_menu_gamepad(down?key:-key);return true;
        }
        if (const ImGuiKey key = KeyFromGamepad(button); key != ImGuiKey_None) {
            io.AddKeyEvent(key, down);
        }
        return true;
    }
    case SDL_EVENT_TEXT_INPUT: {
        // Typed characters (Ctrl+click on a slider, a text field): key events alone erase but
        // do not type. SDL sends them while text input is on (UpdateTextInput).
        if (!is_open) {
            return false;
        }
        io.AddInputCharactersUTF8(event.text.text);
        return true;
    }
    case SDL_EVENT_MOUSE_MOTION: {
        if (!is_open) {
            return false;
        }
        const float density = PixelDensity(event.motion.windowID);
        io.AddMousePosEvent(event.motion.x * density, event.motion.y * density);
        return true;
    }
    case SDL_EVENT_MOUSE_BUTTON_DOWN:
    case SDL_EVENT_MOUSE_BUTTON_UP: {
        if (!is_open) {
            return false;
        }
        const int button = event.button.button == SDL_BUTTON_LEFT    ? 0
                           : event.button.button == SDL_BUTTON_RIGHT  ? 1
                           : event.button.button == SDL_BUTTON_MIDDLE ? 2
                                                                      : -1;
        if (button >= 0) {
            io.AddMouseButtonEvent(button, event.type == SDL_EVENT_MOUSE_BUTTON_DOWN);
        }
        return true;
    }
    case SDL_EVENT_MOUSE_WHEEL:
        if (!is_open) {
            return false;
        }
        io.AddMouseWheelEvent(event.wheel.x, event.wheel.y);
        return true;
    default:
        return false;
    }
}

void SetBanner(const char* text) {
    {
        std::scoped_lock lock{banner_mutex};
        banner_text = text ? text : "";
    }
    banner_active = text != nullptr && text[0] != 0;
}

bool Visible() {
    return initialized && (menu_open || prompt_active || banner_active ||
                           FpsCounterEnabled());
}

bool MenuOpen() {
    return menu_open;
}

bool CapturesInput() {
    // The text dialog too: keys typed into it (Backspace is the touchpad) stay out of the game.
    return menu_open || prompt_active;
}

// The FPS readout counts the game's own frames: a frame shown twice to smooth 30 FPS
// (Presenter::Present's repeat) or reused while the game draws nothing is not counted.
void NoteGameFrame() {
    const auto now = std::chrono::steady_clock::now();
    const float ms = std::chrono::duration<float, std::milli>(now - last_present).count();
    last_present = now;
    if (ms > 0.0f && ms < 1000.0f) {
        frame_ms_avg = frame_ms_avg == 0.0f ? ms : frame_ms_avg * 0.95f + ms * 0.05f;
    }
    if (sky_pc_report_frame_time) sky_pc_report_frame_time(frame_ms_avg);
}

void Render(vk::CommandBuffer cmdbuf, vk::ImageView view, vk::Extent2D extent) {
    // Time since the last draw, for the menu's animations and SKY_RENDERER_FPS_PRINT.
    static std::chrono::steady_clock::time_point last_render{};
    const auto now = std::chrono::steady_clock::now();
    const float ms = std::chrono::duration<float, std::milli>(now - last_render).count();
    last_render = now;
    // SKY_RENDERER_FPS_PRINT=1: the present rate every 5 s on stdout, without the cost of SKY_RENDERER_FRAME_STATS
    // (its timers are in the draw path): to measure as players run the game.
    static const bool fps_print = [] {
        const char* env = std::getenv("SKY_RENDERER_FPS_PRINT");
        return env && env[0] == '1';
    }();
    if (fps_print) {
        static auto window_start = now;
        static std::uint64_t presents = 0;
        ++presents;
        if (const double s = std::chrono::duration<double>(now - window_start).count(); s >= 5.0) {
            std::printf("Present rate: %.1f FPS over %.1f s\n", presents / s, s);
            std::fflush(stdout);
            window_start = now;
            presents = 0;
        }
    }
    if (std::getenv("SKY_RENDERER_MENU_KEYS_FILE") && initialized) {
        std::scoped_lock lock{imgui_mutex};
        ScriptedKeys();
    }
    if (!Visible()) {
        return;
    }
    std::scoped_lock lock{imgui_mutex};
    ImGuiIO& io = ImGui::GetIO();
    io.DisplaySize = ImVec2(float(extent.width), float(extent.height));
    io.DeltaTime = ms > 0.0f && ms < 1000.0f ? ms / 1000.0f : 1.0f / 60.0f;
    // UI scale follows the display height (1080p = 1).
    const float scale = std::max(float(extent.height) / 1080.0f, 0.75f);
    if (std::abs(scale - base_scale) > 0.01f) {
        ImGuiStyle& style = ImGui::GetStyle();
        style.ScaleAllSizes(scale / base_scale);
        style.FontScaleMain = scale;
        base_scale = scale;
    }

    ImGui_ImplVulkan_NewFrame();
    ImGui::NewFrame();
    if (menu_open) {
        Menu();
    }
    if (FpsCounterEnabled()) {
        FpsCounter();
    }
    TrophyToast();
    if (prompt_active && !menu_open) {
        TextPrompt();
    }
    if (banner_active) {
        std::string text;
        {
            std::scoped_lock banner_lock{banner_mutex};
            text = banner_text;
        }
        const ImVec2 size = ImGui::CalcTextSize(text.c_str());
        auto* draw = ImGui::GetForegroundDrawList();
        const ImVec2 at{(io.DisplaySize.x - size.x) * 0.5f, io.DisplaySize.y * 0.82f};
        draw->AddRectFilled({at.x - 24.0f, at.y - 12.0f}, {at.x + size.x + 24.0f, at.y + size.y + 12.0f},
                            IM_COL32(0, 0, 0, 170), 6.0f);
        draw->AddText(at, IM_COL32(230, 220, 200, 255), text.c_str());
    }
    ImGui::Render();

    const vk::RenderingAttachmentInfo attachment{
        .imageView = view,
        .imageLayout = vk::ImageLayout::eColorAttachmentOptimal,
        .loadOp = vk::AttachmentLoadOp::eLoad,
        .storeOp = vk::AttachmentStoreOp::eStore,
    };
    cmdbuf.beginRendering(vk::RenderingInfo{
        .renderArea = {{0, 0}, extent},
        .layerCount = 1,
        .colorAttachmentCount = 1,
        .pColorAttachments = &attachment,
    });
    {
        // Font atlas uploads submit to the graphics queue themselves.
        std::scoped_lock submit_lock{Vulkan::Scheduler::submit_mutex};
        ImGui_ImplVulkan_RenderDrawData(ImGui::GetDrawData(), cmdbuf);
    }
    cmdbuf.endRendering();
}

} // namespace SkyOverlay

extern "C" void skyrender_overlay_banner(const char* text) {
    SkyOverlay::SetBanner(text);
}
