"""Setup assistant shared by the Windows package and source launcher."""
from pathlib import Path
import os
import subprocess
import tkinter as tk
from tkinter import filedialog, ttk

from obs_setup import find_obs, obs_config, prepare_obs
from stream_api import NAMES
from stream_auth import Auth
from stream_window import account_details, background, open_page


class SetupWindow(tk.Toplevel):
    def __init__(self, parent, folder, config, finish):
        super().__init__(parent)
        self.title("Настройка OBS Stream Presets")
        self.transient(parent)
        self.resizable(False, False)
        self.grab_set()
        self.folder, self.finish = folder, finish
        self.config = dict(config)
        self.auth = Auth()
        self.busy = False
        self.protocol("WM_DELETE_WINDOW", self.dismiss)
        self.header = tk.Frame(self, bg="#19283d", padx=22, pady=18)
        self.header.pack(fill="x")
        self.step = tk.StringVar(self)
        self.heading = tk.StringVar(self)
        tk.Label(self.header, textvariable=self.step, bg="#19283d", fg="#69e1ca",
                 font=("Segoe UI", 9, "bold")).pack(anchor="w")
        tk.Label(self.header, textvariable=self.heading, bg="#19283d", fg="white",
                 font=("Segoe UI", 16, "bold")).pack(anchor="w")
        self.page = ttk.Frame(self, padding=22)
        self.page.pack(fill="both", expand=True)
        self.page.columnconfigure(0, weight=1)
        self.message = tk.StringVar(self)
        self.path = tk.StringVar(self, value=str(find_obs(config.get("obs", "")) or ""))
        self.capture()

    def dismiss(self):
        if self.busy:
            self.bell()
            return
        self.auth.close()
        self.destroy()

    def reset(self, index, title):
        for child in self.page.winfo_children():
            child.destroy()
        self.step.set(f"OBS STREAM PRESETS    /    ШАГ {index} ИЗ 2")
        self.heading.set(title)
        self.message.set("")

    def paragraph(self, row, text):
        ttk.Label(self.page, text=text, wraplength=500, justify="left").grid(
            row=row, columnspan=2, sticky="w", pady=(0, 12))

    def status(self, row):
        ttk.Label(self.page, textvariable=self.message, foreground="#125a67", wraplength=500,
                  justify="left").grid(row=row, columnspan=2, sticky="w", pady=12)

    def capture(self):
        self.reset(1, "Настроим захват игры")
        self.paragraph(0, "При первом запуске открой OBS Studio, заверши его начальную настройку "
                       "и закрой OBS. Мастер использует обычную установку OBS для Windows.")
        ttk.Label(self.page, text="Путь к OBS Studio").grid(row=1, column=0, sticky="w")
        ttk.Entry(self.page, width=58, textvariable=self.path, state="readonly").grid(
            row=2, column=0, sticky="ew", pady=(4, 12))
        ttk.Button(self.page, text="Обзор…", command=self.browse).grid(
            row=2, column=1, padx=(8, 0), pady=(4, 12))
        self.paragraph(3, "Создадим отдельную коллекцию «Stream Presets» с картинкой и звуком игры. "
                       "Текущий профиль останется прежним. Камеру, микрофон и другие источники "
                       "можно добавить в OBS самостоятельно.")
        ttk.Button(self.page, text="Скачать OBS Studio", command=lambda: self.link(
            "https://obsproject.com/download")).grid(row=4, column=0, sticky="w")
        self.status(5)
        self.message.set("OBS найден." if self.path.get() else "Установи OBS или укажи файл obs64.exe.")
        footer = ttk.Frame(self.page)
        footer.grid(row=6, columnspan=2, sticky="ew")
        ttk.Button(footer, text="Только оформление эфира", command=self.accounts).pack(side="left")
        ttk.Button(footer, text="Настроить захват", command=self.prepare).pack(side="right")

    def browse(self):
        path = filedialog.askopenfilename(parent=self, title="Выберите obs64.exe",
                                          filetypes=[("OBS Studio", "obs64.exe")])
        if path:
            self.path.set(path)
            self.message.set("Проверь путь и нажми «Настроить захват».")

    def prepare(self):
        exe = Path(self.path.get())
        if exe.name.lower() != "obs64.exe" or not exe.is_absolute() or not exe.is_file():
            self.message.set("Укажи путь к obs64.exe через «Обзор…».")
            return
        if any((exe.parent.parent.parent / flag).exists() for flag in ("portable_mode", "portable_mode.txt")):
            self.message.set("Обнаружена переносная версия. Выбери обычную установку OBS или только оформление.")
            return
        try:
            collection = prepare_obs(obs_config(), self.folder)
        except (ValueError, OSError, subprocess.SubprocessError) as exc:
            self.message.set(str(exc))
            return
        self.config.update(obs=str(exe), collection=collection)
        self.accounts()

    def link(self, url):
        try:
            open_page(url)
        except RuntimeError as exc:
            self.message.set(str(exc))

    def accounts(self):
        self.reset(2, "Подключим площадки")
        if self.config.get("collection"):
            self.message.set("Захват настроен. Коллекция «" + self.config["collection"] + "».")
        self.paragraph(0, "Этот шаг можно пропустить. Для автоматического заполнения войди в свои "
                       "аккаунты через Firefox. Для YouTube и Kick также нужны данные приложений API.")
        buttons = ttk.Frame(self.page)
        buttons.grid(row=1, columnspan=2, sticky="w", pady=(0, 14))
        self.controls = []
        for label, fn in [("Открыть Firefox", self.firefox),
                          ("Скачать Firefox", lambda: self.link("https://www.mozilla.org/firefox/new/"))]:
            button = ttk.Button(buttons, text=label, command=fn)
            button.pack(side="left", padx=(0, 6))
            self.controls.append(button)
        for row, name in enumerate(("youtube", "kick"), start=2):
            try:
                present = self.auth.connected(name)
            except RuntimeError as exc:
                self.message.set(str(exc))
                present = False
            text = NAMES[name] + (" · Вход сохранён" if present else " · Подключить аккаунт")
            btn = ttk.Button(self.page, text=text, command=lambda p=name: self.connect(p))
            btn.grid(row=row, column=0, sticky="ew", pady=3)
            self.controls.append(btn)
        self.paragraph(4, "\nДля Twitch укажи логин канала в окне «Оформить эфир…». "
                       "При следующем запуске мастер доступен по кнопке «Мастер настройки…».")
        self.status(5)
        back = ttk.Button(self.page, text="Назад", command=self.capture)
        back.grid(row=6, column=0, sticky="w")
        done = ttk.Button(self.page, text="Готово", command=self.complete)
        done.grid(row=6, column=1, sticky="e")
        self.controls.extend((back, done))

    def firefox(self):
        exe = Path(os.environ["ProgramFiles"]) / "Mozilla Firefox/firefox.exe"
        if not exe.is_file():
            self.message.set("Установи Firefox в стандартную папку Program Files.")
            return
        try:
            subprocess.Popen([str(exe), "https://www.twitch.tv/", "https://studio.youtube.com/",
                              "https://dashboard.kick.com/stream"])
        except OSError as exc:
            self.message.set(str(exc))

    def connect(self, platform):
        try:
            details = account_details(self, platform, self.auth.credentials(platform))
        except RuntimeError as exc:
            self.message.set(str(exc))
            return
        if not details:
            return
        self.busy = True
        self.message.set("Заверши вход в браузере…")
        for widget in self.controls:
            widget.state(["disabled"])

        def finish(message):
            self.busy = False
            for widget in self.controls:
                widget.state(["!disabled"])
            self.message.set(message)

        def connected(_):
            self.accounts()
            finish(NAMES[platform] + " подключён.")

        background(self, lambda: self.auth.connect(platform, credentials=details),
                   connected, lambda exc: finish(str(exc)))

    def complete(self):
        try:
            self.finish(dict(self.config, complete=True))
        except OSError as exc:
            self.message.set("Не удалось сохранить настройки. " + str(exc))
            return
        self.dismiss()
