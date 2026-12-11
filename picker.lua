local obs = obslua
local dir = script_path()
local last_id = ""
local loaded_at = os.time()
-- LuaJIT's default file API uses the Windows ANSI code page. OBS paths are UTF-8.
local ffi = require("ffi")
ffi.cdef[[
char *os_quick_read_utf8_file(const char *path);
void bfree(void *ptr);
]]
local libobs = ffi.load("obs")
local function read_utf8(path)
    local data = libobs.os_quick_read_utf8_file(path)
    if data == nil then return nil end
    local text = ffi.string(data)
    libobs.bfree(data)
    return text
end
local module_path = dir .. "game_window.lua"
local module_text = assert(read_utf8(module_path), "Cannot read game_window.lua")
local windows = assert(loadstring(module_text, "@" .. module_path))()
local candidate_hwnd, active_hwnd, lost_since

local function in_picker()
    local profile = obs.obs_frontend_get_profile_config()
    local user = obs.obs_frontend_get_user_config()
    if not user then return false end
    local collection = obs.config_get_string(user, "Basic", "SceneCollection")
    return collection == "Stream Presets" or (collection == "GamePicker-Test" and profile and
           obs.config_get_string(profile, "General", "Name") == "GamePicker-Test")
end

local function read_setting(source, key)
    local settings = obs.obs_source_get_settings(source)
    local value = obs.obs_data_get_string(settings, key)
    obs.obs_data_release(settings)
    return value
end

local function set_audio_target(audio, window, default_volume)
    if read_setting(audio, "window") == window then return false end
    local exe = (window:match(":([^:]+)$") or ""):lower()
    local prefs = obs.obs_source_get_private_settings(audio)
    local previous = obs.obs_data_get_string(prefs, "game_picker_exe")
    if previous ~= exe then
        if previous ~= "" then
            obs.obs_data_set_double(prefs, "volume_" .. previous, obs.obs_source_get_volume(audio))
        end
        if exe ~= "" then
            local volume = default_volume
            if obs.obs_data_has_user_value(prefs, "volume_" .. exe) then
                volume = obs.obs_data_get_double(prefs, "volume_" .. exe)
            end
            obs.obs_source_set_volume(audio, volume)
        end
        obs.obs_data_set_string(prefs, "game_picker_exe", exe)
    end
    obs.obs_data_release(prefs)
    local settings = obs.obs_data_create()
    obs.obs_data_set_string(settings, "window", window)
    obs.obs_data_set_int(settings, "priority", 2)
    obs.obs_source_update(audio, settings)
    obs.obs_data_release(settings)
    return true
end

local function encode(value)
    return (value:gsub("#", "#22"):gsub(":", "#3A"))
end

local function set_video_target(video, mode, window)
    local settings = obs.obs_data_create()
    obs.obs_data_set_string(settings, "capture_mode", mode)
    obs.obs_data_set_string(settings, "window", window)
    obs.obs_data_set_int(settings, "priority", 2)
    obs.obs_data_set_bool(settings, "capture_audio", false)
    obs.obs_source_update(video, settings)
    obs.obs_data_release(settings)
end

local function captured_window(video)
    local data = obs.calldata_create()
    local handler = obs.obs_source_get_proc_handler(video)
    local ok = obs.proc_handler_call(handler, "get_hooked", data)
    local window = ""
    if ok and obs.calldata_bool(data, "hooked") then
        local exe = obs.calldata_string(data, "executable")
        if exe and exe ~= "" then
            window = encode(obs.calldata_string(data, "title") or "") .. ":" ..
                     encode(obs.calldata_string(data, "class") or "") .. ":" .. encode(exe)
        end
    end
    obs.calldata_destroy(data)
    return window
end

local function sync_game(video, audio, prefs)
    local foreground = windows.foreground()
    local mode, target = read_setting(video, "capture_mode"), read_setting(video, "window")
    local changed = false
    local known = foreground and obs.obs_data_get_bool(prefs, "known_" .. foreground.exe:lower())
    if foreground and windows.is_game(foreground, known) then
        if candidate_hwnd == foreground.hwnd then
            local value = encode(foreground.title) .. ":" .. encode(foreground.class) .. ":" .. encode(foreground.exe)
            -- A changing window title should not restart a working capture.
            if mode ~= "window" or active_hwnd ~= foreground.hwnd then
                if mode ~= "window" or target ~= value then
                    set_video_target(video, "window", value)
                    mode, target, changed = "window", value, true
                end
                active_hwnd = foreground.hwnd
            end
        end
        candidate_hwnd = foreground.hwnd
    else
        candidate_hwnd = nil
    end
    local captured = captured_window(video)
    if mode == "window" then
        local wanted = target:match(":([^:]+)$") or ""
        local actual = captured:match(":([^:]+)$") or ""
        if actual:lower() ~= wanted:lower() then captured = "" end
        if captured ~= "" or windows.exists(active_hwnd) then
            lost_since = nil
        else
            lost_since = lost_since or os.time()
            if os.time() - lost_since >= 5 then
                set_video_target(video, "any_fullscreen", "")
                active_hwnd, lost_since, changed = nil, nil, true
            end
        end
    else
        lost_since = nil
    end
    local audio_changed = set_audio_target(audio, captured, 1.0)
    if changed or audio_changed then obs.obs_frontend_save() end
end

