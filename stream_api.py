"""Official APIs for editing an existing stream. All network calls run in a worker."""
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

NAMES = {"youtube": "YouTube", "kick": "Kick", "twitch": "Twitch"}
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
        if len(description.encode()) > 5000 or any(c in description for c in "<>"):
            raise ValueError("Описание YouTube — до 5000 байт, без угловых скобок.")
    if platform == "twitch" and len(title) > 140:
        raise ValueError("Сократи заголовок Twitch до 140 символов.")
    return platform_tags(platform, tags)


class ApiError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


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
        except (ValueError, AttributeError, IndexError):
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
        for status in ("upcoming", "active"):
            params = {"part": "id,snippet,status", "broadcastStatus": status, "broadcastType": "all",
                      "maxResults": 50}
            while True:
                page = self.call("youtube", "GET", "liveBroadcasts", params=dict(params))
                for item in page["items"]:
                    if item["status"].get("lifeCycleStatus") not in {
                        "ready", "testStarting", "testing", "liveStarting", "live"
                    }:
                        continue
                    snippet = item["snippet"]
                    video_id = item["id"]
                    when = snippet.get("scheduledStartTime", "")
                    label = "В эфире" if status == "active" else "Предстоит"
                    found[video_id] = " · ".join(filter(None, (label, snippet["title"], when))) + f" [{video_id}]"
                if not page.get("nextPageToken"):
                    break
                params["pageToken"] = page["nextPageToken"]
        return list(found.items())

    def publish(self, platform, title, description, tags, target):
        tags = validate_fields(platform, title, description, tags)
        if not target:
            raise ValueError("Сначала выбери эфир или игровую категорию.")
        if platform == "youtube":
            data = self.call(platform, "GET", "videos", params={"part": "snippet", "id": target})
            if not data["items"] or data["items"][0]["snippet"].get("liveBroadcastContent") not in ("upcoming", "live"):
                raise ValueError("Этот эфир уже закончился или недоступен. Обнови список эфиров.")
            item = data["items"][0]
            original = item["snippet"]
            snippet = {k: original[k] for k in ("description", "defaultLanguage", "tags")
                       if k in original}
            snippet["categoryId"] = "20"  # Gaming enables the game picker in YouTube Studio.
            snippet["title"] = title
            if description:
                snippet["description"] = description
            if tags:
                snippet["tags"] = tags
            etag = item.get("etag")
            conditional = {"If-Match": '"' + etag.strip('"') + '"'} if etag else {}
            self.call(platform, "PUT", "videos", params={"part": "snippet"},
                      body={"id": target, "snippet": snippet}, extra_headers=conditional)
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
            if tags:
                body["tags"] = tags
            self.call(platform, "PATCH", "channels", params={"broadcaster_id": users[0]["id"]}, body=body)
        else:
            raise ValueError("Неизвестная площадка.")
