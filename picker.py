import ctypes
import json
import os
import re
import subprocess
import sys
import time
import tkinter as tk
import unicodedata
import uuid
from pathlib import Path
from tkinter import messagebox, ttk

from obs_setup import LEGACY, existing_collection, find_obs, obs_config, obs_running

HERE = Path(__file__).resolve().parent
DATA = Path(os.environ["LOCALAPPDATA"]) / "OBSGamePicker"
CATALOG = (DATA if getattr(sys, "frozen", False) else HERE) / "games.json"
REQUEST = HERE / "request.json"
SETTINGS = DATA / ("installed.json" if getattr(sys, "frozen", False) else "launcher.json")


def read(path):
    for attempt in range(5):
        try:
            return json.loads(path.read_text(encoding="utf-8-sig"))
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(.02)


def write(path, data):
    temp = path.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        for attempt in range(5):
            try:
                os.replace(temp, path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(.02)
    finally:
        temp.unlink(missing_ok=True)


def key(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if c.isalnum())


def parts(window):
    return [v.replace("#3A", ":").replace("#22", "#").strip() for v in window.rsplit(":", 2)]


def find_game(query, games):
    for game in games:
        if key(query) in {key(n) for n in [game["name"], *game["aliases"]]}:
            return game
    return None


def match_windows(query, windows):
    wanted = key(query)
    if not wanted:
        return []
    matches = []
    with_suffix = []
    for window in windows:
        title, _, exe = parts(window)
        # Only auto-select a matching game title or executable. Browsers and
        # store clients sometimes display the title of a game in their window.
        if exe.casefold() in {"firefox.exe", "chrome.exe", "msedge.exe", "opera.exe", "steam.exe",
                              "steamwebhelper.exe", "epicgameslauncher.exe", "discord.exe", "obs64.exe"}:
            continue
        short_exe = re.sub(r"(?:[-_](?:win64|win32|shipping))+$", "", Path(exe).stem, flags=re.I)
        if wanted in {key(title), key(short_exe)}:
            matches.append(window)
        elif key(re.split(r"\s+(?:[-–—]\s+)?(?:\(?DirectX|\(?DX\s*\d|\(?D3D\d|\(?v\d+\.)",
                          title, maxsplit=1, flags=re.I)[0]) == wanted:
            with_suffix.append(window)
    return matches or with_suffix


def settings():
    try:
        config = read(SETTINGS)
        return config if isinstance(config, dict) else {}
    except (OSError, ValueError):
        return {}


def start_obs(executable, collection):
    if not obs_running():
        args = [str(executable), "--collection", collection]
        if collection == LEGACY:
            args.extend(["--profile", LEGACY])
        subprocess.Popen(args, cwd=executable.parent)


class Picker:
    def __init__(self, root):
        self.root = root
        try:
            self.games = read(CATALOG)
        except FileNotFoundError:
            self.games = read(HERE / "games.example.json")
        self.request_id = None
        self.timer = None
        self.choices = []
        self.query = ""
        self.deadline = 0
        self.captured_game = ""
        self.stream_editor = None
        self.wizard = None
        self.collection = ""
        root.title("OBS Stream Presets")
        root.minsize(530, 220)
        box = ttk.Frame(root, padding=18)
        box.pack(fill="both", expand=True)
        box.columnconfigure(0, weight=1)
        ttk.Button(box, text="Включить автозахват игр", command=self.automatic).grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 12))
        ttk.Label(box, text="Выбор конкретной игры по названию или открытому окну").grid(
            row=1, column=0, columnspan=2, sticky="w")
        self.entry = ttk.Combobox(box, width=40)
        self.entry.grid(row=2, column=0, sticky="ew", pady=6)
        self.refresh_names()
        self.entry.focus_set()
        self.go = ttk.Button(box, text="Найти окно игры", command=self.begin)
        self.go.grid(row=2, column=1, padx=(8, 0))
        self.entry.bind("<Return>", lambda event: self.begin())
        self.status = tk.StringVar(value="Автозахват работает и для игр в окне. Для ручного выбора можно оставить название пустым.")
        ttk.Label(box, textvariable=self.status, wraplength=535).grid(row=3, column=0, columnspan=2,
                                                                     sticky="w", pady=8)
        self.windows = ttk.Combobox(box, state="readonly")
        self.confirm = ttk.Button(box, text="Выбрать это окно", command=self.choose_window)
        self.windows.grid(row=4, column=0, sticky="ew", pady=4)
        self.confirm.grid(row=4, column=1, padx=(8, 0))
        self.hide_windows()
        ttk.Separator(box).grid(row=5, column=0, columnspan=2, sticky="ew", pady=8)
        ttk.Button(box, text="Оформить эфир…", command=self.open_stream).grid(row=6, column=0, sticky="w")
        ttk.Button(box, text="Мастер настройки…", command=self.setup).grid(row=6, column=1, sticky="e")
        root.protocol("WM_DELETE_WINDOW", self.close)

    def setup(self):
        if self.wizard is not None and self.wizard.winfo_exists():
            self.wizard.lift()
            return
        from setup_window import SetupWindow
        self.cancel()

        def finish(config):
            DATA.mkdir(parents=True, exist_ok=True)
            write(SETTINGS, config)
            if config.get("collection"):
                self.status.set("Готово. Нажми «Включить автозахват игр», чтобы подключиться к OBS.")
            else:
                self.status.set("Введи название игры и нажми «Оформить эфир…». Захват можно настроить позже.")

        self.wizard = SetupWindow(self.root, HERE, settings(), finish)

    def refresh_names(self):
        self.entry["values"] = sorted((g["name"] for g in self.games), key=str.casefold)

    def hide_windows(self):
        self.windows.grid_remove()
        self.confirm.grid_remove()

    def cancel(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None
        if self.request_id:
            if REQUEST.exists() and read(REQUEST).get("id") == self.request_id:
                REQUEST.unlink(missing_ok=True)
            (HERE / f"reply-{self.request_id}.json").unlink(missing_ok=True)
            self.request_id = None

    def close(self):
        if self.stream_editor is not None and self.stream_editor.winfo_exists():
            self.stream_editor.close()
            if self.stream_editor.winfo_exists():
                return
        self.cancel()
        self.root.destroy()

    def stream_game(self):
        query = self.entry.get().strip()
        match = find_game(query, self.games) if query else None
        return match["name"] if match else query or self.captured_game

    def remember_window(self, window):
        self.captured_game = ""
        if not window or len(parts(window)) != 3:
            return
        title, _, exe = parts(window)
        matches = [g for g in self.games if parts(g["window"])[-1].casefold() == exe.casefold()]
        self.captured_game = matches[0]["name"] if len(matches) == 1 else title or Path(exe).stem

    def open_stream(self):
        if self.stream_editor is not None and self.stream_editor.winfo_exists():
            self.stream_editor.lift()
            return
        game = self.stream_game()
        if not game:
            self.status.set("Выбери игру в списке выше или введи её название. Можно оформить эфир до запуска игры.")
            self.entry.focus_set()
            return
        from stream_window import StreamWindow
        path = Path(os.environ["LOCALAPPDATA"]) / "OBSGamePicker" / "stream_presets.json"

        def save(prefs):
            path.parent.mkdir(parents=True, exist_ok=True)
            write(path, prefs)

        try:
            prefs = read(path) if path.is_file() else {}
            self.stream_editor = StreamWindow(self.root, game, prefs, save)
        except (OSError, ValueError, RuntimeError) as exc:
            messagebox.showerror("Оформление эфира", str(exc), parent=self.root)

    def connect(self):
        self.cancel()
        self.hide_windows()
        self.choices = []
        self.windows.set("")
        self.query = self.entry.get().strip()
        try:
            executable = find_obs(settings().get("obs", ""))
            self.collection = existing_collection(obs_config(), HERE)
            if not executable or not self.collection:
                self.setup()
                return False
            start_obs(executable, self.collection)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            self.status.set(f"Не удалось открыть OBS. {e}")
            return False
        return True

    def automatic(self):
        if self.connect():
            self.status.set(f"Подключаю автозахват. Если OBS открыт, выбери коллекцию «{self.collection}».")
            self.request({"op": "auto"}, self.auto_status)

    def auto_status(self, result):
        self.remember_window(result.get("audio", ""))
        if not result.get("auto"):
            self.status.set("Сейчас выбрана конкретная игра.")
            return
        window = result.get("audio", "")
        if window:
            self.status.set(f"Автозахват включён. Картинка и звук — {parts(window)[2]}.")
        else:
            self.status.set("Автозахват включён. Открой игру и перейди в её окно. "
                            "Если OBS её не увидит, нажми «Найти окно игры».")
        self.timer = self.root.after(1800, self.request, {"op": "status"}, self.auto_status)

    def begin(self):
        if not self.connect():
            return
        game = find_game(self.query, self.games)
        if game:
            self.select(game)
        else:
            self.status.set("Ищу окно игры. Если игра закрыта, запусти её.")
            self.discover()

    def request(self, data, callback):
        self.cancel()
        self.request_id = uuid.uuid4().hex
        self.deadline = time.monotonic() + 55
        write(REQUEST, dict(data, id=self.request_id, expires=int(time.time()) + 55))
        self.wait(callback)

    def wait(self, callback):
        self.timer = None
        path = HERE / f"reply-{self.request_id}.json"
        if path.exists():
            response = read(path)
            self.cancel()
            if response.get("error"):
                self.status.set(response["error"])
            else:
                callback(response)
        elif time.monotonic() >= self.deadline:
            self.cancel()
            target = "профиль и коллекцию" if self.collection == LEGACY else "коллекцию сцен"
            self.status.set(f"Нет ответа от OBS. Выбери {target} «{self.collection}» и повтори.")
        else:
            self.timer = self.root.after(200, self.wait, callback)

    def discover(self):
        self.request({"op": "windows"}, self.show_windows)

    def show_windows(self, response):
        options = list(dict.fromkeys(r["window"] for r in response.get("windows", [])
                                     if len(parts(r["window"])) == 3))
        matches = match_windows(self.query, options)
        if len(matches) == 1:
            self.new_game(matches[0])
            return
        choices = matches or options
        if choices != self.choices:
            old = self.windows.get()
            self.choices = choices
            labels = [f"{parts(w)[0]}  [{parts(w)[2]}]  ({parts(w)[1]})" for w in choices]
            self.windows["values"] = labels
            self.windows.set(old if old in labels else "")
        if choices:
            self.windows.grid()
            self.confirm.grid()
            if not self.query or matches:
                self.status.set("Выбери открытое окно игры в списке ниже.")
            else:
                self.status.set("Жду окно с таким названием. Если игра уже открыта под другим именем, выбери её окно ниже.")
        else:
            self.hide_windows()
            self.status.set("Жду запуска игры. Можно оставить это окно открытым.")
        self.timer = self.root.after(2500, self.discover)

    def choose_window(self):
        index = self.windows.current()
        if 0 <= index < len(self.choices):
            self.cancel()
            self.new_game(self.choices[index])

    def new_game(self, window):
        title, _, exe = parts(window)
        self.select({"name": self.query or title or exe, "window": window, "volume": 1.0, "aliases": []},
                    discovered=True)

    def select(self, game, discovered=False):
        self.hide_windows()
        self.status.set(f"Подключаю «{game['name']}» к картинке и звуку в OBS…")

        def done(result):
            if result.get("video") != game["window"] or result.get("audio") != game["window"]:
                self.status.set("OBS не подтвердил обе привязки. Нажми «Выбрать игру» ещё раз.")
                return
            if self.query and not find_game(game["name"], self.games):
                self.games.append(game)
                CATALOG.parent.mkdir(parents=True, exist_ok=True)
                write(CATALOG, self.games)
                self.refresh_names()
            self.captured_game = game["name"]
            self.status.set(f"Готово. Картинка и звук привязаны к {parts(game['window'])[2]}. "
                            "Захват появится, когда игра запущена.")
            if result.get("auto"):
                self.timer = self.root.after(1800, self.request, {"op": "status"}, self.auto_status)
        self.request({"op": "select", "window": game["window"], "volume": game["volume"],
                      "keep_auto": discovered}, done)


if __name__ == "__main__":
    # A single picker owns the request mailbox.
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = ctypes.c_void_p
    mutex = kernel.CreateMutexW(None, False, "Local\\OBSStreamPresetsGamePicker")
    exists = ctypes.get_last_error() == 183
    app = tk.Tk()
    icon = HERE / "presets.ico"
    if icon.is_file():
        app.iconbitmap(default=str(icon))
    if exists:
        app.withdraw()
        messagebox.showinfo("Выбрать игру", "Окно выбора игры уже открыто.")
    else:
        picker = Picker(app)
        if not settings().get("complete"):
            app.after(100, picker.setup)
        app.mainloop()
