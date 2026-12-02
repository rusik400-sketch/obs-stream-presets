"""Browser OAuth and current-user Windows credential storage for the stream picker."""

import base64
import ctypes
from ctypes import wintypes
import hashlib
from http.client import HTTPException
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import tempfile
import threading
import time
from contextlib import contextmanager
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen
import webbrowser


SETUP = {
    "twitch": {
        "url": "https://dev.twitch.tv/console/apps/create",
        "redirect": "http://localhost:43871/callback",
        "help": "Включите двухфакторную защиту Twitch. Создайте приложение типа Public, "
                "добавьте адрес возврата и скопируйте Client ID. Для Public поле Client Secret оставьте пустым.",
    },
    "kick": {
        "url": "https://kick.com/settings/developer",
        "redirect": "http://localhost:43872/callback",
        "help": "Включите двухфакторную защиту Kick. Создайте приложение, укажите адрес возврата "
                "и разрешения channel:read и channel:write. Скопируйте Client ID и Client Secret.",
    },
    "youtube": {
        "url": "https://console.cloud.google.com/auth/clients",
        "redirect": "Автоматически для Desktop app (127.0.0.1, свободный порт)",
        "help": "В проекте Google Cloud включите YouTube Data API v3. В Google Auth Platform настройте "
                "согласие и в режиме Testing добавьте свой Google-аккаунт в Test users. Создайте OAuth-клиент "
                "типа Desktop app и скопируйте Client ID и выданный Client Secret. Адрес возврата определяется автоматически.",
    },
}

_OAUTH = {
    "twitch": ("https://id.twitch.tv/oauth2/authorize", "https://id.twitch.tv/oauth2/token",
               "channel:manage:broadcast"),
    "kick": ("https://id.kick.com/oauth/authorize", "https://id.kick.com/oauth/token",
             "channel:read channel:write"),
    "youtube": ("https://accounts.google.com/o/oauth2/v2/auth", "https://oauth2.googleapis.com/token",
                "https://www.googleapis.com/auth/youtube.force-ssl"),
}


class AuthError(RuntimeError):
    """Safe to display to the user."""


class _InvalidGrant(AuthError):
    """The stored account can no longer perform channel updates."""


class _ProviderError(AuthError):
    def __init__(self, status, invalid_grant=False):
        self.status = status
        self.invalid_grant = invalid_grant
        if status in (400, 401, 403):
            message = "Сервис отклонил авторизацию. Проверьте Client ID, Client Secret, тип приложения и адрес возврата."
        else:
            message = "Сервис авторизации временно недоступен. Повторите попытку."
        super().__init__(f"{message} (HTTP {status})")


