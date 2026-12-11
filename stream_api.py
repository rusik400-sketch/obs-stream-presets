"""Official APIs for editing an existing stream. All network calls run in a worker."""
import json
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

NAMES = {"youtube": "YouTube", "kick": "Kick", "twitch": "Twitch"}
TWITCH_LABELS = {
    "ProfanityVulgarity": "Частая ненормативная лексика",
    "ViolentGraphic": "Насилие и натуралистичные сцены",
    "SexualThemes": "Сексуализированные темы",
    "DrugsIntoxication": "Наркотики, опьянение или чрезмерное употребление табака",
    "Gambling": "Азартные игры",
    "DebatedSocialIssuesAndPolitics": "Политика и острые социальные вопросы",
}


def content_settings(saved):
    """Missing settings always mean leave the platform unchanged."""
    if not isinstance(saved, dict):
        return {}
    settings = {p: True for p in ("youtube", "kick") if saved.get(p) is True}
    labels = saved.get("twitch")
    if isinstance(labels, dict):
        chosen = {key: value for key, value in labels.items()
                  if key in TWITCH_LABELS and isinstance(value, bool)}
        if chosen:
            settings["twitch"] = chosen
    return settings


BASE = {"youtube": "https://www.googleapis.com/youtube/v3/",
        "kick": "https://api.kick.com/public/", "twitch": "https://api.twitch.tv/helix/"}


def platform_tags(platform, tags):
    result = []
    seen = set()
    for tag in tags:
        tag = tag.strip()
        if not tag:
            continue
        if platform == "twitch":
            tag = "".join(c for c in tag if c.isalnum())
            if not tag or len(tag) > 25:
                raise ValueError("Тег Twitch должен содержать от 1 до 25 букв или цифр.")
        if tag.casefold() not in seen:
            seen.add(tag.casefold())
            result.append(tag)
    if platform in ("twitch", "kick") and len(result) > 10:
        raise ValueError(f"{NAMES[platform]} принимает до 10 тегов.")
    if platform == "youtube" and sum(len(t) + 2 * (" " in t) for t in result) + len(result) - 1 > 500:
        raise ValueError("Сократи список тегов YouTube до 500 символов.")
    return result


def validate_fields(platform, title, description, tags):
    if not title.strip():
        raise ValueError("Введи заголовок эфира.")
    if platform == "youtube":
        if len(title) > 100 or any(c in title for c in "<>"):
            raise ValueError("Заголовок YouTube — до 100 символов, без угловых скобок.")
        if len(description) > 5000 or any(c in description for c in "<>"):
            raise ValueError("Описание YouTube — до 5000 символов, без угловых скобок.")
    if platform == "twitch" and len(title) > 140:
        raise ValueError("Сократи заголовок Twitch до 140 символов.")
    return platform_tags(platform, tags)


class ApiError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class YouTubeApiDisabled(ApiError):
    def __init__(self, project=""):
        self.url = "https://console.cloud.google.com/apis/library/youtube.googleapis.com"
        suffix = ""
        if project.isascii() and project.isdecimal():
            self.url += "?project=" + project
            suffix = " в проекте " + project
        super().__init__(403, "Включи YouTube Data API v3" + suffix +
                         ". Через пару минут нажми «Найти эфир…».")


def youtube_error(error, reason):
    # Construct the console URL ourselves. Never open a URL from a response.
    for info in error.get("details") or []:
        if isinstance(info, dict) and info.get("reason") == "SERVICE_DISABLED":
            metadata = info.get("metadata") or {}
            if metadata.get("service") == "youtube.googleapis.com":
                return YouTubeApiDisabled(str(metadata.get("consumer", "")).removeprefix("projects/"))
    if reason == "accessNotConfigured":
        return YouTubeApiDisabled()
    hints = {
        "liveStreamingNotEnabled": "Включи прямые трансляции для канала в YouTube Studio.",
        "quotaExceeded": "Исчерпана дневная квота YouTube Data API. Повтори после её обновления.",
        "insufficientPermissions": "Открой «Аккаунт…» и разреши управление видео на YouTube.",
    }
    if reason in hints:
        return ApiError(403, hints[reason])


