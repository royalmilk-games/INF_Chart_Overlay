import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import Mock, patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from overlay_app import QApplication, ChartOverlayWindow, SidePanel
from recog_bridge import RecogSnapshot
from textage_auto_fetcher import TextageAutoFetcher

ROOT = Path(__file__).resolve().parent


class AutoFetch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.raw = (ROOT / "a_amuro.html").read_bytes()

    def setUp(self):
        guard = patch("urllib.request.build_opener", side_effect=AssertionError("No network"))
        self.network = guard.start()
        self.addCleanup(guard.stop)
        self.addCleanup(self.network.assert_not_called)
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.data = self.root / "data"
        self.data.mkdir()
        self.cache = self.data / "textage_cache/a_amuro.html"
        self.db = self.data / "song_db.json"
        self.db.write_text('{"other": {"keep": 1}}')
        index = json.loads((ROOT / "data/textage_index.json").read_text("utf8"))
        index["b"] = {"tag": "b", "version_dir": "7"}
        (self.data / "textage_index.json").write_text(json.dumps(index))
        self.fetch = Mock(return_value=self.raw)
        self.callback = Mock()
        self.now = 0
        self.engine = TextageAutoFetcher(self.root, self.callback, fetch_fn=self.fetch,
                                         clock=lambda: self.now)

    def tick(self, now, name="A", enabled=True):
        self.now = now
        self.engine.request(name, "ANOTHER", enabled=enabled)

    def wait(self):
        self.engine.worker.join(3)
        self.assertFalse(self.engine.worker.is_alive())

    def test_off_and_switch(self):
        self.tick(0, enabled=False)
        self.tick(2, enabled=False)
        self.wait()
        self.tick(3)
        self.tick(4.99, "B")
        self.tick(5, "B")
        self.wait()
        self.fetch.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_import_and_hit(self):
        self.tick(0)
        self.wait()
        self.tick(0.599)
        self.fetch.assert_not_called()
        self.tick(0.6)
        self.wait()
        self.assertEqual(self.cache.read_bytes(), self.raw)
        db = json.loads(self.db.read_text("utf8"))
        self.assertEqual(db["other"], {"keep": 1})
        self.assertEqual(set(db["A"]["SP"]), {"ANOTHER", "HYPER", "NORMAL"})
        self.callback.assert_called_once_with("A")
        self.engine = TextageAutoFetcher(self.root, self.callback, fetch_fn=self.fetch,
                                         clock=lambda: self.now)
        self.cache.unlink()
        self.tick(6)
        self.tick(8)
        self.wait()
        self.fetch.assert_called_once_with("https://textage.cc/score/7/a_amuro.html")
        self.callback.assert_called_once()

    def test_normalized_hit(self):
        self.db.write_text('{"A":{"SP":{"ANOTHER":{"density":[1]}}}}')
        self.tick(0, " ａ ")
        self.tick(2, " ａ ")
        self.wait()
        self.fetch.assert_not_called()
        self.assertFalse(self.engine.failed)

    def test_local(self):
        self.cache.parent.mkdir()
        self.cache.write_bytes(self.raw)
        self.tick(0, " Ａ ")
        self.wait()
        self.fetch.assert_not_called()
        self.callback.assert_called_once()
        self.assertEqual(json.loads(self.db.read_text("utf8"))[" Ａ "]["SP"]["NORMAL"]["total_notes"], 666)

    def test_failed_html_preserves_bytes_and_db(self):
        before = self.db.read_bytes()
        raw = "<html>解析不可</html>".encode("cp932")
        self.fetch.return_value = raw
        self.tick(0)
        self.tick(2)
        self.wait()
        self.assertEqual((self.cache.parent / "failed_a_amuro.html").read_bytes(), raw)
        self.assertFalse(self.cache.exists())
        self.assertEqual(self.db.read_bytes(), before)
        self.assertIn("HTML解析", self.engine.status)
        self.callback.assert_not_called()

    def test_failure(self):
        self.fetch.side_effect = TimeoutError()
        self.tick(0)
        self.tick(2)
        self.wait()
        self.tick(20, "ａ")
        self.tick(25, "ａ")
        self.fetch.assert_called_once()
        self.assertEqual(self.engine.failed["a"], "TimeoutError")
        self.callback.assert_not_called()

    def test_serial_and_cooldown(self):
        started, release = Event(), Event()
        def slow(url):
            started.set()
            release.wait(3)
            return self.raw
        self.fetch.side_effect = slow
        self.tick(0)
        self.tick(2)
        self.assertTrue(started.wait(2))
        self.tick(2.1, "B")
        self.tick(2.8, "B")
        self.fetch.assert_called_once()
        release.set()
        self.wait()
        self.callback.assert_not_called()
        self.assertNotIn("A", json.loads(self.db.read_bytes()))
        self.tick(2.99, "B")
        self.wait()
        self.fetch.assert_called_once()
        self.tick(3, "B")
        self.wait()
        self.assertEqual(self.fetch.call_count, 2)
        self.assertIn("b", self.engine.failed)
        self.assertFalse((self.cache.parent / "b.html").exists())

    def test_latest_only_while_busy(self):
        started, release = Event(), Event()
        def slow(url):
            started.set()
            release.wait(3)
            return self.raw
        self.fetch.side_effect = slow
        self.tick(0)
        self.wait()
        self.tick(1)
        self.assertTrue(started.wait(2))
        worker = self.engine.worker
        self.tick(1.1, "B")
        self.tick(1.8, "B")
        self.tick(1.9, "A")
        self.now = 3
        release.set()
        self.wait()
        self.assertIs(self.engine.worker, worker)
        self.assertEqual(self.fetch.call_count, 2)
        self.assertTrue(all(c.args[0].endswith("/a_amuro.html") for c in self.fetch.call_args_list))
        self.callback.assert_called_once_with("A")

    def test_latest_starts_when_slow_request_returns(self):
        started, release = Event(), Event()

        def fetch(url):
            if url.endswith("/a_amuro.html"):
                started.set()
                release.wait(3)
                return self.raw
            return self.raw.replace(b'title="A";', b'title="B";')

        self.fetch.side_effect = fetch
        self.tick(0)
        self.wait()
        self.tick(1)
        self.assertTrue(started.wait(2))
        self.tick(1.1, "B")
        self.tick(2.2, "B")
        self.fetch.assert_called_once()
        release.set()
        self.wait()
        self.callback.assert_called_once_with("B")
        self.assertEqual(self.fetch.call_count, 2)
        self.assertFalse(self.cache.exists())
        self.assertEqual(set(json.loads(self.db.read_bytes())), {"other", "B"})

    def test_cancel_during_fetch(self):
        def cancel(url):
            self.engine.cancel()
            return self.raw
        self.fetch.side_effect = cancel
        self.tick(0)
        self.wait()
        self.tick(1)
        self.wait()
        self.callback.assert_not_called()
        self.assertFalse(self.cache.exists())
        self.assertEqual(set(json.loads(self.db.read_bytes())), {"other"})
        self.assertEqual(self.engine.status, "待機中")

    def test_stale_signal_and_hide_delay(self):
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.recog_timer.stop()
        w._show_song(RecogSnapshot("SP", "ANOTHER", 12, "B", True))
        with patch.object(w, "_refresh_db") as refresh:
            w._reload_chart("A")
            refresh.assert_not_called()
        self.assertEqual(w.chart.songname, "B")
        w.show()
        w._select_active = True
        w._select_lost = 10
        with patch("overlay_app.game_window_visible", return_value=True), \
                patch("overlay_app.monotonic", side_effect=[10.39, 10.46]):
            w._check_window()
            self.assertTrue(w.isVisible())
            w._check_window()
            self.assertFalse(w.isVisible())

    def test_same_request_and_countdown(self):
        from overlay_app import countdown_text
        self.assertEqual(countdown_text(None), "")
        self.assertEqual(countdown_text(-0.1), "0.0sec")
        self.assertEqual(countdown_text(2.91), "2.9sec")
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.recog_timer.stop()
        w.fetcher = self.engine
        w.fetch_enabled = True
        w.bridge.poll = Mock(return_value=(RecogSnapshot("SP", "ANOTHER", 12, "A", True), True))
        self.engine.on_complete = w.fetched.emit
        self.engine.debounce = 0.6
        w._refresh_song()
        self.wait()
        target = self.engine.pending
        w._sync_fetch_display()
        self.assertEqual(w.countdown.text(), "0.6sec")
        self.assertFalse(w.wait_title.isHidden())
        started, release = Event(), Event()
        self.addCleanup(release.set)
        def slow(url):
            started.set()
            release.wait(3)
            return self.raw
        self.fetch.side_effect = slow
        self.now = 0.7
        w._busy = True
        w._request_chart()
        self.assertTrue(started.wait(2))
        w._busy = False
        w._refresh_song()
        self.assertIs(target, self.engine.pending)
        self.assertEqual(self.engine.display_state()[1], 5.0)
        self.assertEqual(w.countdown.text(), "")
        self.now += 1
        w._sync_fetch_display()
        self.assertEqual(w.countdown.text(), "")
        self.assertIs(w.title_stack.currentWidget(), w.wait_title)
        release.set()
        self.wait()
        self.app.processEvents()
        self.fetch.assert_called_once()
        self.assertEqual(w.countdown.text(), "")
        self.assertTrue(w.chart.density)

    def test_deadline_late_reply(self):
        release, returned = Event(), Event()
        self.addCleanup(release.set)
        def stalled(url):
            release.wait(3)
            returned.set()
            return self.raw
        self.fetch.side_effect = stalled
        self.engine.timeout = 0.08
        self.tick(0)
        self.wait()
        self.tick(1)
        self.wait()
        self.assertIn("TimeoutError", self.engine.status)
        self.assertFalse(self.engine._running)
        self.assertIsNone(self.engine.display_state()[1])
        release.set()
        self.assertTrue(returned.wait(2))
        self.callback.assert_not_called()
        self.assertFalse(self.cache.exists())

    def test_cooldown_and_cancel(self):
        self.engine.next_fetch = 2.9
        self.tick(0)
        self.wait()
        status, remaining = self.engine.display_state()
        self.assertIn("クールダウン", status)
        self.assertAlmostEqual(remaining, 2.9)
        self.tick(2.8)
        self.assertAlmostEqual(self.engine.display_state()[1], 0.1)
        self.fetch.assert_not_called()
        self.engine.cancel()
        self.assertEqual(self.engine.display_state(), ("待機中", None))
        self.assertFalse(self.engine._running)

    def test_discard_to_done(self):
        self.engine.done.add(("b", "ANOTHER"))
        def switch(url):
            self.tick(1.1, "B")
            return self.raw
        self.fetch.side_effect = switch
        self.tick(0)
        self.wait()
        self.tick(1)
        self.wait()
        self.assertEqual(self.engine.display_state(), ("取得完了: B", None))
        self.assertFalse(self.engine._running)
        self.callback.assert_not_called()

    def test_http_error_without_new_frame(self):
        from urllib.error import HTTPError
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.recog_timer.stop()
        w.fetcher = self.engine
        w.fetch_enabled = True
        panel = SidePanel(w)
        self.addCleanup(panel.close)
        self.fetch.side_effect = HTTPError("mock", 503, "", {}, None)
        self.tick(0)
        self.wait()
        self.tick(1)
        self.wait()
        w.fetch_display.timeout.emit()
        self.assertIn("HTTP 503", panel.fetch_status.text())
        self.assertEqual(w.countdown.text(), "")

    def test_status(self):
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.recog_timer.stop()
        w.fetcher = self.engine
        panel = SidePanel(w)
        self.addCleanup(panel.close)
        panel.auto_fetch.click()
        for i, (song, error) in enumerate([("NotIndexedTest", "インデックス未登録"),
                                          ("A", "HTTP取得 / TimeoutError"),
                                          ("B", "HTML解析")]):
            self.fetch.side_effect = TimeoutError() if song == "A" else None
            self.fetch.return_value = b"<html>invalid</html>"
            w.bridge.poll = Mock(return_value=(RecogSnapshot("SP", "ANOTHER", 12, song, True), True))
            self.now = 10 * i
            w._refresh_song()
            self.now += 2
            w._refresh_song()
            self.wait()
            w._refresh_song()
            self.assertIn(error, panel.fetch_status.text())
            self.assertIn(song, panel.fetch_status.text())

    def test_ui(self):
        w = ChartOverlayWindow(self.root)
        self.addCleanup(w.close)
        w.recog_timer.stop()
        panel = SidePanel(w)
        self.addCleanup(panel.close)
        w.fetcher = self.engine
        self.engine.on_complete = w.fetched.emit
        self.assertFalse(panel.auto_fetch.isChecked())
        panel.auto_fetch.click()
        config = self.root / "config.json"
        self.assertTrue(json.loads(config.read_text("utf8"))["auto_fetch"]["textage_enabled"])
        st = RecogSnapshot("SP", "ANOTHER", 12, "A", True)
        w.frame_provider = Mock(return_value=object())
        w.bridge.poll = Mock(side_effect=[(st, True)] + [(st, False)] * 5)
        self.assertEqual(w.recog_timer.interval(), 500)
        for i in range(6):
            self.now = i * w.recog_timer.interval() / 1000
            w.recog_timer.timeout.emit()
            if i < 2:
                self.fetch.assert_not_called()
                self.assertIn("滞在待ち", panel.fetch_status.text())
            if i == 2:
                self.wait()
                self.fetch.assert_called_once()
                self.app.processEvents()
        self.assertEqual(w.bridge.poll.call_count, 6)
        self.fetch.assert_called_once()
        self.assertEqual(panel.fetch_status.text(), "取得完了: A")
        self.assertEqual(w.total_label.text(), "1260")
        self.assertEqual(sum(w.density_graph.values), 1260)
        self.assertEqual(w.source, "song_db")
        panel.auto_fetch.click()
        self.assertFalse(json.loads(config.read_text("utf8"))["auto_fetch"]["textage_enabled"])


if __name__ == "__main__":
    unittest.main()
