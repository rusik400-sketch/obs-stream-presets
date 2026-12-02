-- Identify the foreground game's top-level window without checking screen size.
local ffi = require("ffi")
ffi.cdef[[
void * __stdcall GetForegroundWindow(void);
unsigned long __stdcall GetWindowThreadProcessId(void *, unsigned long *);
int __stdcall GetWindowTextW(void *, unsigned short *, int);
int __stdcall GetClassNameW(void *, unsigned short *, int);
int __stdcall IsWindow(void *);
unsigned long __stdcall GetCurrentProcessId(void);
void * __stdcall OpenProcess(unsigned long, int, unsigned long);
int __stdcall QueryFullProcessImageNameW(void *, unsigned long, unsigned short *, unsigned long *);
int __stdcall CloseHandle(void *);
int __stdcall WideCharToMultiByte(unsigned int, unsigned long, const unsigned short *, int,
                                  char *, int, const char *, int *);
]]
local user, kernel = ffi.load("user32"), ffi.load("kernel32")
local cached_hwnd, cached_pid, cached_path
local function utf8(buf, count)
    if count == 0 then return "" end
    local out = ffi.new("char[?]", count * 4)
    local size = kernel.WideCharToMultiByte(65001, 0, buf, count, out, count * 4, nil, nil)
    return ffi.string(out, size)
end

local function image_path(hwnd, pid)
    if hwnd == cached_hwnd and pid == cached_pid then return cached_path end
    local proc = kernel.OpenProcess(0x1000, 0, pid) -- PROCESS_QUERY_LIMITED_INFORMATION
    local path = ""
    if proc ~= nil then
        local buf, size = ffi.new("unsigned short[32768]"), ffi.new("unsigned long[1]", 32768)
        if kernel.QueryFullProcessImageNameW(proc, 0, buf, size) ~= 0 then path = utf8(buf, size[0]) end
        kernel.CloseHandle(proc)
    end
    cached_hwnd, cached_pid, cached_path = hwnd, pid, path
    return path
end

local M = {}
function M.foreground()
    local hwnd = user.GetForegroundWindow()
    if hwnd == nil then return end
    local pid = ffi.new("unsigned long[1]")
    user.GetWindowThreadProcessId(hwnd, pid)
    if pid[0] == 0 or pid[0] == kernel.GetCurrentProcessId() then return end
    local path = image_path(hwnd, tonumber(pid[0]))
    local exe = path:match("([^/\\]+)$")
    if not exe then return end
    local buf = ffi.new("unsigned short[2048]")
    local class = utf8(buf, user.GetClassNameW(hwnd, buf, 2048))
    local title = utf8(buf, user.GetWindowTextW(hwnd, buf, 2048))
    if title == "" or class == "" then return end
    return {hwnd = hwnd, title = title, class = class, exe = exe, path = path}
end

local game_classes = {unrealwindow=true, unitywndclass=true, sdl_app=true, ["sdl3_app"]=true}
local stores = {"/steamapps/common/", "/gog games/", "/xboxgames/", "/epic games/"}
local blocked = {["steam.exe"]=true, ["steamwebhelper.exe"]=true, ["epicgameslauncher.exe"]=true,
                 ["explorer.exe"]=true, ["obs64.exe"]=true, ["discord.exe"]=true}
function M.is_game(w, learned)
    local exe, class = w.exe:lower(), w.class:lower()
    if blocked[exe] or class == "#32770" or exe:find("launcher", 1, true)
        or exe:match("^unins") or exe:match("^crash") then return false end
    if learned then return true end
    if class:match("^chrome_widget") then return false end
    if game_classes[class] or class:match("^godot") or exe:match("%-shipping%.exe$") then return true end
    local path = w.path:lower():gsub("\\", "/")
    for _, dir in ipairs(stores) do
        if path:find(dir, 1, true) then return true end
    end
    return false
end

function M.exists(hwnd)
    return hwnd ~= nil and user.IsWindow(hwnd) ~= 0
end
return M