local function follow_game()
    if not in_picker() then return end
    local video = obs.obs_get_source_by_name("Игра — картинка")
    if not video then return end
    local prefs = obs.obs_source_get_private_settings(video)
    if obs.obs_data_get_bool(prefs, "game_picker_auto") then
        local audio = obs.obs_get_source_by_name("Игра — звук")
        if audio then
            sync_game(video, audio, prefs)
            obs.obs_source_release(audio)
        end
    end
    obs.obs_data_release(prefs)
    obs.obs_source_release(video)
end

local function reply_for(request)
    local result = obs.obs_data_create()
    if not in_picker() then
        obs.obs_data_set_bool(result, "loading", os.time() - loaded_at < 20)
        obs.obs_data_set_string(result, "error", "Выбери коллекцию Stream Presets в OBS.")
        return result
    end
    local video = obs.obs_get_source_by_name("Игра — картинка")
    local audio = obs.obs_get_source_by_name("Игра — звук")
    local op = obs.obs_data_get_string(request, "op")
    if not video or not audio then
        obs.obs_data_set_bool(result, "loading", os.time() - loaded_at < 20)
        obs.obs_data_set_string(result, "error", "В коллекции отсутствует один из игровых источников.")
    elseif op == "auto" or op == "status" then
        local prefs = obs.obs_source_get_private_settings(video)
        if op == "auto" and not obs.obs_data_get_bool(prefs, "game_picker_auto") then
            obs.obs_data_set_bool(prefs, "game_picker_auto", true)
            active_hwnd, candidate_hwnd, lost_since = nil, nil, nil
            set_video_target(video, "any_fullscreen", "")
            set_audio_target(audio, "", 1.0)
            obs.obs_frontend_save()
        end
        obs.obs_data_set_bool(result, "auto", obs.obs_data_get_bool(prefs, "game_picker_auto"))
        obs.obs_data_release(prefs)
        obs.obs_data_set_string(result, "audio", read_setting(audio, "window"))
    elseif op == "windows" then
        local list = obs.obs_data_array_create()
        local props = obs.obs_source_properties(video)
        local windows = props and obs.obs_properties_get(props, "window")
        if windows then
            for i = 0, obs.obs_property_list_item_count(windows) - 1 do
                local value = obs.obs_property_list_item_string(windows, i)
                if value and value ~= "" and not obs.obs_property_list_item_disabled(windows, i) then
                    local row = obs.obs_data_create()
                    obs.obs_data_set_string(row, "window", value)
                    obs.obs_data_array_push_back(list, row)
                    obs.obs_data_release(row)
                end
            end
        end
        obs.obs_data_set_array(result, "windows", list)
        obs.obs_data_array_release(list)
        if props then obs.obs_properties_destroy(props) end
    elseif op == "select" then
        local window = obs.obs_data_get_string(request, "window")
        local exe = window:match("^[^:]*:[^:]*:([^:]+)$")
        if not exe then
            obs.obs_data_set_string(result, "error", "OBS вернул неизвестный формат имени окна.")
        else
            local prefs = obs.obs_source_get_private_settings(video)
            -- Picking an unrecognised window teaches the automatic mode its executable.
            -- A deliberate selection from the saved game list still pins that game.
            local follow = obs.obs_data_get_bool(request, "keep_auto") and obs.obs_data_get_bool(prefs, "game_picker_auto")
            obs.obs_data_set_bool(prefs, "game_picker_auto", follow)
            obs.obs_data_set_bool(result, "auto", follow)
            obs.obs_data_set_bool(prefs, "known_" .. exe:lower(), true)
            obs.obs_data_release(prefs)
            active_hwnd, candidate_hwnd, lost_since = nil, nil, nil
            set_video_target(video, "window", window)
            set_audio_target(audio, window, obs.obs_data_get_double(request, "volume"))
            obs.obs_frontend_save()
            -- Report what both sources actually store so the launcher can verify the change.
            for key, source in pairs({video = video, audio = audio}) do
                local actual = obs.obs_source_get_settings(source)
                obs.obs_data_set_string(result, key, obs.obs_data_get_string(actual, "window"))
                obs.obs_data_release(actual)
            end
            obs.obs_data_set_double(result, "volume", obs.obs_source_get_volume(audio))
        end
    else
        obs.obs_data_set_string(result, "error", "Неизвестная команда.")
    end
    if video then obs.obs_source_release(video) end
    if audio then obs.obs_source_release(audio) end
    return result
end

local function poll()
    local raw = read_utf8(dir .. "request.json")
    if not raw then return end
    local request = obs.obs_data_create_from_json(raw)
    if not request then return end
    local id = obs.obs_data_get_string(request, "id")
    if id ~= last_id and #id == 32 and id:match("^%x+$") and obs.obs_data_get_int(request, "expires") >= os.time() then
        local ok, result = pcall(reply_for, request)
        if not ok then
            local detail = tostring(result)
            result = obs.obs_data_create()
            obs.obs_data_set_string(result, "error", detail)
            obs.script_log(obs.LOG_WARNING, detail)
        end
        if not obs.obs_data_get_bool(result, "loading") then
            if obs.obs_data_save_json_safe(result, dir .. "reply-" .. id .. ".json", "tmp", nil) then
                last_id = id
            end
        end
        obs.obs_data_release(result)
    end
    obs.obs_data_release(request)
end

function script_description()
    return "Переключает два игровых источника по команде ярлыка «OBS - Выбрать игру»."
end

function script_load(settings)
    obs.timer_add(poll, 350)
    obs.timer_add(follow_game, 350)
end

function script_unload()
    obs.timer_remove(poll)
    obs.timer_remove(follow_game)
end