def request(method, url, *, headers, params=None, body=None):
    if params:
        url += "?" + urlencode(params)
    headers = {"Accept": "application/json", "User-Agent": "OBSGamePicker/1.0", **headers}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode()
    try:
        with urlopen(Request(url, data=data, headers=headers, method=method), timeout=15) as response:
            raw = response.read()
    except HTTPError as exc:
        reason = ""
        try:
            details = json.loads(exc.read(16384))
            error = details.get("error")
            errors = error.get("errors", []) if isinstance(error, dict) else []
            reason = (errors[0].get("reason") if errors else "") or details.get("message") or ""
            if exc.code == 403 and url.startswith(BASE["youtube"]) and isinstance(error, dict):
                specific = youtube_error(error, reason)
                if specific:
                    raise specific from None
        except (ValueError, AttributeError, IndexError, TypeError):
            pass
        finally:
            exc.close()
        hint = {401: "Подключи аккаунт заново.", 403: "Проверь разрешения приложения и доступ к API.",
                412: "Данные изменились в Студии. Повтори применение.",
                429: "Слишком много запросов. Повтори позднее."}.get(exc.code, "")
        raise ApiError(exc.code, f"HTTP {exc.code}. {hint} {str(reason)[:220]}".strip()) from None
    except (OSError, URLError) as exc:
        raise RuntimeError("Не удалось получить ответ площадки. Проверь соединение и результат в студии.") from exc
    return json.loads(raw) if raw else {}


