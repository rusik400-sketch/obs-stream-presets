"""Tk editor for one game's stream metadata."""
import json
import queue
import re
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk
from urllib.parse import quote

from stream_api import NAMES, Studio, TWITCH_LABELS, YouTubeApiDisabled, content_settings, validate_fields
from stream_browser import firefox_editor


TWITCH_MANAGER = "https://dashboard.twitch.tv/stream-manager"


def twitch_editor(description):
    channels = {login.lower() for login in re.findall(
        r"(?<![\w./])(?:https?://)?(?:www\.)?twitch\.tv/([a-z0-9_]{2,25})(?=[/?#\s]|$)",
        description, re.I | re.ASCII)}
    channels -= {"videos", "directory", "downloads", "settings", "subscriptions", "popout"}
    if len(channels) != 1:
        return TWITCH_MANAGER
    return f"https://dashboard.twitch.tv/popout/u/{channels.pop()}/stream-manager/edit-stream-info"


def open_page(url):
    try:
        if webbrowser.open(url):
            return
    except (OSError, webbrowser.Error):
        pass
    raise RuntimeError("Не удалось открыть браузер. Проверь браузер по умолчанию в Windows.")


def background(window, work, done, failed):
    """Workers do I/O only. Tk widgets and callbacks belong to the UI thread."""
    result = queue.Queue()
    root = window._root()

    def execute():
        try:
            result.put((True, work()))
        except Exception as exc:
            result.put((False, exc))

    def poll():
        if not window.winfo_exists():
            return
        try:
            ok, value = result.get_nowait()
        except queue.Empty:
            root.after(60, poll)
            return
        (done if ok else failed)(value)

    threading.Thread(target=execute, daemon=True).start()
    root.after(60, poll)


def dialog(parent, title):
    previous_grab = parent.grab_current()
    top = tk.Toplevel(parent)
    top.title(title)
    top.transient(parent)
    top.columnconfigure(0, weight=1)
    box = ttk.Frame(top, padding=14)
    box.grid(sticky="nsew")
    box.columnconfigure(0, weight=1)
    top.grab_set()
    def restore(event):
        if event.widget is top and previous_grab is not None and previous_grab.winfo_exists():
            previous_grab.grab_set()
    top.bind("<Destroy>", restore)
    return top, box


def choose_target(parent, platform, rows, query, search=None, *, publishing=False):
    top, box = dialog(parent, "Выбрать эфир YouTube" if not search else "Категория · " + NAMES[platform])
    term = tk.StringVar(top, value=query)
    status = tk.StringVar(top)
    choices = []
    answer = []
    if search:
        entry = ttk.Entry(box, textvariable=term)
        entry.grid(row=0, column=0, sticky="ew", pady=5)
    listing = tk.Listbox(box, width=72 if search else 96, height=8 if search else 5, exportselection=False)
    listing.grid(row=1, column=0, columnspan=2, sticky="ew")
    ttk.Label(box, textvariable=status, wraplength=510).grid(row=2, column=0, columnspan=2, sticky="w", pady=4)

    def display(items):
        choices[:] = items
        listing.delete(0, "end")
        for _, name in items:
            listing.insert("end", name)
        if search:
            status.set("Выбери строку из списка." if items else "Совпадений нет. Уточни название игры.")
        else:
            status.set("Выбери эфир. Время указано по часам компьютера.")
            if len(items) == 1:
                listing.selection_set(0)
                status.set(items[0][1])

    def accept(event=None):
        if listing.curselection():
            answer.append(choices[listing.curselection()[0]])
            top.destroy()

    if search:
        def search_now(event=None):
            if find.instate(["disabled"]):
                return
            text = term.get().strip()
            if not text:
                return
            display([])
            status.set("Ищу категорию…")
            find.state(["disabled"])

            def finished(items):
                find.state(["!disabled"])
                display(items)

            def error(exc):
                find.state(["!disabled"])
                status.set(str(exc))

            background(top, lambda: search(text), finished, error)

        find = ttk.Button(box, text="Найти", command=search_now)
        find.grid(row=0, column=1, padx=(6, 0))
        entry.bind("<Return>", search_now)
    else:
        def preview(event):
            if listing.curselection():
                status.set(choices[listing.curselection()[0]][1])
        listing.bind("<<ListboxSelect>>", preview)
    controls = ttk.Frame(box)
    controls.grid(row=3, column=0, columnspan=2, sticky="e", pady=4)
    ttk.Button(controls, text="Отмена", command=top.destroy).pack(side="left", padx=5)
    action = "Выбрать и применить" if publishing else "Выбрать"
    ttk.Button(controls, text=action, command=accept).pack(side="left")
    listing.bind("<Double-Button-1>", accept)
    listing.bind("<Return>", accept)
    display(rows)
    parent.wait_window(top)
    return answer[0] if answer else None


