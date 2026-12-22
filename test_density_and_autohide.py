import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from overlay_app import QApplication, ChartOverlayWindow, SidePanel, SettingsDialog


class DensityVisibility(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "config.json"
        self.path.write_text('{"play_side":"2P","display":{"selected_items":["notes_radar"]}}')

    @patch("overlay_app.game_window_visible", return_value=False)
    def test_background_spout(self, active):
        from spout_capture import SpoutCapture
        source = Mock(spec=SpoutCapture, return_value=None)
        source.status = "Spout: 送信待ち (Spout_OBS_Filter)"
        w = ChartOverlayWindow(self.root, source, capture_mode=True)
        self.addCleanup(w.close)
        panel = SidePanel(w)
        self.addCleanup(panel.close)
        self.assertEqual(panel.status.text(), source.status)
        frame = object()
        source.return_value = frame
        source.status = "Spout: 受信中"
        w.bridge = Mock()
        st = Mock(error=None, is_sp=True, playmode="SP", songname="A", difficulty=None)
        w.bridge.poll.return_value = (st, False)
        w._refresh_song()
        w.bridge.poll.assert_called_once_with(frame)
        self.assertFalse(w.isVisible())
        self.assertEqual(panel.status.text(), "Spout: 受信中 (SP / オーバーレイ自動非表示)")
        source.return_value = None
        source.status = "Spout: エラー (OpenGL)"
        w._refresh_song()
        self.assertEqual(panel.status.text(), source.status)
        active.return_value = True
        source.return_value = frame
        with patch.object(w, "_maintain_topmost"):
            w._refresh_song()
        self.assertTrue(w.isVisible())
        self.assertEqual(panel.status.text(), "Spout: 受信中 (SP)")

    def test_spout_context_failure(self):
        from spout_capture import SpoutCapture
        with patch("SpoutGL.SpoutReceiver") as factory:
            r = factory.return_value
            r.createOpenGL.return_value = False
            self.assertEqual(SpoutCapture().read(), (None, "Spout: エラー (OpenGL)"))
            r.receiveImage.assert_not_called()
            r.releaseReceiver.assert_called_once()

    def test_legacy_density_selection(self):
        original = '{"display":{"selected_items":["density_graph"]}}'
        self.path.write_text(original)
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.show()
        self.assertEqual(w.selected_items, ["clear_rate"])
        self.assertTrue(w.density_graph.isVisible())
        self.assertEqual(self.path.read_text(), original)

    def test_density(self):
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.show()
        p = SidePanel(w)
        self.addCleanup(p.close)
        self.assertNotIn("density_graph", SettingsDialog(p).items)
        dialog = SettingsDialog(p)
        dialog.items["score_class"].click()
        dialog.accept()
        w._next_item()
        self.app.processEvents()
        g = w.density_graph
        self.assertTrue(g.isVisible())
        self.assertEqual((w.width(), w.height()), (700, 250))
        for values in (None, [], [0, 0], [10, 20, 40, 15]):
            g.set_density(values)
            img = g.grab().toImage()
            self.assertFalse(img.isNull())
            self.assertEqual(g.placeholder, "" if values else "---")
        for i, value in enumerate(values):
            x = (2*i+1)*img.width()//8
            self.assertEqual(sum(img.pixelColor(x, y).name() == "#e1faff"
                                 for y in range(img.height())), 2 * round(value * 27 / 48))
        dialog = SettingsDialog(p)
        dialog.items["score_class"].click()
        dialog.accept()
        self.assertTrue(g.isVisible())
        self.assertEqual(json.loads(self.path.read_text())["display"]["selected_items"], ["clear_rate"])
        self.assertEqual(w.lane_graph.play_side, "2P")

    def check_title(self, name, title):
        from overlay_app import game_window_visible
        user, windows = Mock(), Mock()
        user.EnumWindows.side_effect = lambda visit, arg: all(visit(h, arg) for h in (11, 22))
        user.IsWindowVisible.return_value = True
        user.IsIconic.side_effect = lambda h: h == 11
        def read_title(hwnd, buffer, size):
            buffer.value = title
            return len(title)
        user.GetWindowTextW.side_effect = read_title
        if isinstance(name, Exception):
            windows.get_filename.side_effect = name
        else:
            windows.get_filename.return_value = name
        with patch.dict("sys.modules", windows=windows), patch("ctypes.WinDLL", return_value=user):
            result = game_window_visible()
        windows.get_filename.assert_called_once_with(22)
        return result

    def test_title_partial_match(self):
        self.assertTrue(self.check_title(None, "[Game] beatmania IIDX INFINITAS 2026"))

    def test_permission_denied(self):
        self.assertTrue(self.check_title(PermissionError(), "beatmania IIDX INFINITAS"))
        self.assertFalse(self.check_title(PermissionError(), "OBS Studio"))

    def test_topmost_no_activate(self):
        user = Mock()
        user.GetWindowLongW.return_value = 0x8080020
        window = Mock()
        window.isMinimized.return_value = False
        window.winId.return_value = 123
        with patch("overlay_app.QApplication") as app, patch("ctypes.WinDLL", return_value=user):
            app.platformName.return_value = "windows"
            ChartOverlayWindow._maintain_topmost(window)
        user.SetWindowPos.assert_called_once_with(123, -1, 0, 0, 0, 0, 0x53)

    def test_capture(self):
        user = Mock()
        handles = []
        user.EnumWindows.side_effect = lambda visit, arg: all(visit(h, arg) for h in handles)
        user.IsWindowVisible.return_value = True
        user.GetWindowTextW.return_value = 0
        user.IsIconic.return_value = 0
        windows = Mock()
        windows.get_filename.return_value = "bm2dx.exe"
        provider = Mock(return_value=None)
        with patch.dict("sys.modules", windows=windows), patch("ctypes.WinDLL", return_value=user), \
                patch.object(ChartOverlayWindow, "_maintain_topmost") as top:
            w = ChartOverlayWindow(self.root, provider, capture_mode=True)
            self.addCleanup(w.close)
            p = SidePanel(w)
            self.addCleanup(p.close)
            tick = w.recog_timer.timeout.emit
            self.assertFalse(w.isVisible())
            provider.assert_not_called()
            handles.append(123)
            tick()
            self.assertFalse(w.isVisible())
            from recog_bridge import RecogSnapshot
            provider.return_value = object()
            w.bridge = Mock()
            w.bridge.poll.return_value = (RecogSnapshot(playmode="DP"), False)
            tick()
            self.assertTrue(w.isVisible())
            top.assert_called_once()
            user.GetForegroundWindow.return_value = 456
            tick()
            self.assertTrue(w.isVisible())
            user.GetForegroundWindow.assert_not_called()
            self.assertEqual(top.call_count, 2)
            user.IsIconic.return_value = 1
            tick()
            self.assertFalse(w.isVisible())
            self.assertIn("最小化", p.status.text())
            user.IsIconic.return_value = 0
            windows.get_filename.return_value = "other.exe"
            tick()
            self.assertFalse(w.isVisible())
            self.assertEqual(provider.call_count, 3)
            windows.get_filename.return_value = "bm2dx.exe"
            tick()
            self.assertTrue(w.isVisible())
            w.toggle_visibility()
            tick()
            self.assertFalse(w.isVisible())
            handles.clear()
            tick()
            handles.append(123)
            tick()
            self.assertFalse(w.isVisible())
            w.toggle_visibility()
            self.assertTrue(w.isVisible())

    @patch("overlay_app.game_window_visible", return_value=False)
    def test_preview(self, active):
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.show()
        w.recog_timer.timeout.emit()
        self.assertTrue(w.isVisible())
        active.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
