"""Manual Windows probe. Captures only a foreground 1080p bm2dx client."""
import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import time

import numpy as np
from PIL import Image, ImageGrab


def bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


user, gdi, kernel = c.windll.user32, c.windll.gdi32, c.windll.kernel32
H, I, P = w.HANDLE, c.c_int, c.c_void_p
foreground = bind(user, "GetForegroundWindow", H)
get_pid = bind(user, "GetWindowThreadProcessId", w.DWORD, H, P)
open_process = bind(kernel, "OpenProcess", H, w.DWORD, w.BOOL, w.DWORD)
query_name = bind(kernel, "QueryFullProcessImageNameW", w.BOOL, H, w.DWORD, w.LPWSTR, P)
close = bind(kernel, "CloseHandle", w.BOOL, H)
client_rect = bind(user, "GetClientRect", w.BOOL, H, P)
to_screen = bind(user, "ClientToScreen", w.BOOL, H, P)
get_dc = bind(user, "GetDC", H, H)
release = bind(user, "ReleaseDC", I, H, H)
memory_dc = bind(gdi, "CreateCompatibleDC", H, H)
bitmap = bind(gdi, "CreateCompatibleBitmap", H, H, I, I)
select = bind(gdi, "SelectObject", H, H, H)
blit = bind(gdi, "BitBlt", w.BOOL, H, I, I, I, I, H, I, I, w.DWORD)
read_bits = bind(gdi, "GetDIBits", I, H, H, w.UINT, w.UINT, P, P, w.UINT)
delete_object = bind(gdi, "DeleteObject", w.BOOL, H)
delete_dc = bind(gdi, "DeleteDC", w.BOOL, H)
WIDTH, HEIGHT = 1920, 1080


def game_window():
    hwnd = foreground()
    pid = w.DWORD()
    if not hwnd or not get_pid(hwnd, c.byref(pid)):
        return None
    process = open_process(0x1000, False, pid.value)
    if not process:
        return None
    try:
        path = c.create_unicode_buffer(32768)
        size = w.DWORD(len(path))
        if query_name(process, 0, path, c.byref(size)):
            if Path(path.value).name.lower() == "bm2dx.exe":
                return hwnd
    finally:
        close(process)
    return None


def bounds(hwnd):
    rect, origin = w.RECT(), w.POINT()
    if game_window() != hwnd or not client_rect(hwnd, c.byref(rect)):
        raise SystemExit("Stopped: foreground game unavailable")
    if (rect.right, rect.bottom) != (WIDTH, HEIGHT):
        raise SystemExit(f"Expected 1920x1080, got {rect.right}x{rect.bottom}")
    if not to_screen(hwnd, c.byref(origin)):
        raise SystemExit("ClientToScreen failed")
    return origin.x, origin.y, origin.x + WIDTH, origin.y + HEIGHT


def bitblt(box):
    screen = get_dc(None)
    if not screen:
        raise OSError("GetDC failed")
    dc = bmp = None
    try:
        dc = memory_dc(screen)
        bmp = bitmap(screen, WIDTH, HEIGHT)
        if not dc or not bmp:
            raise OSError("GDI allocation failed")
        old = select(dc, bmp)
        if not old:
            raise OSError("SelectObject failed")
        try:
            if not blit(dc, 0, 0, WIDTH, HEIGHT, screen, *box[:2], 0x00CC0020):
                raise OSError("BitBlt failed")
        finally:
            select(dc, old)
        # BITMAPINFOHEADER: top-down, one plane, 32-bit uncompressed BGRA.
        info = (c.c_int32 * 11)(40, WIDTH, -HEIGHT, (32 << 16) | 1)
        pixels = np.empty((HEIGHT, WIDTH, 4), dtype=np.uint8)
        if read_bits(dc, bmp, 0, HEIGHT, pixels.ctypes.data, info, 0) != HEIGHT:
            raise OSError("GetDIBits failed")
        return pixels[:, :, 2::-1]
    finally:
        if dc:
            delete_dc(dc)
        if bmp:
            delete_object(bmp)
        release(None, screen)


def main():
    dpi = bind(user, "SetThreadDpiAwarenessContext", H, H)
    if not dpi(-4):
        raise SystemExit("Cannot enable physical pixel coordinates")
    print("Bring bm2dx.exe to the foreground within 20 seconds.", flush=True)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        hwnd = game_window()
        if hwnd:
            break
        time.sleep(0.1)
    else:
        raise SystemExit("timeout: bm2dx.exe not in foreground")
    time.sleep(2.5)
    box = bounds(hwnd)
    frames = {}
    # Acquire back-to-back before computing statistics or encoding PNGs.
    for name, grab in (
        ("bitblt", bitblt),
        ("imagegrab", lambda b: ImageGrab.grab(bbox=b, all_screens=True)),
    ):
        if bounds(hwnd) != box:
            raise SystemExit("Stopped: client moved")
        try:
            frames[name] = grab(box)
        except Exception as exc:
            print(f"{name}: capture failed: {exc}")
        if bounds(hwnd) != box:
            raise SystemExit("Stopped: client moved")

    for name, image in frames.items():
        rgb = np.asarray(image)
        mean = float(rgb.mean())
        print(f"{name}: shape={rgb.shape} mean={mean:.3f} max={rgb.max()}")
        if rgb.shape != (HEIGHT, WIDTH, 3) or rgb.dtype != np.uint8 or mean < 2.0:
            continue
        output = Path(__file__).with_name(f"debug_probe_{name}.png")
        try:
            with output.open("xb") as stream:
                Image.fromarray(rgb).save(stream, "PNG")
            print(f"saved: {output}")
        except FileExistsError:
            print(f"skipped: {output} already exists")
        except OSError as exc:
            print(f"{name}: save failed: {exc}")


if __name__ == "__main__":
    main()
