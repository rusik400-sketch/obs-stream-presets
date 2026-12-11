import json
import unittest
from unittest.mock import patch

from stream_browser import firefox_editor


class FirefoxTests(unittest.TestCase):
    @patch("stream_browser.subprocess.run")
    def test_kick_age_check_has_fixed_destination(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = b"OK"
        firefox_editor("kick", "player", "Example Game", content=True, preview=True)
        job = json.loads(run.call_args.kwargs["input"])
        self.assertEqual(job["channel"], "player")
        self.assertEqual(job["url"], "https://dashboard.kick.com/stream")
        self.assertTrue(job["preview"] and job["content"])
        with self.assertRaises(ValueError):
            firefox_editor("kick", "../other", "Example Game", content=True)

    @patch("stream_browser.subprocess.run")
    def test_only_plain_targets_accepted(self, run):
        for platform, target in [("twitch", "bad/name"), ("youtube", "../other"), ("kick", "123")]:
            with self.assertRaises(ValueError):
                firefox_editor(platform, target, "Example Game")
        run.assert_not_called()

    @patch("stream_browser.subprocess.run")
    def test_user_input_is_data_not_shell_code(self, run):
        run.return_value.returncode = 0
        run.return_value.stdout = b"OK\r\n"
        title = 'Имя "quoted" $title | echo \n with & and punctuation'
        firefox_editor("twitch", "Example", "My Game", title, ["Tag"])
        cmd = run.call_args.args[0]
        self.assertNotIn(title, " ".join(cmd))
        self.assertNotIn("My Game", " ".join(cmd))
        job = json.loads(run.call_args.kwargs["input"])
        self.assertEqual(job["title"], title)
        self.assertEqual(job["url"], "https://dashboard.twitch.tv/popout/u/example/stream-manager/edit-stream-info")
        self.assertFalse(job["preview"])
        self.assertFalse(job["verify_only"])

    @patch("stream_browser.subprocess.run")
    def test_error_or_unconfirmed_save_is_not_success(self, run):
        run.return_value.returncode = 1
        run.return_value.stdout = "ERROR:Нет совпадения".encode()
        with self.assertRaisesRegex(RuntimeError, "Нет совпадения"):
            firefox_editor("youtube", "video-id123", "My Game", preview=True)
        job = json.loads(run.call_args.kwargs["input"])
        self.assertTrue(job["preview"])
        self.assertEqual(job["url"], "https://studio.youtube.com/video/video-id123/edit")
        run.return_value.returncode = 0
        run.return_value.stdout = b""
        with self.assertRaises(RuntimeError):
            firefox_editor("youtube", "video-id123", "My Game")
