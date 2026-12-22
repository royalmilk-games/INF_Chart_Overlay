import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from time import monotonic
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QDialogButtonBox
from PyQt6.QtTest import QTest
from overlay_app import (ChartOverlayWindow, SidePanel, SettingsDialog,
                         SpoutCapture, DEFAULT_SENDER)


class CaptureMenu(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "config.json"
        self.path.write_text('{"other": 12, "capture":{"extra": 9}}')

    def window(self, source=None):
        w = ChartOverlayWindow(self.root, source, capture_mode=source is not None)
        self.addCleanup(w.close)
        p = SidePanel(w)
        self.addCleanup(p.close)
        return w, p

    def test_menu_dialog(self):
        w, p = self.window()
        self.assertEqual([a.text() for a in p.menu.actions()], ["ファイル(&F)", "OBS連携(&O)", "ヘルプ(&H)"])
        before = self.path.read_bytes()
        d = SettingsDialog(p)
        self.assertEqual(d.spout_sender.text(), DEFAULT_SENDER)
        d.spout_sender.setText("discard")
        d.methods["bitblt"].click()
        d.actions.button(QDialogButtonBox.StandardButton.Cancel).click()
        self.assertEqual(self.path.read_bytes(), before)
        d = SettingsDialog(p)
        d.spout_sender.setText(" My Sender ")
        d.accept()
        cfg = json.loads(self.path.read_bytes())
        self.assertEqual(cfg["capture"], {"extra": 9, "mode": "spout", "spout_sender": "My Sender"})
        self.assertEqual(cfg["other"], 12)
        self.assertIsNone(w._worker)

    def test_exclusive_checks_and_empty_sender(self):
        from PyQt6.QtWidgets import QCheckBox
        w, p = self.window()
        d = SettingsDialog(p)
        spout, direct = d.method_group.buttons()
        self.assertTrue(d.method_group.exclusive())
        self.assertTrue(all(isinstance(b, QCheckBox) for b in (spout, direct)))
        self.assertEqual([spout.text(), direct.text()], ["Spout経由（推奨）", "BitBlt（直接取得）"])
        self.assertTrue(spout.isChecked())
        direct.click()
        direct.click()
        self.assertTrue(direct.isChecked())
        self.assertFalse(spout.isChecked())
        self.assertFalse(d.spout_sender.isEnabled())
        d.accept()
        self.assertTrue(SettingsDialog(p).methods["bitblt"].isChecked())
        d = SettingsDialog(p)
        d.methods["spout"].click()
        d.spout_sender.setText("  ")
        d.accept()
        self.assertTrue(SettingsDialog(p).methods["spout"].isChecked())
        self.assertEqual(json.loads(self.path.read_bytes())["capture"]["spout_sender"], DEFAULT_SENDER)
        self.assertEqual(d.spout_sender.text(), DEFAULT_SENDER)
        self.assertEqual(SettingsDialog(p).spout_sender.text(), DEFAULT_SENDER)

    def test_save_failure(self):
        w, p = self.window()
        old = self.path.read_bytes()
        d = SettingsDialog(p)
        d.methods["bitblt"].click()
        with patch("overlay_app.save_settings", side_effect=OSError):
            d.accept()
        self.assertFalse(d.error.isHidden())
        self.assertEqual(self.path.read_bytes(), old)

    @patch("overlay_app.game_window_visible", return_value=True)
    def test_worker_switch(self, visible):
        events = []
        started, release = Event(), Event()
        class Fake(SpoutCapture):
            def __call__(self):
                if self.sender == "old":
                    started.set()
                    release.wait(3)
                return None
            def close(self):
                events.append(("closed", self.sender, get_ident()))

        def factory(mode, sender):
            events.append(("new", mode, sender))
            return Fake(sender)

        def settle():
            end = monotonic() + 3
            while w._switching and monotonic() < end:
                QTest.qWait(10)
            self.assertFalse(w._switching)

        with patch("overlay_app.make_provider", side_effect=factory):
            w, p = self.window(Fake("old"))
            self.addCleanup(release.set)
            self.assertTrue(started.wait(2))
            previous = w._worker
            d = SettingsDialog(p)
            d.methods["bitblt"].click()
            d.accept()
            self.assertEqual(w.source_name, "BitBlt")
            self.assertEqual(json.loads(self.path.read_bytes())["capture"]["mode"], "bitblt")
            self.assertFalse(events)
            release.set()
            settle()
            self.assertEqual(events[:2], [("closed", "old", previous.ident), ("new", "bitblt", DEFAULT_SENDER)])
            with patch.object(w, "_received") as receive:
                w._receive_current(0, None, "stale")
                receive.assert_not_called()
            d = SettingsDialog(p)
            d.methods["spout"].click()
            d.accept()
            settle()
            self.assertEqual(w.source_name, "Spout")
            d = SettingsDialog(p)
            d.spout_sender.setText("custom")
            d.accept()
            settle()
            self.assertEqual(w.frame_provider.sender, "custom")
            self.assertEqual(events[-1], ("new", "spout", "custom"))
            w.close()
            self.assertFalse(w._worker.is_alive())
