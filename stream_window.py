"""Tk editor for one game's stream metadata."""
import json
import queue
import threading
import tkinter as tk
import webbrowser
from tkinter import filedialog, messagebox, ttk
from urllib.parse import quote

from stream_api import NAMES, Studio, validate_fields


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


def choose_target(parent, platform, rows, query, search=None):
    top, box = dialog(parent, "Выбрать эфир YouTube" if not search else "Категория · " + NAMES[platform])
    term = tk.StringVar(top, value=query)
    status = tk.StringVar(top)
    choices = []
    answer = []
    if search:
        entry = ttk.Entry(box, textvariable=term)
        entry.grid(row=0, column=0, sticky="ew", pady=5)
    listing = tk.Listbox(box, width=72, height=8, exportselection=False)
    listing.grid(row=1, column=0, columnspan=2, sticky="ew")
    ttk.Label(box, textvariable=status, wraplength=510).grid(row=2, column=0, columnspan=2, sticky="w", pady=4)

    def display(items):
        choices[:] = items
        listing.delete(0, "end")
        for _, name in items:
            listing.insert("end", name)
        status.set("Выбери строку из списка." if items else "Совпадений нет. Уточни название игры.")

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
    controls = ttk.Frame(box)
    controls.grid(row=3, column=0, columnspan=2, sticky="e", pady=4)
    ttk.Button(controls, text="Пропустить", command=top.destroy).pack(side="left", padx=5)
    ttk.Button(controls, text="Выбрать", command=accept).pack(side="left")
    listing.bind("<Double-Button-1>", accept)
    listing.bind("<Return>", accept)
    display(rows)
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
        ttk.Label(box, text="Пустые теги и описание сохраняют текущие значения на площадке.").grid(
            row=6, column=0, columnspan=4, sticky="w", pady=(0, 7))
        self.selected, self.status = {}, {}
        for index, (p, name) in enumerate(NAMES.items()):
            row = 7 + index * 2
            self.selected[p] = tk.BooleanVar(self, value=p in prefs.get("selected", ["youtube"]))
            check = ttk.Checkbutton(box, text=name, variable=self.selected[p])
            check.grid(row=row, column=0, sticky="w")
            choose = ttk.Button(box, text="Эфир…" if p == "youtube" else "Категория…",
                                command=lambda p=p: self.pick(p))
            choose.grid(row=row, column=2, sticky="e", padx=3)
            connect = ttk.Button(box, text="Аккаунт…", command=lambda p=p: self.connect(p))
            connect.grid(row=row, column=3, sticky="e")
            self.controls.extend([check, choose, connect])
            try:
                msg = "Подключён" if auth.connected(p) else "Подключи аккаунт"
            except RuntimeError as exc:
                msg = str(exc)
            if p in self.categories:
                msg += " · " + self.categories[p][1]
            self.status[p] = tk.StringVar(self, value=msg)
            ttk.Label(box, textvariable=self.status[p], wraplength=510).grid(
                row=row+1, column=0, columnspan=4, sticky="w", pady=(0, 5))
        self.youtube_link = ttk.Button(box, text="Открыть YouTube Studio", command=self.open_youtube)
        self.youtube_link.grid(row=13, column=0, columnspan=4, sticky="w", pady=3)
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
        self.youtube_link.configure(text="Выбрать игру в YouTube Studio" if self.video else "Открыть YouTube Studio")
        self.youtube_link.state(["disabled" if value else "!disabled"])

    def selected_platforms(self):
        return [p for p in NAMES if self.selected[p].get()]

    def persist(self):
        self.preset["title"] = self.headline.get().strip()
        self.preset["tags"] = [t.strip() for t in self.tags.get().split(",") if t.strip()]
        self.prefs["description"] = self.description.get("1.0", "end-1c")
        self.prefs["selected"] = self.selected_platforms()
        self.save(self.prefs)

    def save_only(self):
        try:
            self.persist()
            self.notice.set("Шаблон сохранён.")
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
            self.status[platform].set(message)
            self.set_busy(False)

        background(self, work, lambda _: finish("Аккаунт подключён"), lambda exc: finish(str(exc)))

    def choose(self, platform, rows):
        search = None if platform == "youtube" else lambda text: self.studio.categories(platform, text)
        return choose_target(self, platform, rows, self.game, search)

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
                if not rows:
                    self.video = None
                    error("Нет доступных эфиров. Открой раздел трансляций YouTube Studio и повтори поиск.")
                    return
                if not manual:
                    if self.video:
                        selected = next((row for row in rows if row[0] == self.video[0]), None)
                    elif len(rows) == 1:
                        selected = rows[0]
            elif not manual:
                exact = [row for row in rows if row[1].casefold() == self.game.casefold()]
                if len(exact) == 1:
                    selected = exact[0]
            if not selected:
                selected = self.choose(platform, rows)
            if not selected:
                error("Пропущено. Выбор отменён.")
                return
            if platform == "youtube":
                self.video = selected
            else:
                self.categories[platform] = list(selected)
                try:
                    self.save(self.prefs)
                except OSError as exc:
                    error(str(exc))
                    return
            ready(selected[0])

        self.status[platform].set("Ищу готовый эфир…" if platform == "youtube" else "Ищу игровую категорию…")
        if platform == "kick" and len(self.game.strip()) < 3:
            choose([])
            return
        work = self.studio.broadcasts if platform == "youtube" else lambda: self.studio.categories(platform, self.game)
        background(self, work, choose, error)

    def pick(self, platform):
        self.set_busy(True)

        def finish(message):
            self.status[platform].set(message)
            self.set_busy(False)

        def ready(_):
            row = self.video if platform == "youtube" else self.categories[platform]
            finish(row[1])

        self.target(platform, ready, lambda exc: finish(str(exc)), manual=True)

    def open_youtube(self):
        if self.video:
            self.clipboard_clear()
            self.clipboard_append(self.game)
            webbrowser.open("https://studio.youtube.com/video/" + quote(self.video[0], safe="") + "/livestreaming")
            self.notice.set(f"Название «{self.game}» скопировано. Вставь его в поле игры в Студии.")
        else:
            webbrowser.open("https://studio.youtube.com")

    def apply(self):
        self.apply_platforms(self.selected_platforms())

    def retry(self):
        self.apply_platforms([p for p in self.failed if self.selected[p].get()])

    def apply_platforms(self, platforms):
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
        self.failed = []
        pending = iter(platforms)
        self.set_busy(True)
        self.notice.set("Применяю оформление…")

        def next_platform():
            platform = next(pending, None)
            if platform is None:
                self.notice.set("Проверь результат у каждой площадки." if self.failed else "Оформление обновлено.")
                self.set_busy(False)
                return

            def error(exc):
                self.failed.append(platform)
                self.status[platform].set(str(exc))
                next_platform()

            def done(_):
                message = "Обновлено · " + (self.video[1] if platform == "youtube" else self.categories[platform][1])
                if platform == "youtube":
                    message += ". Игру можно выбрать в Studio."
                self.status[platform].set(message)
                next_platform()

            def publish(target):
                self.status[platform].set("Отправляю оформление…")
                background(self, lambda: self.studio.publish(platform, title, description, tags, target), done, error)

            try:
                validate_fields(platform, title, description, tags)
                self.target(platform, publish, error)
            except (ValueError, RuntimeError, OSError) as exc:
                error(exc)

        next_platform()
