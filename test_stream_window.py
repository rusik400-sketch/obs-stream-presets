import gc
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from picker import Picker
from stream_window import StreamWindow


class WindowTests(unittest.TestCase):
    def setUp(self):
        # Each test creates a separate Tcl interpreter. Dispose of the previous
        # fixture on the Tk thread before the next test starts its HTTP workers.
        gc.collect()
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.addCleanup(self.root.update_idletasks)
        self.auth = Mock()
        self.auth.connected.return_value = True
        self.studio = Mock()
        self.saved = {}
        self.save = Mock()
        self.window = StreamWindow(self.root, "Elite Dangerous", self.saved, self.save,
                                   auth=self.auth, studio=self.studio)
        self.window.withdraw()

    def wait(self):
        deadline = time.monotonic() + 6
        while self.window.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.01)
        self.assertFalse(self.window.busy)

    def test_apply_selected_platforms_and_retry_failed_platform(self):
        w = self.window
        w.selected["youtube"].set(False)
        w.selected["twitch"].set(True)
        w.selected["kick"].set(True)
        self.studio.categories.return_value = [("42", "Elite Dangerous")]
        def publish(platform, *args):
            if platform == "kick":
                raise RuntimeError("Ошибка сервиса")
        self.studio.publish.side_effect = publish
        w.apply()
        self.wait()
        self.assertCountEqual([c.args[0] for c in self.studio.publish.call_args_list], ["twitch", "kick"])
        self.assertIn("Ошибка сервиса", w.status["kick"].get())
        self.assertIn("Обновлено", w.status["twitch"].get())
        self.assertEqual(self.saved["games"]["Elite Dangerous"]["categories"]["twitch"][0], "42")
        self.studio.publish.reset_mock(side_effect=True)
        w.retry()
        self.wait()
        self.assertEqual([c.args[0] for c in self.studio.publish.call_args_list], ["kick"])

    def test_youtube_ambiguous_cancel_does_not_write(self):
        self.window.selected["youtube"].set(True)
        self.studio.broadcasts.return_value = [("x", "Первый эфир"), ("y", "Второй эфир")]
        self.window.choose = Mock(return_value=None)
        self.window.apply()
        self.wait()
        self.window.choose.assert_called_once()
        self.studio.publish.assert_not_called()

    def test_picker_alias_and_auto_capture_suggestion(self):
        with patch("picker.CATALOG", Path(__file__).with_name("games.example.json")):
            picker = Picker(self.root)
        picker.entry.set("ED")
        self.assertEqual(picker.stream_game(), "Elite Dangerous")
        picker.entry.set("")
        picker.auto_status({"auto": True, "audio": "title:class:EliteDangerous64.exe"})
        self.assertEqual(picker.stream_game(), "Elite Dangerous")
        picker.cancel()

    def test_approved_broadcast_and_category_choices_are_used(self):
        w = self.window
        w.selected["kick"].set(True)
        self.studio.broadcasts.return_value = [("v1", "Первый"), ("v2", "Второй")]
        self.studio.categories.return_value = [("35", "Elite"), ("36", "Elite II")]
        w.choose = Mock(side_effect=[("v2", "Второй"), ("36", "Elite II")])
        w.apply()
        self.wait()
        self.assertEqual([call.args[-1] for call in self.studio.publish.call_args_list], ["v2", "36"])
        self.assertFalse(w.youtube_link.instate(["disabled"]))
        self.assertEqual(self.saved["games"]["Elite Dangerous"]["categories"]["kick"], ["36", "Elite II"])

    def test_short_local_game_can_choose_longer_kick_category(self):
        w = self.window
        w.game = "GO"
        w.choose = Mock(return_value=("18", "Counter-Strike"))
        self.studio.categories.side_effect = ValueError("Short query")
        w.pick("kick")
        self.wait()
        w.choose.assert_called_once_with("kick", [])
        self.assertEqual(w.categories["kick"], ["18", "Counter-Strike"])

    def test_broken_kick_connection_does_not_block_youtube(self):
        def connected(platform):
            if platform == "kick":
                raise RuntimeError("Повреждён файл Kick")
            return True
        self.auth.connected.side_effect = connected
        other = StreamWindow(self.root, "Routine", {}, self.save, auth=self.auth, studio=self.studio)
        self.assertIn("Kick", other.status["kick"].get())
        self.assertIn("Подключён", other.status["youtube"].get())
        other.close()

    def test_multiple_youtube_choices_open_the_real_dialog_and_ship_only_selected_id(self):
        from tkinter import ttk
        w = self.window
        self.studio.broadcasts.return_value = [("v1", "Первый эфир"), ("v2", "Второй эфир")]

        def select_second():
            dialogs = [child for child in w.winfo_children() if isinstance(child, tk.Toplevel)]
            if not dialogs:
                self.root.after(15, select_second)
                return
            elements = dialogs[0].winfo_children()
            while elements:
                widget = elements.pop(0)
                elements.extend(widget.winfo_children())
                if isinstance(widget, tk.Listbox):
                    widget.selection_set(1)
                if isinstance(widget, ttk.Button) and widget.cget("text") == "Выбрать":
                    widget.invoke()
                    return
        self.root.after(10, select_second)
        w.apply()
        self.wait()
        self.assertEqual(self.studio.publish.call_args.args[-1], "v2")
        self.assertEqual(w.grab_current(), w)

    def test_preset_roundtrip_through_normal_picker_button(self):
        import os
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as temp, patch.dict(os.environ, {"LOCALAPPDATA": temp}):
            picker = Picker(self.root)
            picker.entry.set("Elite Dangerous")
            picker.open_stream()
            panel = picker.stream_editor
            panel.headline.set("Исследуем галактику")
            panel.tags.set("Исследование, Космос")
            panel.description.insert("1.0", "Мой канал")
            panel.save_only()
            panel.close()
            picker.open_stream()
            panel = picker.stream_editor
            self.assertEqual(panel.game, "Elite Dangerous")
            self.assertEqual(panel.headline.get(), "Исследуем галактику")
            self.assertEqual(panel.tags.get(), "Исследование, Космос")
            self.assertEqual(panel.description.get("1.0", "end-1c"), "Мой канал")
            self.assertTrue((Path(temp) / "OBSGamePicker" / "stream_presets.json").is_file())
            panel.close()

    def test_editor_publishes_three_requests_to_local_studios(self):
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        from urllib.parse import parse_qs, urlsplit
        from unittest.mock import patch
        from stream_api import BASE, Studio

        writes = []
        class Service(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                url = urlsplit(self.path)
                replies = {
                    "/youtube/liveBroadcasts": {"items": [{"id": "v", "snippet": {"title": "Tonight"},
                                                 "status": {"lifeCycleStatus": "ready"}}]},
                    "/youtube/videos": {"items": [{"snippet": {"liveBroadcastContent": "upcoming",
                                               "categoryId": "22", "description": "Ссылки канала"}}]},
                    "/kick/v2/categories": {"data": [{"id": 8, "name": "Elite Dangerous"}]},
                    "/twitch/search/categories": {"data": [{"id": "17", "name": "Elite Dangerous"}]},
                    "/twitch/users": {"data": [{"id": "me"}]},
                }
                if parse_qs(url.query).get("broadcastStatus") == ["active"]:
                    replies["/youtube/liveBroadcasts"] = {"items": []}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(replies[url.path]).encode())

            def do_PATCH(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                writes.append((self.command, self.path, payload))
                self.send_response(204)
                self.end_headers()

            do_PUT = do_PATCH

        with ThreadingHTTPServer(("127.0.0.1", 0), Service) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                local = "http://127.0.0.1:" + str(server.server_port)
                with patch.dict(BASE, {p: local + "/" + p + "/" for p in BASE}):
                    w = self.window
                    self.auth.session.return_value = ("local-test", "local-app")
                    w.studio = Studio(self.auth)
                    w.headline.set("Мой эфир")
                    w.tags.set("На русском, RPG")
                    for selected in w.selected.values():
                        selected.set(True)
                    w.apply()
                    self.wait()
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual(w.failed, [])
        self.assertEqual(writes, [
            ("PUT", "/youtube/videos?part=snippet", {"id": "v", "snippet": {"title": "Мой эфир",
             "description": "Ссылки канала", "categoryId": "20", "tags": ["На русском", "RPG"]}}),
            ("PATCH", "/kick/v1/channels", {"stream_title": "Мой эфир", "category_id": 8,
                                             "custom_tags": ["На русском", "RPG"]}),
            ("PATCH", "/twitch/channels?broadcaster_id=me", {"title": "Мой эфир", "game_id": "17",
                                                             "tags": ["Нарусском", "RPG"]}),
        ])


if __name__ == "__main__":
    unittest.main()