class Studio:
    def __init__(self, auth, http=request):
        self.auth = auth
        self.http = http

    def call(self, platform, method, path, *, params=None, body=None, extra_headers=None):
        token, client_id = self.auth.session(platform)
        for attempt in range(2):
            headers = {"Authorization": f"Bearer {token}", **(extra_headers or {})}
            if platform == "twitch":
                headers["Client-Id"] = client_id
            try:
                return self.http(method, BASE[platform] + path, headers=headers, params=params, body=body)
            except ApiError as exc:
                if exc.code != 401 or attempt:
                    raise
                token, client_id = self.auth.session(platform, rejected_token=token)

    def categories(self, platform, query):
        query = query.strip()
        if not query:
            return []
        if platform == "kick":
            if len(query) < 3:
                raise ValueError("Для поиска на Kick введи хотя бы три символа.")
            data = self.call(platform, "GET", "v2/categories", params={"name": query, "limit": 50})
        elif platform == "twitch":
            data = self.call(platform, "GET", "search/categories", params={"query": query, "first": 100})
        else:
            raise ValueError("Выбери игру для YouTube в Студии.")
        return [(str(row["id"]), row["name"]) for row in data["data"]]

    def broadcasts(self):
        found = {}
        streams = {}
        drafts = False
        for status in ("upcoming", "active"):
            params = {"part": "id,snippet,status,contentDetails", "broadcastStatus": status, "broadcastType": "all",
                      "fields": "nextPageToken,items(id,snippet(title,scheduledStartTime,actualStartTime,publishedAt),"
                                "status/lifeCycleStatus,contentDetails/boundStreamId)",
                      "maxResults": 50}
            while True:
                page = self.call("youtube", "GET", "liveBroadcasts", params=dict(params))
                for item in page.get("items", []):
                    lifecycle = item["status"].get("lifeCycleStatus")
                    if lifecycle == "created":
                        drafts = True
                    if lifecycle not in {
                        "ready", "testStarting", "testing", "liveStarting", "live"
                    }:
                        continue
                    snippet = item["snippet"]
                    video_id = item["id"]
                    when = snippet.get("actualStartTime") or snippet.get("scheduledStartTime")
                    label = "По расписанию" if when else "Создан"
                    if status == "active":
                        label = "В эфире"
                    when = when or snippet.get("publishedAt")
                    if when:
                        local = datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone()
                        label += local.strftime(" %d.%m.%Y %H:%M")
                    found[video_id] = f'{label} · {snippet["title"]} [{video_id}]'
                    streams[video_id] = item.get("contentDetails", {}).get("boundStreamId")
                if not page.get("nextPageToken"):
                    break
                params["pageToken"] = page["nextPageToken"]
        if drafts and not found:
            raise ValueError("Эфир создан, но ещё не готов. Заверши настройку видеокодера "
                             "в YouTube Studio и нажми «Найти эфир…».")
        if len(found) > 1 and any(streams.values()):
            previous = self._previous_stream()
            for video_id, stream in streams.items():
                if stream and stream == previous:
                    found[video_id] = "Поток прошлого эфира · " + found[video_id]
        return list(found.items())

    def _previous_stream(self):
        # Optional hint only. A shared stream does not identify a unique broadcast.
        try:
            page = self.call("youtube", "GET", "liveBroadcasts", params={
                "part": "snippet,contentDetails", "broadcastStatus": "completed", "broadcastType": "all",
                "maxResults": 50, "fields": "items(snippet/actualStartTime,contentDetails/boundStreamId)"})
        except (RuntimeError, ValueError):
            return None
        recent = max(page.get("items", []), default={}, key=lambda i: i.get("snippet", {}).get("actualStartTime", ""))
        return recent.get("contentDetails", {}).get("boundStreamId")

    def kick_channel(self):
        channels = self.call("kick", "GET", "v1/channels").get("data", [])
        if len(channels) != 1 or not channels[0].get("slug"):
            raise RuntimeError("Kick не подтвердил название подключённого канала.")
        # stream.is_mature may refer to a different stream than the next one in the editor.
        return channels[0]["slug"]

    def publish(self, platform, title, description, tags, target, *, labels=None):
        tags = validate_fields(platform, title, description, tags)
        if not target:
            raise ValueError("Сначала выбери эфир или игровую категорию.")
        if platform == "youtube":
            data = self.call(platform, "GET", "videos", params={"part": "snippet", "id": target})
            if not data.get("items") or data["items"][0]["snippet"].get("liveBroadcastContent") not in ("upcoming", "live"):
                raise ValueError("Этот эфир уже закончился или недоступен. Обнови список эфиров.")
            item = data["items"][0]
            original = item["snippet"]
            snippet = {k: original[k] for k in ("description", "defaultLanguage", "defaultAudioLanguage", "tags")
                       if k in original}
            snippet["categoryId"] = "20"  # Gaming enables the game picker in YouTube Studio.
            snippet["title"] = title
            if description:
                snippet["description"] = description
            if tags:
                snippet["tags"] = tags
            etag = item.get("etag")
            conditional = {"If-Match": '"' + etag.strip('"') + '"'} if etag else {}
            updated = self.call(platform, "PUT", "videos", params={"part": "snippet"},
                                body={"id": target, "snippet": snippet}, extra_headers=conditional)
            if updated.get("id") != target or not updated.get("snippet", {}).get("title"):
                raise RuntimeError("YouTube не подтвердил результат. Проверь эфир в YouTube Studio.")
            return updated["snippet"]["title"]
        elif platform == "kick":
            body = {"stream_title": title, "category_id": int(target)}
            if tags:
                body["custom_tags"] = tags
            self.call(platform, "PATCH", "v1/channels", body=body)
        elif platform == "twitch":
            users = self.call(platform, "GET", "users")["data"]
            if len(users) != 1:
                raise ValueError("Twitch не вернул подключённый канал. Подключи аккаунт заново.")
            body = {"game_id": str(target), "title": title}
            selected = content_settings({"twitch": labels}).get("twitch")
            if selected:
                body["content_classification_labels"] = [
                    {"id": key, "is_enabled": enabled} for key, enabled in selected.items()
                ]
            if tags:
                body["tags"] = tags
            self.call(platform, "PATCH", "channels", params={"broadcaster_id": users[0]["id"]}, body=body)
        else:
            raise ValueError("Неизвестная площадка.")
