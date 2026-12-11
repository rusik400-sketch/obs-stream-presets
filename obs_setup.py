"""First-run configuration for a standard Windows installation of OBS Studio."""
import configparser
import json
import os
from pathlib import Path
import subprocess
import tempfile
import uuid

COLLECTION = "Stream Presets"
LEGACY = "GamePicker-Test"
VIDEO, AUDIO = "Игра — картинка", "Игра — звук"
CAPTURE, SOUND = "game_capture", "wasapi_process_output_capture"


def obs_config():
    return Path(os.environ["APPDATA"]) / "obs-studio"


def find_obs(preferred=""):
    candidates = [Path(preferred)] if preferred else []
    import winreg
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, r"SOFTWARE\OBS Studio") as key:
                candidates.append(Path(winreg.QueryValueEx(key, "")[0]) / "bin/64bit/obs64.exe")
        except OSError:
            pass
    for base in ("ProgramFiles", "ProgramW6432", "LOCALAPPDATA"):
        if os.environ.get(base):
            path = Path(os.environ[base])
            candidates.extend([path / "obs-studio/bin/64bit/obs64.exe",
                               path / "Steam/steamapps/common/OBS Studio/bin/64bit/obs64.exe"])
    return next((p for p in candidates if p.is_absolute() and p.name.lower() == "obs64.exe" and p.is_file()), None)


def obs_running():
    tasklist = Path(os.environ["SystemRoot"]) / "System32/tasklist.exe"
    result = subprocess.check_output(
        [str(tasklist), "/FI", "IMAGENAME eq obs64.exe", "/FO", "CSV", "/NH"],
        creationflags=subprocess.CREATE_NO_WINDOW, timeout=10)
    return b'"obs64.exe"' in result.lower()


def ini(path):
    doc = configparser.ConfigParser(interpolation=None, strict=False)
    doc.read(path, encoding="utf-8-sig")
    return doc


def canvas(config):
    for settings in ("user.ini", "global.ini"):
        try:
            name = ini(config / settings).get("Basic", "ProfileDir", fallback="")
            if not name or Path(name).name != name or name in (".", ".."):
                continue
            profile = ini(config / "basic/profiles" / name / "basic.ini")
            width, height = (profile.getint("Video", key) for key in ("BaseCX", "BaseCY"))
            if 32 <= width <= 16384 and 32 <= height <= 16384:
                return width, height
        except (ValueError, configparser.Error, OSError):
            pass
    return 1920, 1080


def scene_document(folder, width, height):
    def source(name, kind, **settings):
        return {"name": name, "id": kind, "versioned_id": kind, "uuid": str(uuid.uuid4()),
                "enabled": True, "volume": 1.0, "settings": settings}

    video = source(VIDEO, CAPTURE, capture_mode="any_fullscreen", capture_audio=False, priority=2)
    video["private_settings"] = {"game_picker_auto": True}
    audio = source(AUDIO, SOUND, window="", priority=2)
    items = []
    for index, src in enumerate((video, audio), start=1):
        item = {"name": src["name"], "source_uuid": src["uuid"], "id": index, "visible": True,
                "align": 5, "pos": {"x": 0.0, "y": 0.0}, "scale": {"x": 1.0, "y": 1.0},
                "pos_rel": {"x": -width / height, "y": -1.0}, "scale_rel": {"x": 1.0, "y": 1.0},
                "scale_ref": {"x": float(width), "y": float(height)}}
        if src is video:
            item.update(bounds_type=2, bounds_align=0, bounds={"x": float(width), "y": float(height)},
                        bounds_rel={"x": 2 * width / height, "y": 2.0})
        items.append(item)
    scene = source("Игра", "scene", id_counter=len(items), items=items)
    return {"name": COLLECTION, "version": 2, "resolution": {"x": width, "y": height},
            "sources": [video, audio, scene], "groups": [], "scene_order": [{"name": scene["name"]}],
            "current_scene": scene["name"], "current_program_scene": scene["name"],
            "modules": {"scripts-tool": [{"path": (folder / "picker.lua").as_posix(), "settings": {}}]}}


def is_ready(doc, folder):
    try:
        sources = {(s["name"], s["id"]) for s in doc["sources"]}
        return ({(VIDEO, CAPTURE), (AUDIO, SOUND)} <= sources and
                any(Path(entry["path"]) == folder / "picker.lua" for entry in doc["modules"]["scripts-tool"]))
    except (KeyError, TypeError):
        return False


def existing_collection(config, folder):
    # Reuse an existing installation only if its script expects our request mailbox.
    conflict = False
    legacy = False
    for path in (config / "basic/scenes").glob("*.json"):
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
            name = doc.get("name", "")
        except (OSError, ValueError, AttributeError):
            continue
        if name == COLLECTION:
            if is_ready(doc, folder):
                return COLLECTION
            conflict = True
        if name == LEGACY and (config / "basic/profiles" / LEGACY).is_dir() and is_ready(doc, folder):
            legacy = True
    if legacy:
        return LEGACY
    if conflict:
        raise ValueError(f"В OBS уже есть другая коллекция «{COLLECTION}». Переименуй её в OBS и повтори.")
    return None


def prepare_obs(config, folder):
    if not all((folder / f).is_file() for f in ("game_window.lua", "picker.lua")):
        raise ValueError("Не найдены скрипты захвата. Переустанови приложение.")
    current = existing_collection(config, folder)
    if current:
        return current
    if obs_running():
        raise ValueError("Закрой OBS обычным способом и нажми «Настроить захват» ещё раз.")
    if not any((config / "basic/profiles").glob("*/basic.ini")):
        raise ValueError("Сначала запусти OBS, заверши его начальную настройку и закрой OBS.")
    scenes = config / "basic/scenes"
    scenes.mkdir(parents=True, exist_ok=True)
    target = scenes / "Stream_Presets.json"
    if target.exists():
        raise ValueError("Файл Stream_Presets.json уже занят. Существующий файл оставлен без изменений.")
    doc = scene_document(folder, *canvas(config))
    with tempfile.TemporaryDirectory(dir=scenes) as tmp:
        staged = Path(tmp) / "collection.json"
        staged.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
        # On Windows rename fails rather than overwriting a newly appeared destination.
        staged.rename(target)
    return COLLECTION
