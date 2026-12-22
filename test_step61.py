import json
import socket
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from PyQt6.QtWidgets import QApplication
from overlay_app import ChartOverlayWindow, SidePanel, ObsSettingsDialog, ChartData
import obs_server as obs


def get(port, path, headers=None):
    conn = HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        conn.request("GET", path, headers=headers or {})
        response = conn.getresponse()
        return response.status, response.read()
    finally:
        conn.close()


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ObsTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cfg = self.root / "config.json"
        self.cfg.write_text('{"other":42}')
        self.w = ChartOverlayWindow(self.root)
        self.addCleanup(self.w.close)
        self.w.recog_timer.stop()
        self.panel = SidePanel(self.w)
        self.addCleanup(self.panel.close)

    def enable(self, port):
        d = ObsSettingsDialog(self.panel)
        d.obs_enabled.setChecked(True)
        d.obs_port.setValue(port)
        d.accept()
        return d

    def test_routes(self):
        server = obs.Server(0)
        self.addCleanup(server.close)
        self.assertEqual(server.http.server_address[0], "127.0.0.1")
        self.assertEqual(json.loads(get(server.port, "/state")[1])["mode"], "hidden")
        server.publish({"visible":True, "title":"日本語"})
        self.assertEqual(json.loads(get(server.port, "/state")[1])["title"], "日本語")
        code, page = get(server.port, "/overlay")
        self.assertEqual(code, 200)
        for snippet in (b"background:transparent", b"setInterval(poll,200)", b"Math.max(48", b"SELECTING...", b"scratch_density"):
            self.assertIn(snippet, page)
        self.assertEqual(get(server.port, "/config.json")[0], 404)
        self.assertEqual(get(server.port, "/state", {"Host":"other.invalid"})[0], 403)

    def test_cancel(self):
        d = ObsSettingsDialog(self.panel)
        self.assertTrue(d.obs_url.isReadOnly())
        self.assertEqual(d.obs_url.text(), "http://127.0.0.1:18765/overlay")
        self.assertEqual((d.obs_port.minimum(), d.obs_port.maximum()), (1024,65535))
        d.obs_enabled.click()
        d.obs_port.setValue(18888)
        self.assertEqual(d.obs_url.text(), obs.url(18888))
        d.reject()
        self.assertIsNone(self.w.obs_server)
        self.assertEqual(json.loads(self.cfg.read_bytes()), {"other":42})

    def test_restart_collision_disable(self):
        p = free_port()
        self.enable(p)
        old = self.w.obs_server
        self.assertEqual(old.port, p)
        self.assertEqual(json.loads(self.cfg.read_bytes())["obs"], {"enabled":True,"port":p,"preview_mode":False,"display_mode":"select"})
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            d = self.enable(sock.getsockname()[1])
            self.assertFalse(d.error.isHidden())
            self.assertIs(self.w.obs_server, old)
            self.assertEqual(json.loads(self.cfg.read_bytes())["obs"]["port"], p)
        q = free_port()
        self.enable(q)
        self.assertFalse(old.thread.is_alive())
        self.assertEqual(get(q, "/state")[0], 200)
        d = ObsSettingsDialog(self.panel)
        d.obs_enabled.setChecked(False)
        d.accept()
        self.assertIsNone(self.w.obs_server)
        self.assertFalse(json.loads(self.cfg.read_bytes())["obs"]["enabled"])
        with self.assertRaises(OSError):
            get(q, "/state")

    def test_save_error_stops_candidate(self):
        port = free_port()
        with patch("overlay_app.save_settings", side_effect=OSError):
            d = self.enable(port)
        self.assertFalse(d.error.isHidden())
        self.assertIsNone(self.w.obs_server)
        with self.assertRaises(OSError):
            get(port, "/state")

    def test_render_state(self):
        w = self.w
        w.show()
        w.chart = ChartData("試験", difficulty="ANOTHER", level=12, bpm="120-180",
            density=[10,55], scratch_density=[1,2], bpm_series=[120,180],
            lane_counts=dict.fromkeys(["scratch"]+["k%d"%i for i in range(1,8)], 7),
            cpi={"easy":10.5}, total_notes=65)
        w._refresh_panel()
        w.lane_graph.set_play_side("2P")
        port = free_port()
        self.enable(port)
        def state():
            w._publish_obs()
            return json.loads(get(port,"/state")[1])
        s = state()
        self.assertEqual((s["title"],s["mode"],s["play_side"]), ("試験","normal","2P"))
        self.assertEqual(s["density"], [10,55])
        self.assertEqual(s["scratch_density"], [1,2])
        self.assertEqual(s["bpm_series"], [120,180])
        self.assertEqual(s["cpi"]["easy"], 10.5)
        w._show_selecting()
        self.assertEqual(state()["mode"],"selecting")
        w.selecting = False
        w.fetch_enabled = True
        for status, remaining, expected in [("待機中（滞在待ち）", .6, "0.6sec"), ("取得中: A",5.0,"")]:
            with patch.object(w.fetcher, "display_state", return_value=(status,remaining)):
                w._sync_fetch_display()
                self.assertEqual(state()["countdown_text"],expected)
        w.manual_hidden = True
        self.assertFalse(state()["visible"])
        w.manual_hidden = False
        w._auto_hidden = True
        self.assertEqual(state()["mode"],"hidden")
        w._auto_hidden = False
        w.capture_mode = True
        w._select_active = False
        self.assertFalse(state()["visible"])
        server = w.obs_server
        w.close()
        self.assertFalse(server.thread.is_alive())

    def test_card_and_notes(self):
        self.enable(port := free_port())
        html = get(port, "/overlay")[1].decode()
        for item in ("background:transparent", "rgba(16, 18, 26, 225)",
                     "rgba(90, 180, 255, 190)", "border_radius_px??10",
                     "ctx.roundRect", "ctx.fillRect(482,13,1,224)", "s.footer",
                     'text("TOTAL NOTES",60,96', "text(s.total_notes??", "const left=116"):
            self.assertIn(item, html)
        self.assertLess(html.index('if(!s.visible'), html.index('box(.5,.5,719,249'))
        self.assertEqual(html.count("s.total_notes"), 1)

    def test_preview_minimized(self):
        w = self.w
        port = free_port()
        self.enable(port)
        w.hide()
        w._auto_hidden = True
        def state():
            w._publish_obs()
            return json.loads(get(port, "/state")[1])
        self.assertFalse(state()["visible"])
        d = ObsSettingsDialog(self.panel)
        self.assertFalse(d.obs_preview.isChecked())
        d.obs_preview.click()
        d.reject()
        self.assertFalse(state()["visible"])
        d = ObsSettingsDialog(self.panel)
        d.obs_preview.click()
        d.accept()
        self.assertTrue(json.loads(self.cfg.read_bytes())["obs"]["preview_mode"])
        s = state()
        self.assertTrue(s["visible"])
        self.assertFalse(w.isVisible())
        self.assertIn("SAMPLE",s["title"])
        self.assertEqual(sum(s["density"]),s["total_notes"])
        self.assertEqual(sum(s["lane_counts"].values()),s["total_notes"])
        self.assertEqual(len(s["cpi"]),5)
        self.assertEqual(s["theme"]["bg_rgba"],w.theme["bg_rgba"])
        w.chart = ChartData("Last song", level=12, difficulty="ANOTHER",
                            density=[9,8], total_notes=17, cpi={"hard":1440})
        w._refresh_panel()
        w._show_selecting()
        w.manual_hidden = True
        s = state()
        self.assertEqual((s["title"],s["density"],s["mode"]),("Last song",[9,8],"normal"))
        self.assertEqual(s["countdown_text"],"")
        self.assertTrue(s["visible"])
        self.assertFalse(w.isVisible())
        d = ObsSettingsDialog(self.panel)
        d.obs_preview.click()
        d.accept()
        self.assertFalse(state()["visible"])
        self.assertEqual(state()["mode"],"hidden")

    def test_display_settings(self):
        self.assertEqual(obs.display_mode({}), "select")
        self.assertEqual(obs.display_mode({"obs":{"display_mode":[]}}), "select")
        port = free_port()
        self.enable(port)
        w = self.w
        w.show()
        d = ObsSettingsDialog(self.panel)
        box = d.obs_display
        self.assertEqual([box.itemText(i) for i in range(3)],
                         ["選曲画面中のみ", "プレイ画面中のみ", "選曲＋プレイ画面"])
        self.assertEqual(box.currentData(), "select")
        box.setCurrentIndex(1)
        d.reject()
        self.assertEqual(json.loads(self.cfg.read_bytes())["obs"]["display_mode"], "select")
        server = w.obs_server
        for mode in ("play","both","select"):
            d = ObsSettingsDialog(self.panel)
            d.obs_display.setCurrentIndex(d.obs_display.findData(mode))
            d.accept()
            self.assertIs(w.obs_server, server)
            state = json.loads(get(port,"/state")[1])
            self.assertEqual(state["visible"], mode != "play")
            self.assertEqual(state["display_mode"], mode)
            self.assertEqual(json.loads(self.cfg.read_bytes())["obs"]["display_mode"], mode)
            self.assertEqual(ObsSettingsDialog(self.panel).obs_display.currentData(), mode)

    @patch("overlay_app.game_window_visible", return_value=True)
    @patch("overlay_app.monotonic")
    def test_display_transitions(self, clock, active):
        from recog_bridge import RecogSnapshot
        from unittest.mock import Mock
        clock.return_value = 0
        port = free_port()
        self.enable(port)
        w = self.w
        w.capture_mode = True
        w.frame_provider = lambda: None
        song = RecogSnapshot("SP", "ANOTHER", 12, "Confirmed", True)
        lanes = dict.fromkeys(["scratch"]+["k%d"%i for i in range(1,8)], 5)
        w.resolver.resolve = Mock(return_value=ChartData(
            "Confirmed", difficulty="ANOTHER", level=12, total_notes=40, lane_counts=lanes,
            density=[15,25], scratch_density=[2,3], bpm_series=[150,180], cpi={"easy":1450}))
        def read():
            w._publish_obs()
            return json.loads(get(port, "/state")[1])
        def observe(st):
            w._apply_observation((st,True) if st is not None else None,"")
        def modes(expected):
            for mode in ("select", "play", "both"):
                w.cfg["obs"]["display_mode"] = mode
                self.assertEqual(read()["visible"], mode in expected, mode)
        observe(RecogSnapshot())
        clock.return_value = 1
        modes(())
        observe(song)
        modes(("select","both"))
        self.assertTrue(w.isVisible())
        observe(RecogSnapshot())
        clock.return_value = 1.2
        modes(("select","both"))
        clock.return_value = 1.5
        w._check_window()
        self.assertFalse(w.isVisible())
        modes(("play","both"))
        w._show_selecting()
        s = read()
        self.assertEqual((s["title"],s["mode"],s["countdown_text"]),("Confirmed","normal",""))
        self.assertEqual(s["density"],[15,25])
        self.assertEqual(s["lane_counts"],lanes)
        self.assertEqual(s["cpi"],{"easy":1450})
        active.return_value = False
        w._check_window()
        modes(())
        w.cfg["obs"]["preview_mode"] = True
        modes(("select","play","both"))
        self.assertFalse(w.isVisible())
        w.cfg["obs"]["preview_mode"] = False
        active.return_value = True
        w.sync_visibility()
        observe(song)
        modes(("select","both"))
        self.assertTrue(w.isVisible())
        observe(None)
        clock.return_value = 2.5
        modes(())
        observe(RecogSnapshot(error="capture"))
        modes(())
        observe(song)
        active.return_value = False
        w._check_window()
        self.assertFalse(w.isVisible())
        modes(())
