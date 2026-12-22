"""Offline bridge regression tests. No live frame provider."""
import sys
from pathlib import Path
from unittest.mock import patch

import numpy as np
from PIL import Image

from recog_bridge import RecogSnapshot, SpRecognitionBridge

ROOT = Path(__file__).resolve().parent
TARGET = "select_recognizer.recognize_select_image"


def image(key):
    stem = "iidx_infinitas_20261220" + key if key.isdigit() else key
    with Image.open(ROOT / (stem + ".png")) as source:
        return np.array(source.convert("RGB"))


def main():
    bridge = SpRecognitionBridge(project_root=ROOT, infnotebook_dir="infnotebook")
    a = image("debug_select_1080p")
    expected = RecogSnapshot("SP", "ANOTHER", 12, "A", True)
    assert bridge.poll(a) == (expected, True)
    print("PASS initial A")
    assert bridge.poll(a) == (expected, False)
    print("PASS duplicate A")
    prior, changed = bridge.poll(image("232645426"))
    assert changed and prior == RecogSnapshot("SP", "ANOTHER", 9, "リメンバーリメンバー", True)
    assert bridge.last_valid_sp is prior
    print("PASS new SP", prior.songname)

    def held(frame):
        observation, updated = bridge.poll(frame)
        assert updated is False and bridge.last_valid_sp is prior
        return observation

    assert held(image("234942022")) == RecogSnapshot(playmode="DP")
    print("PASS DP held")
    st = held(image("234515668"))
    assert st.is_sp and st.songname is None and st.error is None
    print("PASS Hitch Hiker2 held")
    assert held(np.zeros_like(a)) == RecogSnapshot()
    print("PASS unknown held")

    with patch(TARGET) as recognize:
        for label, bad in [("720p", a[:720, :1280]), ("None", None),
                           ("2D", a[:, :, 0]), ("RGBA", np.zeros((1080, 1920, 4), np.uint8)),
                           ("dtype", a.astype(np.float32))]:
            assert held(bad).error == "invalid_frame_shape"
            print("PASS", label)
        recognize.assert_not_called()
        recognize.side_effect = RuntimeError("simulated")
        assert held(a).error == "select_recognizer: RuntimeError"
        print("PASS exception held")
        recognize.side_effect = None
        result = dict(playmode="SP", is_sp=True, songname=None, method="ocr_error",
                      difficulty="ANOTHER", level=9)
        recognize.return_value = result
        assert held(a).error == "ocr_error"
        print("PASS OCR error held")
        result.update(songname=prior.songname, method="ocr_fuzzy")
        assert held(a) == prior and not bridge.errors
        result["level"] = 10
        assert bridge.poll(a)[1] is True
        result["difficulty"] = "HYPER"
        assert bridge.poll(a)[1] is True
        print("PASS recovery and same-song level/difficulty changes")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
