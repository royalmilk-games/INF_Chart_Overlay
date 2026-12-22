import time
import numpy as np

DEFAULT_SENDER = "Spout_OBS_Filter"


class SpoutCapture:
    def __init__(self, sender=DEFAULT_SENDER):
        self.sender = sender
        self.receiver = None
        self.retry = 0
        self.waiting = f"Spout: 送信待ち ({sender})"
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
        try:
            if self.receiver is None:
                from SpoutGL import SpoutReceiver
                from OpenGL.GL import GL_RGBA
                self.format = int(GL_RGBA)
                self.receiver = SpoutReceiver()
                if not self.receiver.createOpenGL():
                    return self._pause("OpenGL")
                self.receiver.setReceiverName(self.sender)
            r = self.receiver
            ok = r.receiveImage(self.buffer, self.format, False, 0)
            changed = r.isUpdated()
            if not ok and not changed:
                return self._pause()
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
            return self._pause(type(exc).__name__)

    def __call__(self):
        return self.read()[0]
