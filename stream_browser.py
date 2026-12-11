"""Send only stream metadata to the Firefox UI helper. Never pass account secrets."""
import json
import os
from pathlib import Path
import re
import subprocess

from stream_api import content_settings


def firefox_editor(platform, target, game, title="", tags=(), *, preview=False, verify_only=False, content=None):
    settings = content_settings({platform: content})
    if platform == "twitch":
        if not re.fullmatch(r"[a-zA-Z0-9_]{2,25}", target):
            raise ValueError("Укажи логин канала Twitch без @ и ссылки.")
        url = f"https://dashboard.twitch.tv/popout/u/{target.lower()}/stream-manager/edit-stream-info"
    elif platform == "youtube" and re.fullmatch(r"[A-Za-z0-9_-]{11}", target):
        url = f"https://studio.youtube.com/video/{target}/edit"
    elif platform == "kick" and settings.get("kick") and re.fullmatch(r"[a-zA-Z0-9_-]{1,60}", target):
        url = "https://dashboard.kick.com/stream"
    else:
        raise ValueError("Неверный адрес редактора эфира.")
    if not game.strip():
        raise ValueError("Введи полное название игры для поиска.")
    job = dict(url=url, game=game.strip(), title=title, tags=list(tags), platform=platform,
               channel=target, content=settings.get(platform),
               preview=preview, verify_only=verify_only)
    helper = Path(__file__).with_name("firefox_editor.ps1").read_text(encoding="utf-8-sig")
    shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        # Only the constant program goes on the command line. All input is JSON on stdin.
        result = subprocess.run([str(shell), "-NoProfile", "-NonInteractive", "-Command", helper],
                                input=json.dumps(job).encode("ascii"), capture_output=True,
                                creationflags=subprocess.CREATE_NO_WINDOW, timeout=110)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("Нет ответа от редактора Firefox. Проверь результат в браузере.") from exc
    message = result.stdout.decode("utf-8", errors="replace").strip()
    if result.returncode or message != "OK":
        if message.startswith("ERROR:"):
            raise RuntimeError(message[6:350])
        raise RuntimeError("Не удалось управлять Firefox. Проверь окно редактора или используй ручной режим.")
