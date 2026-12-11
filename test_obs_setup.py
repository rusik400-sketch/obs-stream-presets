import gc
import json
from pathlib import Path
import tempfile
import tkinter as tk
import unittest
from unittest.mock import patch, Mock

from obs_setup import COLLECTION, LEGACY, canvas, existing_collection, prepare_obs, scene_document
from setup_window import SetupWindow


class SetupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / "obs-studio"
        self.folder = self.root / "Утилита с пробелами"
        self.folder.mkdir()
        for file in ("picker.lua", "game_window.lua"):
            (self.folder / file).touch()
        self.scenes = self.config / "basic/scenes"
        self.scenes.mkdir(parents=True)
        self.profile = self.config / "basic/profiles/Existing"
        self.profile.mkdir(parents=True)
        self.ini = self.profile / "basic.ini"
        self.ini.write_text("[Video]\nBaseCX=2560\nBaseCY=1440\n", encoding="utf-8")
        (self.config / "user.ini").write_text("[Basic]\nProfileDir=Existing\n", encoding="utf-8")
        self.running = self.enterContext(patch("obs_setup.obs_running", return_value=False))

    def test_create_and_reuse_separate_scene_without_touching_originals(self):
        path = self.scenes / "original.json"
        path.write_text('{"name":"Original"}')
        before = {p: p.read_bytes() for p in self.config.rglob("*") if p.is_file()}
        self.assertEqual(canvas(self.config), (2560, 1440))
        self.assertEqual(prepare_obs(self.config, self.folder), COLLECTION)
        new = self.scenes / "Stream_Presets.json"
        doc = json.loads(new.read_bytes())
        video, audio, scene = doc["sources"]
        self.assertEqual(doc["resolution"], {"x": 2560, "y": 1440})
        self.assertTrue(video["private_settings"]["game_picker_auto"])
        self.assertEqual(audio["id"], "wasapi_process_output_capture")
        self.assertEqual([x["source_uuid"] for x in scene["settings"]["items"]], [video["uuid"], audio["uuid"]])
        self.assertEqual(doc["modules"]["scripts-tool"][0]["path"], (self.folder / "picker.lua").as_posix())
        doc["sources"].append({"name": "Overlay", "id": "browser_source"})
        new.write_text(json.dumps(doc))
        self.running.return_value = True
        self.assertEqual(prepare_obs(self.config, self.folder), COLLECTION)
        self.assertEqual(json.loads(new.read_bytes()), doc)
        for file, data in before.items():
            self.assertEqual(file.read_bytes(), data)

    def test_setup_refuses_running_obs_uninitialized_profile_or_collisions(self):
        self.running.return_value = True
        with self.assertRaisesRegex(ValueError, "Закрой OBS"):
            prepare_obs(self.config, self.folder)
        self.running.return_value = False
        self.ini.rename(self.profile / "initial.ini")
        with self.assertRaisesRegex(ValueError, "Сначала запусти"):
            prepare_obs(self.config, self.folder)
        self.assertEqual(list(self.scenes.iterdir()), [])
        (self.profile / "initial.ini").rename(self.ini)
        existing = self.scenes / "Stream_Presets.json"
        existing.write_text("invalid")
        with self.assertRaisesRegex(ValueError, "уже занят"):
            prepare_obs(self.config, self.folder)
        self.assertEqual(existing.read_text(), "invalid")
        existing.write_text(json.dumps({"name": COLLECTION}))
        with self.assertRaisesRegex(ValueError, "уже есть"):
            prepare_obs(self.config, self.folder)

    def test_legacy_mailbox_must_match(self):
        (self.config / "basic/profiles" / LEGACY).mkdir()
        doc = scene_document(self.folder, 1920, 1080)
        doc["name"] = LEGACY
        (self.scenes / "legacy.json").write_text(json.dumps(doc))
        self.assertEqual(existing_collection(self.config, self.folder), LEGACY)
        self.assertIsNone(existing_collection(self.config, self.root))

    def test_setup_wizard_and_skip(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(gc.collect)
        self.addCleanup(root.destroy)
        self.addCleanup(root.update_idletasks)
        exe = self.root / "bin/64bit/obs64.exe"
        exe.parent.mkdir(parents=True)
        exe.touch()
        done = Mock()
        with patch("setup_window.find_obs", return_value=exe), patch("setup_window.Auth"), \
                patch("setup_window.obs_config", return_value=self.config):
            wizard = SetupWindow(root, self.folder, {}, done)
            wizard.accounts()
            wizard.complete()
            done.assert_called_once_with({"complete": True})
            self.assertEqual(list(self.scenes.iterdir()), [])
            wizard = SetupWindow(root, self.folder, {}, done)
            wizard.prepare()
            self.assertIn("ШАГ 2", wizard.step.get())
            wizard.complete()
            done.assert_called_with({"complete": True, "obs": str(exe), "collection": COLLECTION})


if __name__ == "__main__":
    unittest.main()