def content_dialog(parent, game, current):
    top, box = dialog(parent, "Возраст и метки · " + game)
    ttk.Label(box, text="Настройки только для этой игры", font=("Segoe UI", 11, "bold")).grid(
        row=0, columnspan=2, sticky="w")
    ttk.Label(box, text="Без галочки или с «Не менять» прежние отметки на площадке сохранятся.",
              wraplength=480).grid(row=1, columnspan=2, sticky="w", pady=(3, 10))
    flags = {}
    for row, (platform, text) in enumerate([
            ("youtube", "YouTube · Не для детей и только для зрителей 18+"),
            ("kick", "Kick · Только для взрослых 18+")], start=2):
        flags[platform] = tk.BooleanVar(top, value=current.get(platform, False))
        ttk.Checkbutton(box, text=text, variable=flags[platform]).grid(
            row=row, columnspan=2, sticky="w", pady=2)
    ttk.Label(box, text="Метки Twitch", font=("Segoe UI", 10, "bold")).grid(
        row=4, columnspan=2, sticky="w", pady=(12, 4))
    choices = {}
    states = ("Не менять", "Включить", "Выключить")
    for row, (key, name) in enumerate(TWITCH_LABELS.items(), start=5):
        ttk.Label(box, text=name, wraplength=345).grid(row=row, column=0, sticky="w", pady=4)
        choice = ttk.Combobox(box, state="readonly", width=15, values=states)
        choice.current({None: 0, True: 1, False: 2}[current.get("twitch", {}).get(key)])
        choice.grid(row=row, column=1, sticky="e", padx=(12, 0), pady=3)
        choices[key] = choice
    ttk.Label(box, wraplength=480, text="Метка игры для взрослых зависит от рейтинга игры на Twitch. "
              "Если площадка заблокировала метку, утилита сообщит об этом.").grid(
        row=11, columnspan=2, sticky="w", pady=8)
    answer = []

    def accept():
        settings = {p: flag.get() for p, flag in flags.items()}
        settings["twitch"] = {key: choice.current() == 1 for key, choice in choices.items() if choice.current()}
        answer.append(content_settings(settings))
        top.destroy()

    buttons = ttk.Frame(box)
    buttons.grid(row=12, columnspan=2, sticky="e", pady=(5, 0))
    ttk.Button(buttons, text="Отмена", command=top.destroy).pack(side="left", padx=6)
    ttk.Button(buttons, text="Запомнить для игры", command=accept).pack(side="left")
    parent.wait_window(top)
    return answer[0] if answer else None


