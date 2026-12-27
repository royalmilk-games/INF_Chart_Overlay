import time
import numpy as np
from pathlib import Path
import bug_logger


def capture_error(exc, stage):
    bug_logger.record("recognition" if "認識" in stage else "capture", exc)
    if not isinstance(exc, FileNotFoundError):
        return type(exc).__name__
    tb = exc.__traceback__
    # Prefer our call site over pathlib, PIL or a native binding's wrapper.
    current = tb
    while current:
        if current.tb_frame.f_globals.get("__name__") in {
                "spout_capture", "recog_bridge", "select_recognizer", "overlay_app", "ocr_worker"}:
            tb = current
        current = current.tb_next
    origin = f"{Path(tb.tb_frame.f_code.co_filename).name}:{tb.tb_lineno}" if tb else ""
    filename = Path(str(exc.filename)).name if exc.filename else ""
    detail = " / ".join(s for s in (stage, filename, origin) if s)
    detail = " ".join(detail.split())[:180]
    return f"ファイルが見つかりません（{detail}）"


DEFAULT_SENDER = "Spout_OBS_Filter"


class SpoutCapture:
    def __init__(self, sender=DEFAULT_SENDER):
        self.sender = sender
        self.receiver = None
        self.retry = 0
        self.waiting = "Spout: 送信待ち。OBSのSpout Filterと送信名を確認\n基本設定でBitBltに切替可能"
        self.status = self.waiting
        self.buffer = None

    def close(self):
        r, self.receiver = self.receiver, None
        self.buffer = None
        if r is not None:
            for method in ("releaseReceiver", "closeOpenGL"):
                try:
                    getattr(r, method)()
                except Exception:
                    pass

    def _pause(self, error=None):
        self.close()
        self.retry = time.monotonic() + 1
        self.status = f"Spout: エラー ({error})" if error else self.waiting
        return None, self.status

    def read(self):
        if time.monotonic() < self.retry:
            return None, self.status
        stage = "SpoutGL 読込"
        try:
            if self.receiver is None:
                from SpoutGL import SpoutReceiver
                stage = "OpenGL 読込"
                from OpenGL.GL import GL_RGBA
                self.format = int(GL_RGBA)
                stage = "SpoutReceiver 初期化"
                self.receiver = SpoutReceiver()
                stage = "createOpenGL"
                if not self.receiver.createOpenGL():
                    return self._pause("OpenGL")
                stage = "setReceiverName"
                self.receiver.setReceiverName(self.sender)
            r = self.receiver
            stage = "receiveImage"
            ok = r.receiveImage(self.buffer, self.format, False, 0)
            stage = "isUpdated"
            changed = r.isUpdated()
            if not ok and not changed:
                return self._pause()
            stage = "送信サイズ取得"
            w, h = r.getSenderWidth(), r.getSenderHeight()
            if not w or not h:
                return self._pause()
            if (w, h) != (1920, 1080):
                return self._pause(f"{w}x{h}")
            if changed or self.buffer is None:
                self.buffer = bytearray(w*h*4)
                self.status = self.waiting
                return None, self.status
            rgba = np.frombuffer(self.buffer, np.uint8).reshape(h, w, 4)
            self.status = "Spout: 受信中"
            return rgba[:, :, :3].copy(), self.status
        except Exception as exc:
            detail = capture_error(exc, stage)
            if (isinstance(exc, FileNotFoundError) and not exc.filename
                    and stage in ("setReceiverName", "receiveImage", "isUpdated", "送信サイズ取得")):
                return self._pause()
            return self._pause(detail)

    def __call__(self):
        return self.read()[0]