class _Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _dpapi(data, *, protect):
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    desc_type = wintypes.LPCWSTR if protect else ctypes.POINTER(wintypes.LPWSTR)
    function.argtypes = [ctypes.POINTER(_Blob), desc_type, ctypes.POINTER(_Blob),
                         ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    function.restype = wintypes.BOOL
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    buffer = ctypes.create_string_buffer(data)
    source = _Blob(len(data), ctypes.cast(buffer, ctypes.c_void_p))
    result = _Blob()
    # CRYPTPROTECT_UI_FORBIDDEN only. The default scope is the current Windows user.
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
        raise AuthError("Windows не удалось обработать сохранённые данные входа. Проверьте учётную запись Windows.")
    try:
        return ctypes.string_at(result.data, result.size)
    finally:
        kernel32.LocalFree(result.data)


def _json_response(url, form=None, authorization=None):
    data = urlencode(form).encode("ascii") if form is not None else None
    headers = {"Accept": "application/json", "User-Agent": "OBSGamePicker/1.0"}
    if authorization:
        headers["Authorization"] = authorization
    request = Request(url, data=data, headers=headers)
    try:
        with urlopen(request, timeout=12) as response:
            result = json.load(response)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except HTTPError as error:
        try:
            response = json.loads(error.read(65536))
        except (ValueError, OSError):
            response = {}
        finally:
            error.close()
        invalid_grant = isinstance(response, dict) and (
            response.get("error") == "invalid_grant" or response.get("message") == "Invalid refresh token"
        )
        raise _ProviderError(error.code, invalid_grant) from None
    except (URLError, OSError, HTTPException):
        raise AuthError("Не удалось связаться с сервисом авторизации. Проверьте соединение и повторите попытку.") from None
    except ValueError:
        raise AuthError("Сервис авторизации вернул нечитаемый ответ. Повторите попытку.") from None


class _CallbackServer(HTTPServer):
    allow_reuse_address = False

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def get_request(self):
        client, address = super().get_request()
        client.settimeout(2)
        return client, address

    def handle_error(self, request, client_address):
        # A browser may cancel a preconnection or close the tab during the response.
        pass


def _consent(platform, client_id):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).decode("ascii").rstrip("=")
    result = {}
    fixed = urlsplit(SETUP[platform]["redirect"]) if platform != "youtube" else None

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass  # The request path contains the one-time authorization code.

        def do_GET(self):
            url = urlsplit(self.path)
            status = 400
            message = "Запрос не распознан. Вернитесь к странице авторизации."
            if url.path == (redirect.path or "/") and self.headers.get("Host") == redirect.netloc:
                try:
                    query = parse_qs(url.query, max_num_fields=32)
                except ValueError:
                    query = {}
                if query.get("state") == [state]:
                    if query.get("error"):
                        result["denied"] = True
                        message = "Вход отменён. Можно закрыть вкладку."
                        status = 200
                    elif len(query.get("code", [])) == 1:
                        result["code"] = query["code"][0]
                        message = "Код получен. Вернитесь в окно выбора игры."
                        status = 200
            body = message.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    try:
        server = _CallbackServer(("127.0.0.1", fixed.port if fixed else 0), Callback)
    except OSError:
        raise AuthError("Не удалось открыть локальный адрес возврата. Закройте другое окно авторизации и повторите попытку.") from None
    with server:
        redirect_uri = fixed.geturl() if fixed else f"http://127.0.0.1:{server.server_port}"
        redirect = urlsplit(redirect_uri)
        authorize_url, _, scope = _OAUTH[platform]
        query = {"response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri, "scope": scope,
                 "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
        if platform == "youtube":
            query.update(access_type="offline", prompt="select_account consent")
        elif platform == "twitch":
            query["force_verify"] = "true"
        try:
            opened = webbrowser.open(authorize_url + "?" + urlencode(query))
        except (webbrowser.Error, OSError):
            opened = False
        if not opened:
            raise AuthError("Не удалось открыть браузер. Проверьте браузер по умолчанию в Windows.")
        server.timeout = 1
        deadline = time.monotonic() + 300
        while not result and time.monotonic() < deadline:
            server.handle_request()
    if result.get("denied"):
        raise AuthError("Разрешение не выдано. Для подключения повторите вход.")
    if not result:
        raise AuthError("Время ожидания входа истекло. Повторите подключение.")
    return {"code": result["code"], "redirect_uri": redirect_uri, "code_verifier": verifier}


def _check_scopes(platform, granted):
    if granted is None:  # OAuth permits omission if identical to the requested scopes.
        return
    if isinstance(granted, str):
        granted = granted.split()
    if not isinstance(granted, list) or not all(s in granted for s in _OAUTH[platform][2].split()):
        raise _InvalidGrant("Сервис не предоставил нужные разрешения канала. Подключите аккаунт ещё раз.")


def _token_fields(platform, response, previous_refresh=""):
    access = response.get("access_token")
    refresh = response.get("refresh_token") or previous_refresh
    try:
        lifetime = int(response.get("expires_in", 0))
    except (TypeError, ValueError, OverflowError):
        lifetime = 0
    if not isinstance(access, str) or not access or lifetime <= 0:
        raise AuthError("Сервис вернул неполные данные входа. Повторите подключение.")
    if not isinstance(refresh, str) or not refresh:
        raise AuthError("Не получено разрешение для продления входа. Подключите аккаунт ещё раз.")
    _check_scopes(platform, response.get("scope"))
    return {"access_token": access, "refresh_token": refresh, "expires_at": time.time() + lifetime}


def _client_credentials(platform, client_id, client_secret):
    client_id, client_secret = client_id.strip(), client_secret.strip()
    if not client_id:
        raise AuthError("Укажите Client ID вашего приложения.")
    if platform == "kick" and not client_secret:
        raise AuthError("Для Kick нужен Client Secret вашего приложения.")
    return client_id, client_secret


class Auth:
    def __init__(self):
        if os.name != "nt" or not os.environ.get("LOCALAPPDATA"):
            raise AuthError("Для сохранения данных входа нужен пользовательский профиль Windows.")
        self.directory = Path(os.environ["LOCALAPPDATA"]) / "OBSGamePicker" / "oauth"
        self._validated = ("", 0.0)
        self._stop = threading.Event()
        self._monitor_lock = threading.Lock()
        self._monitor = None
        if (self.directory / "twitch.dpapi").is_file():
            self._start_monitor()

    def _path(self, platform):
        if platform not in _OAUTH:
            raise AuthError("Неизвестная платформа.")
        return self.directory / (platform + ".dpapi")

    def _read(self, platform):
        path = self._path(platform)
        try:
            encrypted = path.read_bytes()
        except FileNotFoundError:
            return {}
        except OSError:
            raise AuthError("Не удалось прочитать сохранённые данные входа.") from None
        try:
            record = json.loads(_dpapi(encrypted, protect=False))
            if not isinstance(record, dict):
                raise ValueError
            return record
        except (AuthError, ValueError):
            raise AuthError(f"Не удалось прочитать {path.name} в {path.parent}. "
                            "Восстановите файл из копии или переместите его и настройте вход заново.") from None

    @contextmanager
    def _lock(self, platform):
        import msvcrt
        path = self._path(platform)
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            lock = path.with_suffix(".lock").open("a+b")
        except OSError:
            raise AuthError("Не удалось открыть папку для сохранения данных входа.") from None
        with lock:
            # Windows byte-range locks also cover an empty file and are released on close.
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            except OSError:
                raise AuthError("Данные входа заняты другим окном. Повторите попытку.") from None
            yield

    def _write(self, platform, record):
        path = self._path(platform)
        encrypted = _dpapi(json.dumps(record).encode("utf-8"), protect=True)
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as output:
                temporary = Path(output.name)
                output.write(encrypted)
            os.replace(temporary, path)
        except OSError:
            raise AuthError("Не удалось сохранить данные входа в профиле Windows.") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def credentials(self, platform):
        record = self._read(platform)
        return record.get("client_id", ""), record.get("client_secret", "")

    def configure(self, platform, client_id, client_secret):
        client_id, client_secret = _client_credentials(platform, client_id, client_secret)
        with self._lock(platform):
            record = self._read(platform)
            if (client_id, client_secret) != (record.get("client_id"), record.get("client_secret")):
                self._write(platform, {"client_id": client_id, "client_secret": client_secret})

    def connected(self, platform):
        return bool(self._read(platform).get("access_token"))

    def connect(self, platform, credentials=None):
        """Run on a worker. Commit new credentials and the grant only after consent."""
        previous = self.credentials(platform)
        proposed = previous if credentials is None else credentials
        client_id, secret = _client_credentials(platform, *proposed)
        form = _consent(platform, client_id)
        form.update(grant_type="authorization_code", client_id=client_id)
        if secret:
            form["client_secret"] = secret
        response = _json_response(_OAUTH[platform][1], form)
        tokens = _token_fields(platform, response)
        if platform == "twitch":
            self._validate_twitch(client_id, tokens["access_token"])
        with self._lock(platform):
            if self.credentials(platform) != previous:
                raise AuthError("Настройки приложения изменились во время входа. Повторите подключение.")
            self._write(platform, {"client_id": client_id, "client_secret": secret, **tokens})
        if platform == "twitch":
            self._start_monitor(initial_delay=max(0, self._validated[1] - time.monotonic()))

    def _validate_twitch(self, client_id, token):
        result = _json_response("https://id.twitch.tv/oauth2/validate", authorization="OAuth " + token)
        if result.get("client_id") != client_id or not result.get("user_id"):
            raise _InvalidGrant("Twitch не подтвердил аккаунт для этого приложения. Подключите Twitch ещё раз.")
        _check_scopes("twitch", result.get("scopes", []))
        self._validated = (token, time.monotonic() + 3600)

    def session(self, platform, rejected_token=None):
        """Return (token, client_id). Pass the token rejected by an API 401 for a single retry."""
        with self._lock(platform):
            record = self._read(platform)
            if not record.get("access_token"):
                raise AuthError("Подключите аккаунт платформы в настройках эфира.")
            try:
                if self._needs_refresh(platform, record, rejected_token):
                    self._refresh(platform, record)
            except _InvalidGrant:
                self._write(platform, {"client_id": record["client_id"], "client_secret": record["client_secret"]})
                raise
            return record["access_token"], record["client_id"]

    def _needs_refresh(self, platform, record, rejected_token):
        token = record["access_token"]
        if token == rejected_token or record["expires_at"] <= time.time() + 60:
            return True
        cached_token, deadline = self._validated
        if platform == "twitch" and (cached_token != token or deadline <= time.monotonic()):
            try:
                self._validate_twitch(record["client_id"], token)
            except _ProviderError as error:
                if error.status == 401:
                    return True
                raise
        return False

    def _refresh(self, platform, record):
        form = {"client_id": record["client_id"], "grant_type": "refresh_token",
                "refresh_token": record["refresh_token"]}
        if record.get("client_secret"):
            form["client_secret"] = record["client_secret"]
        try:
            response = _json_response(_OAUTH[platform][1], form)
            record.update(_token_fields(platform, response, record["refresh_token"]))
            # Preserve a rotated refresh token even if validation temporarily fails.
            self._write(platform, record)
            if platform == "twitch":
                self._validate_twitch(record["client_id"], record["access_token"])
        except _ProviderError as error:
            if not error.invalid_grant and error.status != 401:
                raise
            raise _InvalidGrant("Доступ отозван или срок входа истёк. Подключите аккаунт ещё раз.") from None

    def _start_monitor(self, initial_delay=0):
        with self._monitor_lock:
            if not self._stop.is_set() and (self._monitor is None or not self._monitor.is_alive()):
                self._monitor = threading.Thread(target=self._watch_twitch, args=(initial_delay,),
                                                 name="Twitch OAuth validation", daemon=True)
                self._monitor.start()

    def _watch_twitch(self, delay):
        while not self._stop.wait(delay):
            try:
                if self.connected("twitch"):
                    self.session("twitch")
                    delay = min(3600, max(1, self._validated[1] - time.monotonic()))
                else:
                    delay = 3600
            except AuthError:
                delay = 60

    def close(self):
        self._stop.set()
        if self._monitor is not None:
            self._monitor.join(timeout=0.25)
