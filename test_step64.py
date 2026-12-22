import json
import subprocess
import unittest
from unittest.mock import Mock, patch

import numpy as np
import obs_server
import select_recognizer as sr
from recog_bridge import RecogSnapshot, SpRecognitionBridge


class Step64(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((1080, 1920, 3), np.uint8)

    def test_no_level(self):
        with patch.object(sr, "playmode", return_value="SP"),              patch.object(sr, "read_badge", return_value=dict(level=None, difficulty="ANOTHER")),              patch.object(sr, "title_ink", return_value=np.ones((20, 400), bool)),              patch.object(sr, "windows_ocr") as run:
            self.assertEqual(sr.recognize_select_image(self.frame)["method"], "no_level")
            run.assert_not_called()

    @patch("recog_bridge.monotonic")
    def test_retry(self, clock):
        bridge = SpRecognitionBridge()
        bridge.poll = Mock(return_value=(RecogSnapshot("SP", "ANOTHER", 12, None, True), False))
        mask = np.ones((20, 400), bool)
        with patch.object(sr, "title_ink", side_effect=lambda _: mask.copy()):
            for t, count in [(0, 1), (.49, 1), (.5, 2), (.6, 2)]:
                clock.return_value = t
                bridge.poll_changed(self.frame)
                self.assertEqual(bridge.poll.call_count, count)
            mask[:, :250] = False
            bridge.poll_changed(self.frame)
            self.assertEqual(bridge.poll.call_count, 3)

    def test_batch(self):
        with patch.object(subprocess, "check_output", return_value=b'{"ja":"A","en-US":"B"}') as run:
            self.assertEqual(sr.windows_ocr(self.frame[:32, :100, 0]), {"ja":"A","en-US":"B"})
            run.assert_called_once()
            script = run.call_args.args[0][-1]
            self.assertLess(script.index("GetSoftwareBitmapAsync"), script.index("foreach ($tag in 'ja','en-US')"))

    def test_obs(self):
        page = obs_server.PAGE.decode()
        poll = page[page.index("let pending="):page.index("poll();setInterval")]
        subprocess.run(["node", "-e", """
const assert=require("assert"), events={}, draws=[];
const document={addEventListener:(k,f)=>events[k]=f}, window=document;
const ctx={canvas:document,clearRect(){}}, draw=s=>draws.push(s.x);
let x=1, ok=true;
const fetch=async()=>({ok,json:async()=>({x})});
""" + poll + """
(async()=>{
 await poll();await poll();x++;await poll();
 ok=false;await poll();ok=true;await poll();
 events.visibilitychange();await poll();await poll();
 events.contextrestored();await poll();
 assert.deepStrictEqual(draws,[1,2,2,2,2]);
})();
"""], check=True)
        self.assertIn("setInterval(poll,200)", page)