def account_details(parent, platform, credentials):
    from stream_auth import SETUP
    setup = SETUP[platform]
    top, box = dialog(parent, "Подключение · " + NAMES[platform])
    ttk.Label(box, text=setup["help"], wraplength=490, justify="left").grid(
        row=0, column=0, columnspan=2, sticky="w", pady=4)
    ttk.Button(box, text="Открыть настройки приложения", command=lambda: webbrowser.open(setup["url"])).grid(
        row=1, column=0, columnspan=2, sticky="w", pady=5)
    ttk.Label(box, text="Адрес возврата (Redirect URL)").grid(row=2, column=0, sticky="w")
    redirect_value = tk.StringVar(top, value=setup["redirect"])
    redirect = ttk.Entry(box, textvariable=redirect_value, width=66, state="readonly")
    redirect.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 6))
    client, secret = (tk.StringVar(top, value=item) for item in credentials)
    ttk.Label(box, text="Client ID").grid(row=4, column=0, sticky="w")
    ttk.Entry(box, textvariable=client).grid(row=5, column=0, columnspan=2, sticky="ew", pady=(0, 5))
    if platform != "twitch":
        ttk.Label(box, text="Client secret").grid(row=6, column=0, sticky="w")
        ttk.Entry(box, textvariable=secret, show="•").grid(row=7, column=0, columnspan=2, sticky="ew")
    if platform == "youtube":
        def import_google():
            path = filedialog.askopenfilename(parent=top, filetypes=[("Google OAuth JSON", "*.json")])
            if not path:
                return
            try:
                with open(path, encoding="utf-8-sig") as file:
                    config = json.load(file)["installed"]
                client.set(config["client_id"])
                secret.set(config["client_secret"])
            except (OSError, ValueError, KeyError, TypeError):
                messagebox.showerror("YouTube", "Выбери JSON для приложения типа Desktop app.", parent=top)
        ttk.Button(box, text="Загрузить JSON от Google…", command=import_google).grid(row=8, column=0, sticky="w", pady=6)
    result = []

    def accept():
        if not client.get().strip() or (platform != "twitch" and not secret.get().strip()):
            messagebox.showinfo(NAMES[platform], "Заполни данные приложения.", parent=top)
            return
        result.append((client.get().strip(), secret.get().strip()))
        top.destroy()

    ttk.Button(box, text="Войти через браузер", command=accept).grid(row=9, column=0, columnspan=2, sticky="e", pady=7)
    parent.wait_window(top)
    return result[0] if result else None


