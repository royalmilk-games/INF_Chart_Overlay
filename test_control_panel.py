import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from overlay_app import QApplication, ChartOverlayWindow, SidePanel, SettingsDialog
from recog_bridge import RecogSnapshot


class Controls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = root / "config.json"
        self.path.write_text(json.dumps({"external": {"enabled": True},
                                         "display": {"auto_loop": {"enabled": True}}}))
        self.w = ChartOverlayWindow(root)
        self.addCleanup(self.w.close)
        self.w.show()
        self.p = SidePanel(self.w)
        self.addCleanup(self.p.close)
        self.p.show()
        self.app.processEvents()

    def test_position(self):
        from PyQt6.QtCore import QRect
        w = self.w
        self.assertEqual(w.geometry(), QRect(16, 260, 700, 250))
        self.assertTrue(QRect(15, 219, 715, 374).contains(w.geometry()))
        rects = json.loads(Path(__file__).with_name("select_rects_1080p.json").read_bytes())
        for name in ("sp_badge", "selected_row"):
            x, y, right, bottom = rects[name]
            self.assertFalse(w.geometry().intersects(QRect(x, y, right-x, bottom-y)))
        d = SettingsDialog(self.p)
        d.coords["x"].setValue(147)
        self.assertEqual((w.x(), w.y()), (16, 260))
        d.coords["y"].setValue(433)
        d.accept()
        self.assertEqual((w.x(), w.y()), (147, 433))
        cfg = json.loads(self.path.read_bytes())
        self.assertEqual(cfg["display"]["position"], {"x": 147, "y": 433})
        self.assertTrue(cfg["display"]["auto_loop"]["enabled"])
        w.hide()
        w.move(0, 0)
        w.show()
        self.assertEqual((w.x(), w.y()), (147, 433))
        restored = ChartOverlayWindow(self.path.parent)
        self.addCleanup(restored.close)
        self.assertEqual((restored.x(), restored.y()), (147, 433))

    def test_controls(self):
        p, w = self.p, self.w
        self.assertEqual(p.windowTitle(), "INF_Chart_Overlay[ver1.0]")
        from PyQt6.QtWidgets import QLabel
        captions = {label.text() for label in p.findChildren(QLabel)}
        self.assertFalse(captions & {"譜面データ", "外部連携", "常時表示"})
        d = SettingsDialog(p)
        for spin in (*d.coords.values(), d.interval):
            self.assertTrue(76 <= spin.width() <= 88)
            self.assertTrue(28 <= spin.height() <= 30)
        self.assertEqual(p.clock.interval(), 1000)
        with patch.object(w, "started", 100.0), patch("overlay_app.monotonic", return_value=3761.0):
            p._tick()
            self.assertEqual(p.uptime.text(), "01:01:01")
        self.assertIn("オフ", p.status.text())
        p.buttons["2P"].click()
        w.loop_timer.timeout.emit()
        self.assertEqual(w.current_index, 1)
        for key in ("rival_score", "score_class", "clear_rate"):
            d.items[key].click()
        self.assertTrue(d.items["clear_rate"].isChecked())
        d.accept()
        self.assertEqual(w.selected_items, ["clear_rate"])
        self.assertFalse(w.loop_timer.isActive())
        d = SettingsDialog(p)
        d.items["score_class"].click()
        d.interval.setValue(13)
        d.accept()
        self.assertTrue(w.loop_timer.isActive())
        self.assertEqual(w.loop_timer.interval(), 13000)
        cfg = json.loads(self.path.read_text("utf-8"))
        self.assertEqual(cfg["play_side"], "2P")
        self.assertEqual(cfg["display"]["selected_items"], ["clear_rate", "score_class"])
        self.assertEqual(cfg["display"]["auto_loop"], {"enabled": True, "interval_sec": 13})
        self.assertTrue(cfg["external"]["enabled"])
        self.assertFalse(hasattr(p, "toggle") or hasattr(p, "next_button"))
        self.assertTrue(w.isVisible())
        self.assertEqual((w.width(), w.height()), (700, 250))
        self.path.write_text("{")
        d = SettingsDialog(p)
        d.interval.setValue(20)
        d.items["score_class"].click()
        d.accept()
        self.assertFalse(d.error.isHidden())
        self.assertEqual(d.result(), 0)
        self.assertEqual(w.loop_timer.interval(), 13000)
        self.assertIn("score_class", w.selected_items)
        self.assertEqual(self.path.read_text(), "{")

    def test_loop_default(self):
        self.path.write_text('{}')
        w = ChartOverlayWindow(self.path.parent)
        self.addCleanup(w.close)
        p = SidePanel(w)
        self.addCleanup(p.close)
        self.assertFalse(w.lane_graph.isHidden())
        self.assertFalse(w.density_graph.isHidden())
        d = SettingsDialog(p)
        self.assertEqual([v.text() for v in d.items.values()],
                         ["CPIデータ", "ライバルスコア（未実装）", "スコアクラス（未実装）"])
        self.assertFalse(d.auto_loop.isChecked())
        self.assertFalse(w.loop_timer.isActive())
        self.assertEqual(w.item_title.text(), "CPIデータ")
        d = SettingsDialog(p)
        d.auto_loop.click()
        d.accept()
        self.assertTrue(w.loop_timer.isActive())
        w.loop_timer.timeout.emit()
        self.assertEqual(w.item_title.text(), "ライバルスコア（未実装）")
        self.assertTrue(json.loads(self.path.read_text())["display"]["auto_loop"]["enabled"])
        d = SettingsDialog(p)
        d.auto_loop.click()
        d.accept()
        self.assertFalse(w.loop_timer.isActive())
        self.assertEqual(w.item_title.text(), "CPIデータ")
        self.assertFalse(json.loads(self.path.read_text())["display"]["auto_loop"]["enabled"])

    def test_menu_cancel(self):
        from PyQt6.QtWidgets import QGroupBox, QDialogButtonBox
        from PyQt6.QtCore import QTimer
        p = self.p
        menus = p.menu.actions()
        self.assertEqual([a.text() for a in menus], ["ファイル(&F)", "ヘルプ(&H)"])
        self.assertEqual([g.title() for g in p.findChildren(QGroupBox)],
                         ["ゲーム画面取得状態", "ステータス・基本設定"])
        actions = menus[0].menu().actions()
        self.assertEqual([a.text() for a in actions], ["基本設定", "終了"])
        with patch("overlay_app.QMessageBox.about") as about:
            menus[1].menu().actions()[1].trigger()
            about.assert_called_once_with(p, "バージョン情報", p.windowTitle())
        before = self.path.read_bytes()
        seen = []

        def cancel():
            d = self.app.activeModalWidget()
            seen.append(d.windowTitle())
            d.coords["x"].setValue(321)
            d.auto_loop.click()
            d.pinned.click()
            d.theme.setCurrentIndex(2)
            d.actions.button(QDialogButtonBox.StandardButton.Cancel).click()

        QTimer.singleShot(0, cancel)
        actions[0].trigger()
        self.assertEqual(seen, ["基本設定"])
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.w.x(), 16)
        self.assertTrue(self.w.loop_enabled)
        self.assertEqual(p.theme, "system")

    def test_theme_topmost(self):
        from PyQt6.QtCore import QTimer, Qt
        from PyQt6.QtWidgets import QDialogButtonBox
        p, w = self.p, self.w
        original = w.windowFlags(), w.styleSheet(), w.isVisible()
        flag = Qt.WindowType.WindowStaysOnTopHint
        for theme, pinned in (("dark", True), ("light", False), ("system", True)):
            def apply():
                d = self.app.activeModalWidget()
                d.pinned.setChecked(pinned)
                d.theme.setCurrentIndex(d.theme.findData(theme))
                d.actions.button(QDialogButtonBox.StandardButton.Ok).click()

            with patch("overlay_app.system_dark", return_value=True):
                QTimer.singleShot(0, apply)
                p.menu.actions()[0].menu().actions()[0].trigger()
            self.assertEqual(p.dark, theme != "light")
            self.assertIn("#f3f5f8" if theme == "light" else "#202328", p.styleSheet())
            self.assertTrue(p.isVisible())
            self.assertEqual(bool(p.windowFlags() & flag), pinned)
            self.assertEqual(original, (w.windowFlags(), w.styleSheet(), w.isVisible()))
            self.assertEqual(json.loads(self.path.read_bytes())["control_panel"],
                             {"theme": theme, "always_on_top": pinned})
        restored = ChartOverlayWindow(self.path.parent)
        self.addCleanup(restored.close)
        panel = SidePanel(restored)
        self.addCleanup(panel.close)
        self.assertTrue(panel.windowFlags() & flag)

    def test_windows_theme(self):
        from overlay_app import system_dark
        with patch("winreg.OpenKey"), patch("winreg.QueryValueEx") as query:
            for value in (0, 1):
                query.return_value = (value, 4)
                self.assertEqual(system_dark(), value == 0)
                self.assertEqual(query.call_args.args[1], "AppsUseLightTheme")
            query.side_effect = OSError
            self.assertFalse(system_dark())

    def test_recognition(self):
        p, w = self.p, self.w
        w.frame_provider = Mock(side_effect=[None, object(), object(), object(), RuntimeError()])
        w.bridge.poll = Mock(side_effect=[
            (RecogSnapshot("SP", "ANOTHER", 12, "A", True), True),
            (RecogSnapshot("DP"), False),
            (RecogSnapshot("SP", "NORMAL", 2, "Alpheratz", True), True)])
        w.resolver.db = {"A": {"SP": {"ANOTHER": {}}}}
        w.resolver.musics = {"Alpheratz": {"SP": {"NORMAL": "2"}}}
        w._refresh_song()
        self.assertIn("待機中", p.status.text())
        w._refresh_song()
        self.assertEqual(p.song.text(), "A (SP ANOTHER ★12)")
        self.assertEqual(w.source, "song_db")
        self.assertIn("認識中 (SP)", p.status.text())
        w._refresh_song()
        self.assertIn("DP除外", p.status.text())
        self.assertEqual(p.song.text(), "A (SP ANOTHER ★12)")
        w._refresh_song()
        self.assertEqual(w.source, "musictable_only")
        self.assertIn("Alpheratz", p.song.text())
        w._refresh_song()
        self.assertIn("エラー", p.status.text())


if __name__ == "__main__":
    unittest.main(verbosity=2)
