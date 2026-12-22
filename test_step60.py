import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile, BadZipFile
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox, QGroupBox

import updater as u
from overlay_app import ChartOverlayWindow, SidePanel, SettingsDialog

REPO = "example/overlay"
ASSET = {"name": "INF_Chart_Overlay.zip", "browser_download_url":
         "https://github.com/example/overlay/releases/download/v2/app.zip"}


class Updates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = {"update": {"github_repo": REPO}, "other": 42}
        self.path = self.root / "config.json"
        self.path.write_text(json.dumps(self.cfg))

    def panel(self):
        w = ChartOverlayWindow(self.root)
        w.recog_timer.stop()
        self.addCleanup(w.close)
        p = SidePanel(w)
        self.addCleanup(p.close)
        return p

    def test_versions(self):
        releases = [dict(tag_name=t, assets=[ASSET]) for t in
                    ["v1.2", "v1.10", "v2.0-rc.1", "invalid"]]
        releases.extend([dict(tag_name="v4", draft=True), dict(tag_name="v3", prerelease=True, assets=[ASSET])])
        self.assertEqual(u.choose(releases, REPO)[0], "1.10")
        self.assertEqual(u.choose(releases, REPO, True)[0], "3")
        self.assertEqual(u.choose(releases[:3], REPO, True)[0], "2.0rc1")
        self.assertIsNone(u.choose(releases, REPO, current="1.10"))
        self.assertIsNone(u.choose([dict(tag_name="v2", assets=[])], REPO)[1])

    @patch("updater.urlopen")
    def test_check(self, get):
        self.assertIsNone(u.check({}))
        self.cfg["update"]["check_on_startup"] = False
        self.assertIsNone(u.check(self.cfg))
        get.assert_not_called()
        get.return_value = io.BytesIO(json.dumps([dict(tag_name="v2", assets=[ASSET])]).encode())
        self.assertEqual(u.check(self.cfg, True), ("2", ASSET))
        self.assertEqual(get.call_args.kwargs["timeout"], 5)

    def test_settings(self):
        p = self.panel()
        self.assertEqual([a.text() for a in p.menu.actions()[2].menu().actions()], ["更新を確認", "バージョン情報"])
        d = SettingsDialog(p)
        from PyQt6.QtWidgets import QTabWidget
        self.assertIsNone(d.findChild(QTabWidget))
        self.assertFalse(hasattr(d, "obs_enabled"))
        self.assertEqual([g.title() for g in d.findChildren(QGroupBox)],
                         ["ゲーム画面取得", "右側パネル・ループ設定", "表示位置", "その他", "アップデート関連"])
        self.assertTrue(d.check_start.isChecked())
        self.assertFalse(d.prerelease.isChecked())
        d.check_start.click()
        d.reject()
        self.assertEqual(json.loads(self.path.read_bytes()), self.cfg)
        d = SettingsDialog(p)
        d.check_start.click()
        d.prerelease.click()
        d.accept()
        cfg = json.loads(self.path.read_bytes())
        self.assertEqual(cfg["update"], dict(github_repo=REPO, check_on_startup=False, include_prerelease=True))
        self.assertEqual(cfg["other"], 42)

    def test_obs_menu(self):
        from overlay_app import ObsSettingsDialog, panel_style
        panel = self.panel()
        action = panel.menu.actions()[1]
        self.assertIsNone(action.menu())
        for dark in (False, True):
            panel.setStyleSheet(panel_style(dark))
            from PyQt6.QtCore import QTimer
            opened = []

            def close_dialog():
                dialog = self.app.activeModalWidget()
                if dialog is not None:
                    opened.append(dialog)
                    dialog.reject()

            QTimer.singleShot(0, close_dialog)
            action.trigger()
            self.assertEqual(len(opened), 1)
            dialog = opened[0]
            self.assertIsInstance(dialog, ObsSettingsDialog)
            self.assertEqual(dialog.windowTitle(), "OBS連携")
            self.assertEqual([g.title() for g in dialog.findChildren(QGroupBox)], ["OBS連携（ブラウザソース）"])
            for control in (dialog.obs_enabled, dialog.obs_port, dialog.obs_url, dialog.obs_copy,
                            dialog.obs_preview, dialog.obs_display):
                self.assertTrue(dialog.isAncestorOf(control))

    def test_obs_buttons(self):
        from PyQt6.QtWidgets import QDialogButtonBox
        from overlay_app import ObsSettingsDialog
        button = QDialogButtonBox.StandardButton
        panel = self.panel()
        for action in (button.Cancel, button.Ok):
            d = ObsSettingsDialog(panel)
            d.obs_port.setValue(18888)
            d.obs_preview.click()
            d.obs_display.setCurrentIndex(d.obs_display.findData("both"))
            d.actions.button(action).click()
            saved = json.loads(self.path.read_bytes())
            if action == button.Cancel:
                self.assertEqual(saved, self.cfg)
                self.assertNotIn("obs", panel.overlay.cfg)
            else:
                expected = dict(enabled=False, port=18888, preview_mode=True, display_mode="both")
                self.assertEqual(saved, dict(self.cfg, obs=expected))
                self.assertEqual(panel.overlay.cfg["obs"], expected)
                SettingsDialog(panel).accept()
                self.assertEqual(json.loads(self.path.read_bytes())["obs"], expected)

    def test_answer(self):
        p = self.panel()
        for label in ("いいえ", "はい"):
            def click():
                box = self.app.activeModalWidget()
                next(b for b in box.buttons() if b.text() == label).click()
            QTimer.singleShot(0, click)
            p.update_manual = p.installing = False
            with patch.object(p, "_run_update") as run, patch.object(u, "prepare") as prepare:
                p._update_finished(p.update_token, ("2", ASSET), True)
                if label == "はい":
                    run.call_args.args[0]()
                    prepare.assert_called_once_with(ASSET)
                else:
                    run.assert_not_called()
                    prepare.assert_not_called()

    def test_timeout_and_late_result(self):
        p = self.panel()
        p.update_manual = p.installing = False
        with patch.object(QMessageBox, "information") as msg, patch.object(p, "_confirm_update") as confirm:
            p._update_finished(0, None, False)
            p._update_finished(0, ("2", ASSET), True)
            confirm.assert_not_called()
            msg.assert_not_called()
            p.update_manual = True
            p._update_finished(p.update_token, None, False)
            msg.assert_called_once()

    def archive(self, extra=None):
        archive = self.root / "app.zip"
        lib = io.BytesIO()
        with ZipFile(lib, "w") as z:
            z.writestr("test.pyc", b"sample")
        with ZipFile(archive, "w") as z:
            z.writestr("app/" + u.EXE, b"MZ" + bytes(58) + (64).to_bytes(4, "little") + b"PE\0\0")
            z.writestr("app/_internal/python313.dll", b"sample")
            z.writestr("app/_internal/base_library.zip", lib.getvalue())
            z.writestr("app/config.json", b"overwrite")
            z.writestr("app/data/chart", b"overwrite")
            if extra:
                z.writestr(extra, b"bad")
        return archive

    def test_unpack(self):
        target = self.root / "new"
        u.unpack(self.archive(), target)
        self.assertEqual({p.name for p in target.iterdir()}, {u.EXE, "_internal"})
        for path in ("app/../config.json", "app/_internal/..\\data", "C:/bad", "/bad", "app/_internal/x:stream"):
            with self.assertRaises(ValueError):
                u.unpack(self.archive(path), self.root / "unsafe")
        with self.assertRaises(BadZipFile):
            u.unpack(self.path, target)

    def test_helper_without_launch(self):
        stage = self.root / "stage"
        u.unpack(self.archive(), stage / "new")
        exe = self.root / u.EXE
        exe.write_bytes(b"old")
        (self.root / "_internal").mkdir()
        cache = self.root / "data/chart"
        cache.parent.mkdir()
        cache.write_bytes(b"keep")
        script = u.HELPER.replace("$parent.WaitForExit(120000)", "$true")
        script = "function Start-Process($FilePath,$WorkingDirectory) { Write-Output 'restart' }\n" + script
        result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            cwd=self.root, env={**os.environ,"INF_UPDATE_STAGE": str(stage),"INF_UPDATE_PID":str(os.getpid())},
            capture_output=True, timeout=15, check=True)
        self.assertIn(b"restart", result.stdout)
        self.assertTrue(exe.read_bytes().startswith(b"MZ"))
        self.assertEqual((stage / "previous" / u.EXE).read_bytes(), b"old")
        self.assertEqual(cache.read_bytes(), b"keep")
        self.assertEqual(json.loads(self.path.read_bytes()), self.cfg)

    def test_download_integrity(self):
        import hashlib
        import sys
        raw = self.archive().read_bytes()
        asset = dict(ASSET, size=len(raw), digest="sha256:bad")
        with patch.object(sys, "frozen", True, create=True), patch.object(sys, "executable", str(self.root / u.EXE)), \
                patch.object(u, "start_helper") as helper, patch.object(u, "urlopen") as get:
            def fake(*args, **kwargs):
                stream = io.BytesIO(raw)
                stream.geturl = lambda: ASSET["browser_download_url"]
                return stream
            get.side_effect = fake
            with self.assertRaises(ValueError):
                u.prepare(asset)
            helper.assert_not_called()
            asset["digest"] = "sha256:" + hashlib.sha256(raw).hexdigest()
            u.prepare(asset)
            stage = helper.call_args.args[0]
            self.assertEqual({p.name for p in (stage / "new").iterdir()}, {u.EXE, "_internal"})

    def test_rollback(self):
        stage = self.root / "stage"
        (stage / "new/_internal").mkdir(parents=True)
        exe = self.root / u.EXE
        exe.write_bytes(b"old")
        original = self.root / "_internal/original"
        original.parent.mkdir()
        original.write_bytes(b"old runtime")
        script = u.HELPER.replace("$parent.WaitForExit(120000)", "$true")
        script = "function Start-Process($FilePath,$WorkingDirectory) { Write-Output 'restart' }\n" + script
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            cwd=self.root, env={**os.environ,"INF_UPDATE_STAGE":str(stage),"INF_UPDATE_PID":str(os.getpid())},
            capture_output=True, timeout=15, check=True)
        self.assertEqual(exe.read_bytes(), b"old")
        self.assertEqual(original.read_bytes(), b"old runtime")
        self.assertEqual(json.loads(self.path.read_bytes()), self.cfg)