class StreamWindow(tk.Toplevel):
    def __init__(self, parent, game, prefs, save, *, auth=None, studio=None):
        if auth is None:
            from stream_auth import Auth
            auth = Auth()
        super().__init__(parent)
        self.title("Оформление эфира · " + game)
        self.transient(parent)
        self.grab_set()
        self.auth = auth
        self.studio = studio or Studio(auth)
        self.game, self.prefs, self.save = game, prefs, save
        self.preset = prefs.setdefault("games", {}).setdefault(game, {})
        self.categories = self.preset.setdefault("categories", {})
        self.video = None
        self.pending_game = None
        self.busy = False
        self.failed = []
        self.controls = []
        self.columnconfigure(0, weight=1)
        box = ttk.Frame(self, padding=16)
        box.grid(sticky="nsew")
        box.columnconfigure(1, weight=1)
        self.headline = tk.StringVar(self, value=self.preset.get("title", game))
        self.tags = tk.StringVar(self, value=", ".join(self.preset.get("tags", [])))
        self.notice = tk.StringVar(self)
        for row, (label, var) in enumerate([("Заголовок", self.headline), ("Теги через запятую", self.tags)]):
            ttk.Label(box, text=label).grid(row=row*2, column=0, columnspan=4, sticky="w")
            field = ttk.Entry(box, textvariable=var, width=72)
            field.grid(row=row*2+1, column=0, columnspan=4, sticky="ew", pady=(2, 7))
            self.controls.append(field)
        ttk.Label(box, text="Общее описание для YouTube").grid(row=4, column=0, columnspan=4, sticky="w")
        self.description = tk.Text(box, height=4, width=55, wrap="word", undo=True)
        self.description.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(3, 1))
        self.description.insert("1.0", prefs.get("description", ""))
        options = ttk.Frame(box)
        options.grid(row=6, column=0, columnspan=4, sticky="ew", pady=(0, 7))
        options.columnconfigure(1, weight=1)
        ttk.Label(options, text="Пустые теги и описание сохраняют текущие значения на площадке.").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        default_game = self.categories.get("kick", ["", game])[1]
        self.search_game = tk.StringVar(self, value=self.preset.get("search_game", default_game))
        ttk.Label(options, text="Игра для поиска").grid(row=1, column=0, sticky="w", padx=(0, 8))
        game_entry = ttk.Entry(options, textvariable=self.search_game)
        game_entry.grid(row=1, column=1, sticky="ew")
        self.controls.append(game_entry)
        self.content = content_settings(self.preset.get("content"))
        content_button = ttk.Button(options, text="Возраст и метки…", command=self.edit_content)
        content_button.grid(row=2, column=0, sticky="w", pady=(7, 0))
        self.controls.append(content_button)
        self.content_summary = tk.StringVar(self)
        ttk.Label(options, textvariable=self.content_summary, wraplength=380).grid(
            row=2, column=1, sticky="w", padx=8, pady=(7, 0))
        self.refresh_content()
        self.auto_browser = tk.BooleanVar(self, value=prefs.get("auto_browser", True))
        url = twitch_editor(prefs.get("description", ""))
        login = url.split("/u/")[1].split("/")[0] if url != TWITCH_MANAGER else ""
        self.twitch_login = tk.StringVar(self, value=prefs.get("twitch_login", login))
        self.selected, self.status = {}, {}
        for index, (p, name) in enumerate(NAMES.items()):
            row = 7 + index * 2
            self.selected[p] = tk.BooleanVar(self, value=p in prefs.get("selected", ["youtube"]))
            check = ttk.Checkbutton(box, text=name, variable=self.selected[p])
            check.grid(row=row, column=0, sticky="w")
            choose = ttk.Button(box, text="Найти эфир…" if p == "youtube" else "Категория…",
                                command=lambda p=p: self.pick(p))
            choose.grid(row=row, column=2, sticky="e", padx=3)
            connect = ttk.Button(box, text="Настроить API…" if p == "twitch" else "Аккаунт…",
                                 command=lambda p=p: self.connect(p))
            connect.grid(row=row, column=3, sticky="e")
            self.controls.extend([check, choose, connect])
            connected = False
            try:
                connected = auth.connected(p)
                msg = "Подключён" if connected else "Подключи аккаунт"
                if p == "youtube" and connected:
                    msg = "Подключён · Нажми «Найти эфир…», выбери трансляцию и примени оформление."
                if p == "twitch" and not connected:
                    msg = "Firefox · При применении обновлю заголовок и категорию, добавлю теги."
            except RuntimeError as exc:
                msg = str(exc)
            if p == "youtube":
                self.enable_api = ttk.Button(box, text="Включить API", command=self.open_api)
                self.enable_api.grid(row=row, column=1, sticky="e")
                self.enable_api.grid_remove()
                self.controls.append(self.enable_api)
            if p == "twitch":
                self.twitch_category = choose
                if not connected:
                    choose.grid_remove()
                self.login_box = ttk.Frame(box)
                self.login_box.grid(row=row, column=1, sticky="w")
                ttk.Label(self.login_box, text="Канал @").pack(side="left")
                channel = ttk.Entry(self.login_box, width=15, textvariable=self.twitch_login)
                channel.pack(side="left")
                self.controls.append(channel)
                if connected:
                    self.login_box.grid_remove()
                browser = ttk.Button(box, text="Вручную…", command=self.open_twitch)
                browser.grid(row=row, column=1 if connected else 2, sticky="e", padx=3)
                self.twitch_manual = browser
                self.controls.append(browser)
            if p in self.categories:
                msg += " · " + self.categories[p][1]
            self.status[p] = tk.StringVar(self, value=msg)
            ttk.Label(box, textvariable=self.status[p], wraplength=510).grid(
                row=row+1, column=0, columnspan=4, sticky="w", pady=(0, 5))
        self.youtube_link = ttk.Button(box, text="Открыть YouTube Studio", command=self.open_youtube)
        self.youtube_link.grid(row=13, column=0, columnspan=2, sticky="w", pady=3)
        auto = ttk.Checkbutton(box, text="Автозаполнение в Firefox", variable=self.auto_browser,
                               command=self.browser_hint)
        auto.grid(row=13, column=2, columnspan=2, sticky="e")
        self.controls.append(auto)
        self.browser_hint()
        buttons = ttk.Frame(box)
        buttons.grid(row=14, column=0, columnspan=4, sticky="ew", pady=(10, 3))
        for text, command in [("Применить к эфиру", self.apply), ("Сохранить шаблон", self.save_only)]:
            button = ttk.Button(buttons, text=text, command=command)
            button.pack(side="left", padx=(0, 5))
            self.controls.append(button)
        self.retry_button = ttk.Button(buttons, text="Повторить ошибки", command=self.retry)
        self.retry_button.pack(side="left")
        self.retry_button.state(["disabled"])
        ttk.Label(box, textvariable=self.notice, wraplength=510).grid(row=15, column=0, columnspan=4, sticky="w", pady=3)
        self.protocol("WM_DELETE_WINDOW", self.close)

    def refresh_content(self):
        items = [NAMES[p] + " 18+" for p in ("youtube", "kick") if self.content.get(p)]
        if self.content.get("twitch"):
            items.append(f"Twitch · изменений {len(self.content['twitch'])}")
        self.content_summary.set("   ".join(items) or "Оставить отметки площадок без изменений")

    def edit_content(self):
        chosen = content_dialog(self, self.game, self.content)
        if chosen is None:
            return
        self.content = chosen
        self.preset["content"] = chosen
        self.refresh_content()
        try:
            self.save(self.prefs)
            self.notice.set("Настройки сохранены для этой игры. Отправка по кнопке «Применить к эфиру».")
        except OSError as exc:
            self.notice.set("Не удалось сохранить настройки. " + str(exc))

    def browser_hint(self):
        if self.login_box.grid_info():
            msg = ("Firefox · При применении обновлю заголовок и категорию, добавлю теги."
                   if self.auto_browser.get() else "Вручную · Открою Twitch и скопирую заголовок.")
            self.status["twitch"].set(msg)

    def close(self):
        if self.busy:
            self.bell()
            return
        self.auth.close()
        self.destroy()

    def set_busy(self, value):
        self.busy = value
        for widget in self.controls:
            widget.state(["disabled" if value else "!disabled"])
        self.description.configure(state="disabled" if value else "normal")
        self.retry_button.state(["!disabled" if self.failed and not value else "disabled"])
        self.youtube_link.configure(text="Игра вручную в YouTube Studio" if self.video else "Открыть YouTube Studio")
        self.youtube_link.state(["disabled" if value else "!disabled"])

    def selected_platforms(self):
        return [p for p in NAMES if self.selected[p].get()]

    def persist(self):
        self.preset["title"] = self.headline.get().strip()
        self.preset["tags"] = [t.strip() for t in self.tags.get().split(",") if t.strip()]
        self.prefs["description"] = self.description.get("1.0", "end-1c")
        self.prefs["auto_browser"] = self.auto_browser.get()
        self.prefs["twitch_login"] = self.twitch_login.get().strip().lstrip("@")
        self.preset["search_game"] = self.search_game.get().strip() or self.game
        self.preset["content"] = self.content
        self.prefs["selected"] = self.selected_platforms()
        self.save(self.prefs)

    def save_only(self):
        try:
            self.persist()
            self.notice.set("Шаблон сохранён на компьютере. На площадках ничего не изменилось.")
        except OSError as exc:
            self.notice.set("Не удалось сохранить шаблон. " + str(exc))

    def connect(self, platform):
        try:
            details = account_details(self, platform, self.auth.credentials(platform))
        except (ValueError, RuntimeError, OSError) as exc:
            self.status[platform].set(str(exc))
            return
        if not details:
            return
        self.set_busy(True)
        self.status[platform].set("Заверши вход в открывшемся браузере…")

        def work():
            self.auth.connect(platform, credentials=details)

        def finish(message):
            if platform == "youtube":
                self.video = None
                self.pending_game = None
            self.status[platform].set(message)
            self.set_busy(False)

        def connected(_):
            finish("Аккаунт подключён")
            if platform == "twitch":
                self.login_box.grid_remove()
                self.twitch_manual.grid_configure(column=1)
                self.twitch_category.grid()
            if platform == "youtube":
                self.pick("youtube")

        background(self, work, connected, lambda exc: finish(str(exc)))

    def show_error(self, platform, exc):
        if platform == "youtube" and isinstance(exc, YouTubeApiDisabled):
            self.api_url = exc.url
            self.enable_api.grid()
        self.status[platform].set(str(exc))

    def open_api(self):
        try:
            open_page(self.api_url)
        except RuntimeError as exc:
            self.notice.set(str(exc))

    def choose(self, platform, rows, *, publishing=False):
        search = None if platform == "youtube" else lambda text: self.studio.categories(platform, text)
        return choose_target(self, platform, rows, self.game, search, publishing=publishing)

    def target(self, platform, ready, error, manual=False):
        try:
            connected = self.auth.connected(platform)
        except RuntimeError as exc:
            error(str(exc))
            return
        if not connected:
            error("Открой «Аккаунт…» и подключи площадку.")
            return
        if platform != "youtube" and platform in self.categories and not manual:
            ready(self.categories[platform][0])
            return

        def choose(rows):
            selected = None
            if platform == "youtube":
                self.enable_api.grid_remove()
                if not rows:
                    self.video = None
                    error("Готовых эфиров нет. В YouTube Studio нажми «Создать» → «Начать трансляцию», "
                          "настрой видеокодер и нажми здесь «Найти эфир…».")
                    return
                if not manual and self.video:
                    selected = next((row for row in rows if row[0] == self.video[0]), None)
            elif not manual:
                exact = [row for row in rows if row[1].casefold() == self.game.casefold()]
                if len(exact) == 1:
                    selected = exact[0]
            if not selected and platform == "youtube":
                self.video = None
                selected = self.choose(platform, rows, publishing=not manual)
            elif not selected:
                selected = self.choose(platform, rows)
            if not selected:
                error("Пропущено. Выбор отменён.")
                return
            if platform == "youtube":
                self.video = selected
            else:
                self.categories[platform] = list(selected)
                if platform == "kick" and self.search_game.get().strip() in ("", self.game):
                    self.search_game.set(selected[1])
                    self.preset["search_game"] = selected[1]
                try:
                    self.save(self.prefs)
                except OSError as exc:
                    error(str(exc))
                    return
            ready(selected[0])

        self.status[platform].set("Ищу активные и будущие эфиры…" if platform == "youtube" else "Ищу игровую категорию…")
        if platform == "kick" and len(self.game.strip()) < 3:
            choose([])
            return
        work = self.studio.broadcasts if platform == "youtube" else lambda: self.studio.categories(platform, self.game)
        background(self, work, choose, error)

    def pick(self, platform):
        self.notice.set("")
        self.set_busy(True)

        def error(exc):
            self.show_error(platform, exc)
            self.set_busy(False)

        def ready(_):
            if platform == "youtube":
                self.selected[platform].set(True)
                self.status[platform].set("Выбран · " + self.video[1])
                self.notice.set("Нажми «Применить к эфиру», чтобы отправить изменения на отмеченные площадки.")
            else:
                self.status[platform].set(self.categories[platform][1])
            self.set_busy(False)

        self.target(platform, ready, error, manual=True)

    def game_label(self, platform):
        return self.search_game.get().strip() or self.game

    def copy_text(self, text):
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
        except tk.TclError:
            raise RuntimeError("Буфер обмена занят. Повтори копирование.") from None

    def open_youtube(self):
        try:
            if self.video:
                game = self.game_label("youtube")
                self.copy_text(game)
                open_page("https://studio.youtube.com/video/" + quote(self.video[0], safe="") + "/livestreaming")
                self.notice.set(f"Скопировано «{game}». Вставь в поле игры в Студии и выбери совпадение.")
            else:
                open_page("https://studio.youtube.com")
                self.notice.set("В Студии выбери «Создать» → «Начать трансляцию». Затем нажми «Найти эфир…».")
        except RuntimeError as exc:
            self.notice.set(str(exc))

    def open_twitch(self):
        title = self.headline.get().strip()
        login = self.twitch_login.get().strip().lstrip("@")
        url = twitch_editor("twitch.tv/" + login if login else self.description.get("1.0", "end-1c"))
        try:
            tags = validate_fields("twitch", title, "", self.tags.get().split(","))
            self.copy_text(title)
            open_page(url)
        except (ValueError, RuntimeError) as exc:
            self.show_error("twitch", exc)
            return False
        self.status["twitch"].set("Вручную · Вставь заголовок и сохрани изменения в Twitch.")
        top, box = dialog(self, "Twitch · Оформление в браузере")
        hint = "Открой «Изменить сведения о трансляции». " if url == TWITCH_MANAGER else ""
        hint += ("Заголовок скопирован. Вставь его через Ctrl+V. Скопируй игру, выбери её в категории "
                 "и сохрани изменения на Twitch.")
        if tags:
            hint += " Для копирования тега нажми на него."
        ttk.Label(box, text=hint, wraplength=460).grid(row=0, sticky="w", pady=6)
        note = tk.StringVar(top, value=title)

        def copy(value):
            try:
                self.copy_text(value)
                note.set("Скопировано · " + value)
            except RuntimeError as exc:
                note.set(str(exc))

        def manager():
            try:
                open_page(TWITCH_MANAGER)
            except RuntimeError as exc:
                note.set(str(exc))

        actions = ttk.Frame(box)
        actions.grid(row=1, sticky="w", pady=4)
        game = self.game_label("twitch")
        ttk.Button(actions, text="Копировать заголовок", command=lambda: copy(title)).pack(side="left")
        ttk.Button(actions, text="Копировать игру", command=lambda: copy(game)).pack(side="left", padx=5)
        chips = ttk.Frame(box)
        chips.grid(row=2, sticky="w")
        for i, tag in enumerate(tags):
            ttk.Button(chips, text=tag, command=lambda t=tag: copy(t)).grid(
                row=i // 2, column=i % 2, sticky="w", padx=2, pady=2)
        ttk.Label(box, textvariable=note, wraplength=460).grid(row=3, sticky="w", pady=8)
        ttk.Button(box, text="Открыть панель Twitch", command=manager).grid(row=4, sticky="w")
        ttk.Button(box, text="Закрыть", command=top.destroy).grid(row=4, sticky="e")
        return True

    def apply(self):
        self.apply_platforms(self.selected_platforms())

    def retry(self):
        self.apply_platforms([p for p in self.failed if self.selected[p].get()], retry=True)

    def apply_platforms(self, platforms, *, retry=False):
        if self.busy:
            return
        if not platforms:
            self.notice.set("Отметь хотя бы одну площадку.")
            return
        try:
            self.persist()
        except OSError as exc:
            self.notice.set(str(exc))
            return
        title, tags = self.preset["title"], self.preset["tags"]
        description = self.prefs["description"]
        automatic = self.auto_browser.get()
        self.failed = []
        pending = iter(platforms)
        manual_twitch = False
        self.set_busy(True)
        self.notice.set("Применяю оформление…")

        def next_platform():
            nonlocal manual_twitch
            platform = next(pending, None)
            if platform is None:
                if self.failed:
                    self.notice.set("Проверь результат у каждой площадки.")
                elif manual_twitch:
                    self.notice.set("Сохрани изменения в редакторе Twitch вручную.")
                else:
                    self.notice.set("Оформление обновлено.")
                self.set_busy(False)
                return

            def error(exc):
                self.failed.append(platform)
                self.show_error(platform, exc)
                next_platform()

            def browser_edit(target, *, login="", converted_tags=()):
                game = self.game_label(platform)
                setting = self.content.get(platform)
                extra = {"content": setting} if setting else {}
                self.notice.set("Не перекрывай новое окно Firefox до окончания проверки.")
                prefix = "Оформление обновлено. " if platform == "kick" else (
                    "Метаданные обновлены. " if platform == "youtube" else "")
                action = "Проверяю 18+…" if platform == "kick" else f"Ищу «{game}» в Firefox…"
                self.status[platform].set(prefix + action)

                def confirmed(_):
                    if platform == "youtube":
                        self.pending_game = None
                        message = f"Обновлено · {self.video[1]} · Игра {game}"
                    elif platform == "kick":
                        message = "Обновлено · " + self.categories["kick"][1]
                    else:
                        message = f"Обновлено · @{login} · {game}"
                    if setting:
                        message += " · Метки проверены" if platform == "twitch" else " · 18+"
                    self.status[platform].set(message)
                    self.notice.set("Применяю оформление…")
                    next_platform()

                def work():
                    if platform == "youtube":
                        firefox_editor("youtube", target, game, **extra)
                    elif platform == "kick":
                        firefox_editor("kick", self.studio.kick_channel(), game, **extra)
                    else:
                        firefox_editor("twitch", login, game, title, converted_tags, **extra)

                background(self, work, confirmed, lambda exc: error(prefix + str(exc)))

            def done(result):
                if platform == "kick" and self.content.get("kick"):
                    browser_edit(None)
                    return
                if platform == "youtube":
                    self.video = (self.video[0], f"{result} [{self.video[0]}]")
                    if automatic:
                        self.pending_game = (self.video[0], title, description, tuple(tags))
                        browser_edit(self.video[0])
                        return
                    self.pending_game = None
                    message = "Обновлено · " + self.video[1] + ". Конкретную игру выбери в Studio."
                else:
                    message = "Обновлено · " + self.categories[platform][1]
                self.status[platform].set(message)
                next_platform()

            def publish(target):
                if (platform == "youtube" and automatic and retry
                        and self.pending_game == (target, title, description, tuple(tags))):
                    browser_edit(target)
                    return
                self.status[platform].set("Отправляю оформление…")
                extra = {"labels": self.content["twitch"]} if platform == "twitch" and "twitch" in self.content else {}
                background(self, lambda: self.studio.publish(platform, title, description, tags, target, **extra),
                           done, error)

            try:
                if (not automatic and platform in self.content
                        and (platform != "twitch" or not self.auth.connected("twitch"))):
                    error("Для выбранных отметок включи «Автозаполнение в Firefox».")
                    return
                if platform == "twitch" and not self.auth.connected("twitch"):
                    if automatic:
                        login = self.prefs["twitch_login"]
                        converted_tags = validate_fields(platform, title, description, tags)
                        browser_edit(None, login=login, converted_tags=converted_tags)
                        return
                    manual_twitch = self.open_twitch()
                    if not manual_twitch:
                        self.failed.append(platform)
                    next_platform()
                    return
                validate_fields(platform, title, description, tags)
                self.target(platform, publish, error)
            except (ValueError, RuntimeError, OSError) as exc:
                error(exc)

        next_platform()
