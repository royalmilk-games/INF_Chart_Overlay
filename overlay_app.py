from __future__ import annotations

from pathlib import Path
from app_paths import runtime_root
from time import monotonic
from copy import deepcopy
import json
import sys
import os
import bug_logger
from math import isfinite

from PyQt6.QtCore import QEvent, QPointF, QIODevice, QSaveFile, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QTextDocument, QColor, QFont, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (
    QApplication, QSizePolicy,
    QStyle, QStyleOptionSpinBox, QStyleOptionComboBox,
    QButtonGroup, QGridLayout, QGroupBox, QSpinBox, QComboBox, QMenuBar,
    QDialog, QDialogButtonBox, QMessageBox, QTextBrowser,
    QCheckBox,
    QFrame,
    QHBoxLayout, QStackedLayout, QLineEdit, QPushButton, QScrollArea,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from textage_auto_fetcher import TextageAutoFetcher, normalize as chart_key
from chart_resolver import ChartData, ChartResolver, CPI_KEYS
from recog_bridge import SpRecognitionBridge, CaptureWorker


from spout_capture import DEFAULT_SENDER, SpoutCapture, capture_error

import updater
import obs_server
import notes_radar
from threading import Thread

DEFAULT_CONFIG = {
    "bug_log_consent": False,
    "bug_log_prompt_shown": False,
    "auto_fetch": {"textage_enabled": True},
    "auto_sync_notes_radar": True,
    "notes_radar_sync_interval_days": 7,
    "auto_sync_official_music": True,
    "official_sync_interval_days": 7,
    "obs": obs_server.DEFAULTS.copy(),
    "update": updater.DEFAULTS.copy(),
    "control_panel": {"theme": "system", "always_on_top": False},
    "capture": {"mode": "spout", "spout_sender": DEFAULT_SENDER},
    "play_side": "1P",
    "app": {"name": "INF Chart Overlay", "mode": "SP", "infnotebook_dir": "infnotebook"},
    "overlay": {
        "visible": True,
        "click_through": True,
        "always_on_top": True,
        "no_activate": True,
        "opacity": 0.92,
        "position": {"x": 16, "y": 260, "width": 700, "height": 250},
    },
    "display": {
        "position": {"x": 16, "y": 260},
        "selected_items": ["clear_rate"],
        "auto_loop": {"enabled": False, "interval_sec": 5.0},
    },
}

DEFAULT_THEME = {
    "font_family": "Segoe UI",
    "bg_rgba": "rgba(16, 18, 26, 225)",
    "border_rgba": "rgba(90, 180, 255, 190)",
    "border_radius_px": 10,
    "text_color": "#F0F4FF",
    "accent_color": "#7CC4FF",
    "muted_color": "#9AA7C0",
    "badge_bg": "#1F6FEB",
    "badge_fg": "#FFFFFF",
    "diff_colors": {
        "NORMAL": "#6EE7B7",
        "HYPER": "#FBBF24",
        "ANOTHER": "#FF6B6B",
        "BEGINNER": "#62DC86",
        "LEGGENDARIA": "#E879F9"
    }
}

def panel_text(chart: ChartData, key: str) -> str:
    def show(value):
        return "---" if value is None else str(value)

    def fields(values, suffix=""):
        if not isinstance(values, dict) or not values:
            return "---"
        return "\n".join(
            f"{name.replace('_', ' ').upper()}: {show(value)}{suffix if value is not None else ''}"
            for name, value in values.items()
        )

    if key == "notes_radar":
        counts = fields({"total": chart.total_notes, "scratch": chart.scratch_notes,
                         "chord": chart.chord_notes})
        return f"BPM: {show(chart.bpm)}\n{counts}\nRADAR: {fields(chart.notes_radar)}"
    if key == "clear_rate":
        return fields(chart.clear_rate, "%")
    if key in ("rival_score", "score_class", "lane_counts"):
        return fields(getattr(chart, key))
    return "---"


def resolve_theme(ov_cfg: dict) -> dict:
    overrides = ov_cfg.get("theme")
    if not isinstance(overrides, dict):
        overrides = {}

    theme = DEFAULT_THEME.copy()
    for key, default in DEFAULT_THEME.items():
        value = overrides.get(key)
        if isinstance(default, str) and isinstance(value, str) and value.strip():
            theme[key] = value.strip()

    radius = overrides.get("border_radius_px")
    if type(radius) is int and radius >= 0:
        theme["border_radius_px"] = radius

    colors = overrides.get("diff_colors")
    theme["diff_colors"] = DEFAULT_THEME["diff_colors"].copy()
    if isinstance(colors, dict):
        for name, color in colors.items():
            if isinstance(color, str) and color.strip():
                theme["diff_colors"][name.strip().upper()] = color.strip()
    return theme


def normalize_side(value):
    return "2P" if value == "2P" else "1P"


def load_config(project_root: Path) -> dict:
    try:
        cfg = json.loads((project_root / "config.json").read_text("utf-8-sig"))
    except (OSError, ValueError):
        cfg = None
    if not isinstance(cfg, dict):
        cfg = deepcopy(DEFAULT_CONFIG)
    if not isinstance(cfg.get("auto_fetch"), dict):
        cfg["auto_fetch"] = {}
    cfg["auto_fetch"].setdefault("textage_enabled", DEFAULT_CONFIG["auto_fetch"]["textage_enabled"])
    cfg["bug_log_prompt_shown"] = cfg.get("bug_log_prompt_shown") is True
    cfg["bug_log_consent"] = cfg.get("bug_log_consent") is True
    cfg.setdefault("auto_sync_notes_radar", True)
    cfg.setdefault("notes_radar_sync_interval_days", 7)
    cfg.setdefault("auto_sync_official_music", True)
    cfg.setdefault("official_sync_interval_days", 7)
    cfg["play_side"] = normalize_side(cfg.get("play_side"))
    return cfg


def save_setting(root, keys, value):
    save_settings(root, {keys: value})


def save_settings(root, changes):
    path = root / "config.json"
    original = path.read_bytes() if path.exists() else None
    cfg = json.loads(original.decode("utf-8-sig")) if original is not None else deepcopy(DEFAULT_CONFIG)
    if not isinstance(cfg, dict):
        raise ValueError("Invalid config")
    if ("display", "selected_items") in changes:
        cfg.pop("right_panel", None)  # Retire the Step 82 key only on panel settings save.
    for keys, value in changes.items():
        target = cfg
        for key in keys[:-1]:
            target = target.setdefault(key, {})
            if not isinstance(target, dict):
                raise ValueError("Invalid config section")
        target[keys[-1]] = value
    data = (json.dumps(cfg, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()
    output = QSaveFile(str(path))
    if not output.open(QIODevice.OpenModeFlag.WriteOnly):
        raise OSError(output.errorString())
    if output.write(data) != len(data) or (path.read_bytes() if path.exists() else None) != original:
        output.cancelWriting()
        raise OSError("Incomplete write or concurrent edit")
    if not output.commit() or path.read_bytes() != data:
        raise OSError("Config save failed")
    return cfg


def _capture_client():
    import ctypes as c
    from ctypes import wintypes as w

    import numpy as np
    from windows import get_filename

    def bind(lib, name, result, *args):
        fn = getattr(lib, name)
        fn.restype, fn.argtypes = result, args
        return fn

    user, gdi = c.windll.user32, c.windll.gdi32
    H, I, P = w.HANDLE, c.c_int, c.c_void_p
    foreground = bind(user, "GetForegroundWindow", H)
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

    def client_origin(hwnd):
        rect, origin = w.RECT(), w.POINT()
        if foreground() != hwnd or not client_rect(hwnd, c.byref(rect)):
            return None
        if (rect.right, rect.bottom) != (WIDTH, HEIGHT) or not to_screen(hwnd, c.byref(origin)):
            return None
        return origin.x, origin.y

    hwnd = foreground()
    if not hwnd or get_filename(hwnd) != "bm2dx.exe":
        return None
    origin = client_origin(hwnd)
    if origin is None:
        return None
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
            if not blit(dc, 0, 0, WIDTH, HEIGHT, screen, *origin, 0x00CC0020):
                raise OSError("BitBlt failed")
        finally:
            select(dc, old)
        # BITMAPINFOHEADER: top-down, one plane, 32-bit uncompressed BGRA.
        info = (c.c_int32 * 11)(40, WIDTH, -HEIGHT, (32 << 16) | 1)
        pixels = np.empty((HEIGHT, WIDTH, 4), dtype=np.uint8)
        if read_bits(dc, bmp, 0, HEIGHT, pixels.ctypes.data, info, 0) != HEIGHT:
            raise OSError("GetDIBits failed")
        if client_origin(hwnd) != origin:
            return None
        return pixels[:, :, 2::-1].copy()  # BGRA to contiguous RGB
    finally:
        if dc:
            delete_dc(dc)
        if bmp:
            delete_object(bmp)
        release(None, screen)


def capture_informations():
    """Skip unavailable or invalid game frames without interrupting the UI."""
    try:
        return _capture_client()
    except Exception:
        bug_logger.record("capture")
        return None


class LaneGraph(QWidget):
    """SP lane totals, scaled to the busiest lane."""
    def __init__(self, theme):
        super().__init__()
        self.theme = theme
        self.play_side = "1P"
        self.values = ()
        self.setMinimumHeight(60)

    def set_counts(self, counts):
        keys = ("scratch", "k1", "k2", "k3", "k4", "k5", "k6", "k7")
        values = tuple(counts.get(k) for k in keys) if isinstance(counts, dict) else ()
        self.values = values if all(type(n) is int and n >= 0 for n in values) else ()
        self.update()

    def set_play_side(self, side):
        self.play_side = normalize_side(side)
        self.update()

    def display_lanes(self):
        lanes = [("S" if i == 0 else str(i), value,
                  "#FF727D" if i == 0 else "#D2F7FF" if i % 2 else "#529EFF")
                 for i, value in enumerate(self.values)]
        return lanes[::-1] if self.play_side == "2P" else lanes

    def paintEvent(self, event):
        center = Qt.AlignmentFlag.AlignCenter
        with QPainter(self) as painter:
            font = QFont(self.theme["font_family"])
            font.setPixelSize(11)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(self.theme["text_color"]))
            if not self.values:
                painter.drawText(self.rect(), center, "---")
                return
            peak = max(1, max(self.values))
            cell = self.width() // 8
            width = min(32, cell - 6)
            baseline = self.height() - 19
            for column, (label, value, tint) in enumerate(self.display_lanes()):
                x = column * self.width() // 8
                color = QColor(tint)
                left = x + (cell - width) // 2
                height = round((baseline - 20) * value / peak)
                painter.fillRect(left, 20, width, baseline - 20, QColor(130, 170, 220, 28))
                painter.fillRect(left, baseline - height, width, height, color)
                painter.setPen(QColor(self.theme["text_color"]))
                painter.drawText(x, baseline - height - 18, cell, 18, center, str(value))
                painter.setPen(color)
                painter.drawText(x, baseline, cell, 19, center, label)


class DensityGraph(QWidget):
    WHITE = "#E1FAFF"
    RED = "#FF505A"

    def __init__(self, theme):
        super().__init__()
        self.setMinimumHeight(60)
        self.text_color = QColor(theme["muted_color"])
        self.values = ()
        self.set_density(None)

    def set_density(self, values, scratch_density=None, bpm_series=None):
        valid = isinstance(values, list) and all(type(n) is int and n >= 0 for n in values)
        self.values = tuple(values) if valid else ()
        n = len(self.values)
        self.scratch = ()
        self.tempos = ()
        if (isinstance(scratch_density, list) and len(scratch_density) == n
                and all(type(s) is int and 0 <= s <= d for s, d in zip(scratch_density, self.values))):
            self.scratch = tuple(scratch_density)
        if (n and isinstance(bpm_series, list) and len(bpm_series) == n
                and all(type(b) in (float, int) and isfinite(b) and b > 0 for b in bpm_series)
                and max(bpm_series) > min(bpm_series)):
            self.tempos = tuple(bpm_series)
        self.placeholder = "" if self.values else "---"
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as painter:
            if not self.values:
                painter.setPen(self.text_color)
                painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.placeholder)
                return
            peak = max(self.values)
            width, height = self.width(), self.height() - 2
            painter.fillRect(0, height, width, 1, QColor("#465264"))
            # Keep local peaks visible when multiple measures share one pixel.
            n = len(self.values)
            columns = min(n, width)
            gap = int(width >= columns * 3)
            ceiling = max(48, peak)
            pitch = 3
            rows = (height - 1) // pitch
            for i in range(columns):
                bar = max(range(i*n//columns, (i+1)*n//columns), key=self.values.__getitem__)
                value = self.values[bar]
                if not value:
                    continue
                x = i * width // columns
                bar_width = (i + 1) * width // columns - x - gap
                scratch = self.scratch[bar] if self.scratch else 0
                for count, tint in ((value, self.WHITE), (scratch, self.RED)):
                    if count:
                        dots = max(1, round(count * rows / ceiling))
                        for row in range(dots):
                            painter.fillRect(x, height - (row+1)*pitch + 1,
                                             bar_width, pitch-1, QColor(tint))
            if self.tempos:
                scale = (height - 3) / max(self.tempos)
                points = QPolygonF([QPointF((i + 0.5) * width / n, height - bpm * scale)
                                    for i, bpm in enumerate(self.tempos)])
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                painter.setPen(QPen(QColor("#39E66B"), 2.0))
                painter.drawPolyline(points)


def game_window_visible():
    """Find a visible, non-minimized game window regardless of focus."""
    import ctypes as c
    from ctypes import wintypes as w
    try:
        from windows import get_filename
    except (ImportError, OSError):
        get_filename = None

    # Separate bindings from windows.py, which registers its own callback type.
    user = c.WinDLL("user32")
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    user.EnumWindows.argtypes = (callback, w.LPARAM)
    user.EnumWindows.restype = w.BOOL
    for fn in (user.IsWindowVisible, user.IsIconic):
        fn.argtypes = (w.HWND,)
        fn.restype = w.BOOL
    user.GetWindowTextW.argtypes = (w.HWND, w.LPWSTR, c.c_int)
    user.GetWindowTextW.restype = c.c_int
    title = c.create_unicode_buffer(1024)
    found = False

    @callback
    def visit(hwnd, _):
        nonlocal found
        if not user.IsWindowVisible(hwnd) or user.IsIconic(hwnd):
            return True
        try:
            name = get_filename(hwnd) if get_filename else None
        except OSError:
            name = None
        if (name or "").lower() == "bm2dx.exe" or (
                not name and user.GetWindowTextW(hwnd, title, len(title))
                and "beatmania iidx infinitas" in title.value.casefold()):
            found = True
            return False
        return True

    user.EnumWindows(visit, 0)
    return found


PANEL_NAMES = {
    "clear_rate": "CPIデータ",
    "notes_radar": "ノーツレーダー値",
    "rival_score": "ライバルスコア（未実装）",
    "score_class": "スコアクラス（未実装）",
}


def system_dark():
    try:
        import winreg
        path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, "AppsUseLightTheme")[0] == 0
    except (ImportError, OSError):
        return False


def panel_style(dark):
    if dark:
        bg, fg, field, border, hover = "#202328", "#f1f5fa", "#303740", "#8594a6", "#404f63"
    else:
        bg, fg, field, border, hover = "#f3f5f8", "#182235", "#ffffff", "#738095", "#daeaff"
    return f"""
        QWidget {{ background: {bg}; color: {fg}; font-size: 14px;
                   selection-background-color: #175ba4; selection-color: white; }}
        QGroupBox {{ border: 1px solid {border}; border-radius: 6px;
                     margin-top: 10px; padding: 14px 6px 6px; font-weight: bold; }}
        QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 5px; }}
        QCheckBox {{ spacing: 7px; padding: 3px 0; }}
        QCheckBox::indicator:unchecked {{ background: {field}; border: 1px solid {border};
                                         width: 13px; height: 13px; border-radius: 3px; }}
        QMenu, QAbstractItemView, QPushButton, QComboBox, QSpinBox, QLineEdit {{
            background: {field}; border: 1px solid {border}; border-radius: 6px; }}
        QMenuBar {{ border-bottom: 1px solid {border}; }}
        QMenuBar::item, QMenu::item, QAbstractItemView::item {{ padding: 5px 12px; }}
        QComboBox QFrame {{ background: {bg}; border: none; }}
        QComboBox QAbstractItemView {{ background: {field}; border: 1px solid {border}; border-radius: 6px; }}
        QAbstractItemView {{ padding: 3px; outline: none; }}
        QAbstractItemView::item {{ border-radius: 4px; }}
        QPushButton {{ min-width: 60px; padding: 6px 14px; }}
        QLineEdit {{ padding: 5px 8px; }}
        QSpinBox {{ padding: 1px 21px 1px 5px; }}
        QSpinBox QLineEdit, QComboBox QLineEdit {{
            padding: 0; border: none; background: transparent; }}
        QSpinBox::up-button, QSpinBox::down-button {{
            subcontrol-origin: padding; width: 20px; border: none; background: transparent; }}
        QSpinBox::up-button {{ subcontrol-position: top right; border-top-right-radius: 5px; }}
        QSpinBox::down-button {{ subcontrol-position: bottom right; border-bottom-right-radius: 5px; }}
        QComboBox {{ combobox-popup: 0; padding: 5px 28px 5px 10px; }}
        QComboBox::drop-down {{ width: 26px; border: none; background: transparent; }}
        QSpinBox::up-arrow, QSpinBox::down-arrow, QComboBox::down-arrow {{
            image: none; width: 0; height: 0; }}
        QPushButton:hover, QComboBox:hover, QCheckBox:hover, QAbstractItemView::item:hover,
        QSpinBox::up-button:hover, QSpinBox::down-button:hover {{ background: {hover}; }}
        QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QPushButton:focus {{
            border-color: {"#93c9ff" if dark else "#175ba4"}; }}
        QMenu::item:selected, QMenuBar::item:selected, QAbstractItemView::item:selected,
        QPushButton:pressed {{ background: #175ba4; color: white; }}
    """


def _draw_arrow(widget, option, control, part, direction):
    # Keep the chevron centered on Qt's actual click target at any display scale.
    center = widget.style().subControlRect(control, option, part, widget).center()
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(center)
    painter.setPen(QPen(widget.palette().text().color(), 1.6, Qt.PenStyle.SolidLine,
                        Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.drawPolyline(QPolygonF([QPointF(-3.5, -1.5 * direction), QPointF(0, 1.5 * direction),
                                    QPointF(3.5, -1.5 * direction)]))
    painter.end()


class PanelSpinBox(QSpinBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionSpinBox()
        self.initStyleOption(option)
        control = QStyle.ComplexControl.CC_SpinBox
        _draw_arrow(self, option, control, QStyle.SubControl.SC_SpinBoxUp, -1)
        _draw_arrow(self, option, control, QStyle.SubControl.SC_SpinBoxDown, 1)


class PanelComboBox(QComboBox):
    def paintEvent(self, event):
        super().paintEvent(event)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        _draw_arrow(self, option, QStyle.ComplexControl.CC_ComboBox,
                    QStyle.SubControl.SC_ComboBoxArrow, 1)


CAPTURE_MODES = {"spout": "Spout経由（推奨）", "bitblt": "BitBlt（直接取得）"}


def capture_options(cfg):
    section = cfg.get("capture")
    section = section if isinstance(section, dict) else {}
    sender = section.get("spout_sender")
    return ("bitblt" if section.get("mode") == "bitblt" else "spout",
            (sender.strip() if isinstance(sender, str) else "") or DEFAULT_SENDER)


def make_provider(mode, sender):
    return capture_informations if mode == "bitblt" else SpoutCapture(sender)


class SettingsDialog(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.setWindowTitle("基本設定")
        self.overlay = overlay = panel.overlay
        outer = QVBoxLayout(self)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(content)
        outer.addWidget(scroll)
        capture = QGroupBox("ゲーム画面取得")
        layout.addWidget(capture)
        fields = QGridLayout(capture)
        self.method_group = QButtonGroup(self)
        self.method_group.setExclusive(True)
        self.methods = {}
        row = QHBoxLayout()
        for mode, text in CAPTURE_MODES.items():
            button = QCheckBox(text)
            self.methods[mode] = button
            self.method_group.addButton(button)
            row.addWidget(button)
        row.addStretch()
        self.spout_sender = QLineEdit()
        self.spout_sender.setPlaceholderText(DEFAULT_SENDER)
        fields.addLayout(row, 0, 0, 1, 2)
        fields.addWidget(QLabel("Spout送信名"), 1, 0)
        fields.addWidget(self.spout_sender, 1, 1)
        self.methods["spout"].toggled.connect(self.spout_sender.setEnabled)
        self._load_capture()
        overlay.capture_changed.connect(self._load_capture)
        display = QGroupBox("右側パネル・ループ設定")
        layout.addWidget(display)
        grid = QGridLayout(display)
        self.auto_loop = QCheckBox("自動ループを有効にする")
        self.auto_loop.setChecked(overlay.loop_enabled)
        grid.addWidget(self.auto_loop, 0, 0, 1, 2)
        self.items = {}
        for i, (key, title) in enumerate(PANEL_NAMES.items()):
            check = QCheckBox(title)
            self.items[key] = check
            check.setChecked(key in overlay.selected_items)
            check.clicked.connect(self._keep_one)
            grid.addWidget(check, 1 + i // 2, i % 2)
        self.interval = PanelSpinBox()
        self.interval.setFixedSize(80, 30)
        self.interval.setRange(1, 60)
        self.interval.setKeyboardTracking(False)
        self.interval.setValue(overlay.loop_timer.interval() // 1000)
        grid.addWidget(QLabel("ループ間隔 (秒)"), 3, 0)
        grid.addWidget(self.interval, 3, 1)
        position = QGroupBox("表示位置")
        layout.addWidget(position)
        coords = QHBoxLayout()
        coords.setSpacing(5)
        position.setLayout(coords)
        self.coords = {}
        for axis, value in overlay.display_position.items():
            if self.coords:
                coords.addSpacing(9)
            spin = PanelSpinBox()
            spin.setFixedSize(88, 30)
            spin.setRange(-32768, 32767)
            spin.setValue(value)
            spin.setAccessibleName("表示位置 " + axis.upper())
            coords.addWidget(QLabel(axis.upper()))
            coords.addWidget(spin)
            self.coords[axis] = spin
        coords.addStretch()
        other = QGroupBox("その他")
        layout.addWidget(other)
        options = QGridLayout(other)
        self.pinned = QCheckBox("常に最前面表示する")
        self.pinned.setChecked(bool(panel.windowFlags() & Qt.WindowType.WindowStaysOnTopHint))
        options.addWidget(self.pinned, 0, 0, 1, 2)
        self.theme = PanelComboBox()
        for title, value in (("システムに合わせる", "system"), ("ライト", "light"), ("ダーク", "dark")):
            self.theme.addItem(title, value)
        self.theme.setCurrentIndex(self.theme.findData(panel.theme))
        options.addWidget(QLabel("外観"), 1, 0)
        options.addWidget(self.theme, 1, 1)
        updates = QGroupBox("アップデート関連")
        layout.addWidget(updates)
        update_layout = QVBoxLayout(updates)
        prefs = updater.options(overlay.cfg)
        self.check_start = QCheckBox("起動時に最新バージョンをチェックする")
        self.prerelease = QCheckBox("プレリリース版も更新対象にする")
        self.check_start.setChecked(prefs["check_on_startup"] is True)
        self.prerelease.setChecked(prefs["include_prerelease"] is True)
        update_layout.addWidget(self.check_start)
        update_layout.addWidget(self.prerelease)
        size = layout.sizeHint()
        self.resize(max(490, size.width() + 52),
                    min(self.screen().availableGeometry().height() - 90, size.height() + 92))
        self.error = QLabel("設定を保存できませんでした")
        self.error.hide()
        outer.addWidget(self.error)
        buttons = QDialogButtonBox.StandardButton
        self.actions = QDialogButtonBox(buttons.Ok | buttons.Cancel)
        self.actions.accepted.connect(self.accept)
        self.actions.rejected.connect(self.reject)
        outer.addWidget(self.actions)

    def _load_capture(self):
        mode, sender = capture_options(self.overlay.cfg)
        self.methods[mode].setChecked(True)
        self.spout_sender.setText(sender)
        self.spout_sender.setEnabled(mode == "spout")

    def _keep_one(self):
        if not any(check.isChecked() for check in self.items.values()):
            self.sender().setChecked(True)

    def accept(self):
        w = self.overlay
        pos = {axis: spin.value() for axis, spin in self.coords.items()}
        keys = [key for key, box in self.items.items() if box.isChecked()]
        if not any(key in keys for key in ("clear_rate", "notes_radar")):
            keys.insert(0, "clear_rate")
        enabled = self.auto_loop.isChecked()
        seconds = self.interval.value()
        try:
            mode = "spout" if self.methods["spout"].isChecked() else "bitblt"
            w.save_capture(mode, self.spout_sender.text(), {
                ("update", "check_on_startup"): self.check_start.isChecked(),
                ("update", "include_prerelease"): self.prerelease.isChecked(),
                ("update", "github_repo"): updater.options(w.cfg)["github_repo"],
                ("display", "position"): pos,
                ("display", "selected_items"): keys,
                ("display", "auto_loop", "enabled"): enabled,
                ("display", "auto_loop", "interval_sec"): seconds,
                ("control_panel", "theme"): self.theme.currentData(),
                ("control_panel", "always_on_top"): self.pinned.isChecked(),
            })
        except (OSError, ValueError):
            self.error.setText("設定を保存できませんでした")
            self.error.show()
            return
        w.display_position = pos
        w.move(pos["x"], pos["y"])
        w.current_index = 0
        w.selected_items = keys
        w.loop_enabled = enabled
        w.loop_timer.setInterval(seconds * 1000)
        w._refresh_panel()
        w._restart_loop()
        w._publish_obs()
        super().accept()


class ObsSettingsDialog(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.setWindowTitle("OBS連携")
        self.setMinimumWidth(490)
        self.overlay = overlay = panel.overlay
        outer = QVBoxLayout(self)
        obs = QGroupBox("OBS連携（ブラウザソース）")
        outer.addWidget(obs)
        fields = QGridLayout(obs)
        enabled, port = obs_server.options(overlay.cfg)
        self.obs_enabled = QCheckBox("OBSブラウザソースを有効にする")
        self.obs_enabled.setChecked(enabled)
        fields.addWidget(self.obs_enabled, 0, 0, 1, 3)
        self.obs_port = PanelSpinBox()
        self.obs_port.setRange(1024, 65535)
        self.obs_port.setValue(port)
        fields.addWidget(QLabel("ポート"), 1, 0)
        fields.addWidget(self.obs_port, 1, 1)
        self.obs_url = QLineEdit(obs_server.url(port))
        self.obs_url.setReadOnly(True)
        self.obs_port.valueChanged.connect(lambda n: self.obs_url.setText(obs_server.url(n)))
        fields.addWidget(self.obs_url, 2, 0, 1, 2)
        self.obs_copy = QPushButton("コピー")
        self.obs_copy.setAutoDefault(False)
        self.obs_copy.clicked.connect(lambda: QApplication.clipboard().setText(self.obs_url.text()))
        fields.addWidget(self.obs_copy, 2, 2)
        self.obs_preview = QCheckBox("位置調整テスト表示（最小化中もOBSに表示）")
        self.obs_preview.setChecked(obs_server.preview_enabled(overlay.cfg))
        self.obs_display = PanelComboBox()
        for value, label in obs_server.DISPLAY_MODES.items():
            self.obs_display.addItem(label, value)
        self.obs_display.setCurrentIndex(self.obs_display.findData(obs_server.display_mode(overlay.cfg)))
        fields.addWidget(QLabel("表示タイミング"), 3, 0)
        fields.addWidget(self.obs_display, 3, 1, 1, 2)
        fields.addWidget(self.obs_preview, 4, 0, 1, 3)
        fields.setColumnStretch(1, 1)
        self.error = QLabel("設定を保存できませんでした")
        self.error.hide()
        outer.addWidget(self.error)
        buttons = QDialogButtonBox.StandardButton
        self.actions = QDialogButtonBox(buttons.Ok | buttons.Cancel)
        self.actions.accepted.connect(self.accept)
        self.actions.rejected.connect(self.reject)
        outer.addWidget(self.actions)

    def accept(self):
        w = self.overlay
        obs_enabled, port = self.obs_enabled.isChecked(), self.obs_port.value()
        try:
            candidate = w._obs_candidate(obs_enabled, port)
        except (OSError, RuntimeError):
            bug_logger.record("obs")
            self.error.setText(f"OBS用ポート {port} を使用できません。別のポートを指定してください。")
            self.error.show()
            return
        try:
            w.cfg = save_settings(w.project_root, {
                ("obs", "enabled"): obs_enabled,
                ("obs", "preview_mode"): self.obs_preview.isChecked(),
                ("obs", "display_mode"): self.obs_display.currentData(),
                ("obs", "port"): port,
            })
        except (OSError, ValueError):
            if candidate is not None and candidate is not w.obs_server:
                candidate.close()
            self.error.setText("設定を保存できませんでした")
            self.error.show()
            return
        w._set_obs(candidate)
        super().accept()


class ReleaseNotesView(QTextBrowser):
    def loadResource(self, resource_type, url):
        # Release Markdown must not trigger local or remote resource reads.
        return None


class UpdateDialog(QDialog):
    def __init__(self, parent, version, release_notes=""):
        super().__init__(parent)
        self.setWindowTitle("アップデート")
        layout = QVBoxLayout(self)
        summary = QLabel()
        summary.setTextFormat(Qt.TextFormat.PlainText)
        summary.setText(f"現在のバージョン  {updater.VERSION}    →    最新バージョン  {version}")
        summary.setWordWrap(True)
        layout.addWidget(summary)
        layout.addWidget(QLabel("リリースノート"))
        self.notes = ReleaseNotesView()
        self.notes.setReadOnly(True)
        self.notes.setOpenLinks(False)
        self.notes.setOpenExternalLinks(False)
        self.notes.setAccessibleName("リリースノート")
        self.notes.setStyleSheet("QTextBrowser { border: 1px solid palette(mid); border-radius: 6px; padding: 6px; }")
        area = self.screen().availableGeometry()
        self.notes.setFixedHeight(min(280, area.height() // 3))
        if release_notes and release_notes.strip():
            flags = QTextDocument.MarkdownFeature
            self.notes.document().setMarkdown(release_notes, flags.MarkdownDialectGitHub | flags.MarkdownNoHTML)
        else:
            self.notes.setPlainText("リリースノートはありません（GitHub ページで確認できます）")
        layout.addWidget(self.notes)
        prompt = QLabel("更新をダウンロードして再起動しますか？\n設定とデータは保持されます。")
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        self.actions = QDialogButtonBox()
        yes = self.actions.addButton("はい", QDialogButtonBox.ButtonRole.AcceptRole)
        yes.setAutoDefault(False)
        no = self.actions.addButton("いいえ", QDialogButtonBox.ButtonRole.RejectRole)
        no.setDefault(True)
        no.setFocus()
        self.actions.accepted.connect(self.accept)
        self.actions.rejected.connect(self.reject)
        layout.addWidget(self.actions)
        self.resize(min(540, area.width() * 4 // 5), self.sizeHint().height())

    def buttons(self):
        return self.actions.buttons()


class SidePanel(QWidget):
    radar_result = pyqtSignal(str, bool, bool)
    official_result = pyqtSignal(str, bool)
    update_result = pyqtSignal(int, object, bool)

    def __init__(self, overlay):
        super().__init__()
        self.overlay = overlay
        self.setWindowTitle(f"INF_Chart_Overlay[ver{updater.DISPLAY_VERSION}]")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMinimumWidth(460)
        layout = QVBoxLayout(self)
        self.menu = QMenuBar(self)
        layout.setMenuBar(self.menu)
        file_menu = self.menu.addMenu("ファイル(&F)")
        file_menu.addAction("基本設定", self._settings)
        self.radar_action = file_menu.addAction("ノーツレーダーを更新", lambda: self.sync_radar(True))
        self.radar_result.connect(self._radar_finished, Qt.ConnectionType.QueuedConnection)
        self.official_action = file_menu.addAction("公式収録曲リストを更新", lambda: self.sync_official(True))
        self.official_result.connect(self._official_finished, Qt.ConnectionType.QueuedConnection)
        file_menu.addAction("終了", QApplication.quit)
        self.menu.addAction("OBS連携(&O)", self._obs_settings)
        help_menu = self.menu.addMenu("ヘルプ(&H)")
        self.update_action = help_menu.addAction("更新を確認", lambda: self.check_updates(True))
        self.update_token = 0
        self.update_result.connect(self._update_finished, Qt.ConnectionType.QueuedConnection)
        help_menu.addAction("バージョン情報", self._about_dialog)
        help_menu.addAction("バグ収集について", self._bug_dialog)
        layout.setContentsMargins(16, 10, 16, 12)
        layout.setSpacing(8)
        capture = QGroupBox("ゲーム画面取得状態")
        layout.addWidget(capture)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        QVBoxLayout(capture).addWidget(self.status)

        basic = QGroupBox("ステータス・基本設定")
        layout.addWidget(basic)
        form = QGridLayout(basic)
        form.setColumnStretch(1, 1)
        form.setHorizontalSpacing(22)
        form.setVerticalSpacing(6)
        for i, title in enumerate(("プレイサイド", "起動時間", "認識中の曲")):
            caption = QLabel(title)
            caption.setProperty("caption", True)
            form.addWidget(caption, i, 0)
        row = QHBoxLayout()
        row.setSpacing(24)
        form.addLayout(row, 0, 1)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for side in ("1P", "2P"):
            button = QCheckBox(side)
            self.buttons[side] = button
            self.group.addButton(button)
            row.addWidget(button)
        row.addStretch()
        self.buttons[overlay.lane_graph.play_side].setChecked(True)
        self.group.buttonClicked.connect(self._select)
        self.uptime = QLabel()
        self.song = QLabel()
        self.song.setWordWrap(True)
        self.song.setTextFormat(Qt.TextFormat.PlainText)
        form.addWidget(self.uptime, 1, 1)
        form.addWidget(self.song, 2, 1)
        self.clock = QTimer(self)
        self.clock.timeout.connect(self._tick)
        self.clock.start(1000)
        self._tick()
        overlay.status_changed.connect(self._sync)

        form.addWidget(QLabel("自動取得状態"), 3, 0)
        self.fetch_status = QLabel()
        self.fetch_status.setTextFormat(Qt.TextFormat.PlainText)
        self.fetch_status.setWordWrap(True)
        self.fetch_status.setMinimumWidth(0)
        form.addWidget(self.fetch_status, 3, 1)
        self.auto_fetch = QCheckBox("未登録曲の自動取得 (textage.cc)")
        self.auto_fetch.setMinimumHeight(self.auto_fetch.sizeHint().height())
        self.auto_fetch.setChecked(overlay.fetch_enabled)
        self.auto_fetch.clicked.connect(self._fetch_changed)
        form.addWidget(self.auto_fetch, 4, 0, 1, 2)
        self.error = QLabel("設定を保存できませんでした")
        self.error.hide()
        layout.addWidget(self.error)
        prefs = overlay.cfg.get("control_panel")
        prefs = prefs if isinstance(prefs, dict) else {}
        self._apply_preferences(prefs.get("theme"), prefs.get("always_on_top") is True)

    def _help_dialog(self, title, sections):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        dialog.setFixedWidth(500)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(14)

        scroll = QScrollArea()
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        paragraphs = QVBoxLayout(body)
        paragraphs.setContentsMargins(0, 0, 6, 0)
        paragraphs.setSpacing(6)
        for index, (heading, text) in enumerate(sections):
            if index:
                paragraphs.addSpacing(6)
            for value, bold in ((heading, True), (text, False)):
                label = QLabel(value)
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setWordWrap(True)
                font = label.font()
                font.setBold(bold)
                label.setFont(font)
                paragraphs.addWidget(label)
        paragraphs.addStretch()
        scroll.setWidget(body)
        layout.addWidget(scroll)
        dialog.ensurePolished()
        width = dialog.width() - layout.contentsMargins().left() - layout.contentsMargins().right()
        height = paragraphs.totalHeightForWidth(width)
        scroll.setFixedHeight(min(height + 6, dialog.screen().availableGeometry().height() // 2))

        buttons = QDialogButtonBox()
        close = buttons.addButton("閉じる", QDialogButtonBox.ButtonRole.RejectRole)
        close.setDefault(True)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog, buttons

    def _about_dialog(self):
        dialog, _ = self._help_dialog("バージョン情報", [
            (self.windowTitle(), "NOTES RADAR (EST) について"),
            ("データ提供・クレジット", notes_radar.NOTICE),
        ])
        dialog.exec()

    def prompt_bug_log_once(self):
        cfg = load_config(self.overlay.project_root)
        if not cfg["bug_log_prompt_shown"] and not cfg["bug_log_consent"]:
            self._bug_dialog()

    def _bug_dialog(self):
        root = self.overlay.project_root
        dialog, buttons = self._help_dialog("バグ収集について", [
            ("収集の目的", "不具合の原因調査のため、INF_Chart_Overlay の起動設定とエラー情報のみを記録します。"),
            ("記録する内容", "・日時、アプリと OS のバージョン、画面取得方式\n"
             "・OBS 連携とポート、プレイサイド、右パネル設定\n"
             "・エラーの種類と発生箇所"),
            ("プライバシーと保存先", "パスは自動でマスクし、個人情報・スコア・画像は記録しません。\n"
             "ログはアプリ内の logs/ に保存し、自動送信しません。X 等で共有するかはご自身で判断してください。"),
            ("あとから設定を変更するには", "※チェックを入れない場合でも、いつでもメニューバーの「ヘルプ(H) → バグ収集について」から変更できます。"),
        ])
        consent = QCheckBox("上記内容に同意し、エラー発生時に\nローカルへ診断ログを記録する")
        consent.setChecked(load_config(root)["bug_log_consent"])
        dialog.layout().insertWidget(1, consent)
        folder = buttons.addButton("ログフォルダを開く", QDialogButtonBox.ButtonRole.ActionRole)

        def toggle(value):
            try:
                save_setting(root, ("bug_log_consent",), value)
            except (ValueError, OSError):
                consent.setChecked(load_config(root)["bug_log_consent"])
                QMessageBox.warning(dialog, "設定", "同意設定を保存できませんでした。")
                return
            self.overlay.cfg["bug_log_consent"] = value
            bug_logger.configure(root if value else None)

        def open_folder():
            try:
                path = root / "logs"
                if not path.exists() and not consent.isChecked():
                    QMessageBox.information(dialog, "ログ", "ログフォルダはまだありません。")
                    return
                path.mkdir(exist_ok=True)
                os.startfile(str(path))
            except OSError:
                QMessageBox.warning(dialog, "ログ", "ログフォルダを開けませんでした。")

        consent.clicked.connect(toggle)
        folder.clicked.connect(open_folder)
        dialog.exec()
        if not load_config(root)["bug_log_prompt_shown"]:
            try:
                save_setting(root, ("bug_log_prompt_shown",), True)
                self.overlay.cfg["bug_log_prompt_shown"] = True
            except (OSError, ValueError):
                QMessageBox.warning(self, "設定", "表示履歴を保存できませんでした。次回起動時に再表示される場合があります。")

    def sync_radar(self, manual=False):
        from threading import Thread
        from notes_radar_sync import sync
        root, cfg = self.overlay.project_root, self.overlay.cfg.copy()
        if not self.radar_action.isEnabled() or (not manual and not cfg.get("auto_sync_notes_radar", True)):
            return
        self.radar_action.setEnabled(False)

        def run():
            try:
                changed, message = sync(root, cfg, manual)
            except Exception as exc:
                bug_logger.record("radar")
                changed, message = False, f"更新失敗 ({type(exc).__name__})"
            try:
                self.radar_result.emit(message, manual, changed)
            except RuntimeError:
                pass
        Thread(target=run, daemon=True).start()

    def _radar_finished(self, message, manual, changed):
        self.radar_action.setEnabled(True)
        if changed:
            self.overlay._radar_chart = None
            self.overlay._refresh_panel()
            self.overlay.status_changed.emit()
        if manual:
            QMessageBox.information(self, "ノーツレーダー", message)

    def sync_official(self, manual=False):
        from threading import Thread
        from official_music_sync import sync
        cfg = self.overlay.cfg.copy()
        root = self.overlay.project_root
        if not self.official_action.isEnabled() or (not manual and not cfg.get("auto_sync_official_music", True)):
            return
        self.official_action.setEnabled(False)
        def run():
            try:
                message = sync(root, cfg, manual)
            except Exception as exc:
                bug_logger.record("official")
                message = f"公式一覧の更新失敗 ({type(exc).__name__})"
            try:
                self.official_result.emit(message, manual)
            except RuntimeError:
                pass  # The window was closed during the request.
        Thread(target=run, name="official-music-sync", daemon=True).start()

    def _official_finished(self, message, manual):
        self.official_action.setEnabled(True)
        self.official_action.setStatusTip(message)
        if manual:
            QMessageBox.information(self, "公式収録曲リストを更新", message)

    def check_updates(self, manual=False):
        cfg = self.overlay.cfg
        opts = updater.options(cfg)
        if not self.update_action.isEnabled() or (not manual and opts["check_on_startup"] is not True):
            return
        if not opts["github_repo"]:
            if manual:
                QMessageBox.information(self, "更新を確認", "更新先の github_repo が未設定です。")
            return
        self._run_update(lambda: updater.check(cfg, manual), manual, False)

    def _run_update(self, task, manual, installing):
        self.update_action.setEnabled(False)
        self.update_token += 1
        token = self.update_token
        self.update_manual = manual
        self.installing = installing

        def run():
            try:
                result = task()
                ok = True
            except Exception:
                bug_logger.record("update")
                result, ok = None, False
            try:
                self.update_result.emit(token, result, ok)
            except RuntimeError:
                pass

        if not installing:
            QTimer.singleShot(5000, lambda: self._update_finished(token, None, False))
        Thread(target=run, daemon=True).start()

    def _confirm_update(self, version, release_notes=""):
        box = UpdateDialog(self, version, release_notes)
        try:
            return box.exec() == QDialog.DialogCode.Accepted
        finally:
            box.deleteLater()

    def _update_finished(self, token, result, ok):
        if token != self.update_token:
            return
        self.update_token += 1
        manual = self.update_manual
        if ok and self.installing:
            QApplication.quit()
            return
        if ok and result and result[1] is not None:
            if self._confirm_update(result[0], getattr(result, "release_notes", "")):
                self._run_update(lambda: updater.prepare(result[1]), manual, True)
                return
        elif manual:
            message = ("最新バージョンです。" if ok and not result else
                       "更新用ZIPを特定できません。" if ok else
                       "更新を準備できませんでした。" if self.installing else "更新を確認できませんでした。")
            QMessageBox.information(self, "更新を確認", message)
        self.update_action.setEnabled(True)

    def _obs_settings(self):
        dialog = ObsSettingsDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def _settings(self):
        dialog = SettingsDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            prefs = self.overlay.cfg["control_panel"]
            self._apply_preferences(prefs["theme"], prefs["always_on_top"])
        dialog.deleteLater()

    def _apply_preferences(self, theme, pinned):
        self.theme = theme if theme in ("light", "dark") else "system"
        self.dark = system_dark() if self.theme == "system" else self.theme == "dark"
        self.setStyleSheet(panel_style(self.dark))
        self._sync()
        flag = Qt.WindowType.WindowStaysOnTopHint
        if bool(self.windowFlags() & flag) != pinned:
            visible = self.isVisible()
            pos = self.pos()
            self.setWindowFlag(flag, pinned)
            self.move(pos)
            if visible:
                self.show()

    def _tick(self):
        h, rest = divmod(int(monotonic() - self.overlay.started), 3600)
        m, s = divmod(rest, 60)
        self.uptime.setText(f"{h:02}:{m:02}:{s:02}")

    def _sync(self):
        w = self.overlay
        self.fetch_status.setText(w.fetcher.status if w.fetch_enabled else "オフ")
        chart = w.chart
        self.song.setText(
            f"{chart.songname} (SP {chart.difficulty or '---'} ★{chart.level or '---'})"
            if chart.songname else ("選曲中..." if w.selecting else "---"))
        text, color = w.capture_status
        if w.recognition_error and "エラー" in text and str(w.recognition_error) not in text:
            text += " — " + " ".join(str(w.recognition_error).split())[:64]
        if w.manual_hidden:
            text += "（手動非表示）"
        self.status.setText(text)
        if not self.dark:
            color = {"#ff8787": "#a41622", "#78dfad": "#086436",
                     "#f3c878": "#805000", "#ffb078": "#883500"}.get(color, "#374151")
        self.status.setStyleSheet(f"color: {color}; font-weight: bold;")

        self.status.setMinimumHeight(max(3 * self.status.fontMetrics().lineSpacing() + 6,
                                         self.status.heightForWidth(max(360, self.status.width()))))
        self.auto_fetch.setMinimumHeight(self.auto_fetch.sizeHint().height())
        self.layout().activate()
        self.setMinimumHeight(max(self.minimumSizeHint().height(), self.layout().totalHeightForWidth(self.width())))

    def _fetch_changed(self, enabled):
        try:
            save_setting(self.overlay.project_root, ("auto_fetch", "textage_enabled"), enabled)
        except (OSError, ValueError):
            self.auto_fetch.setChecked(self.overlay.fetch_enabled)
            self.error.show()
            return
        self.error.hide()
        self.overlay.fetch_enabled = enabled
        self.overlay.fetch_retry.stop()
        self.overlay.fetcher.cancel()
        self._sync()

    def _select(self, button):
        try:
            self.overlay.set_play_side(button.text())
        except (OSError, ValueError):
            self.buttons[self.overlay.lane_graph.play_side].setChecked(True)
            self.error.show()
        else:
            self.error.hide()


def countdown_text(seconds):
    return "" if seconds is None else f"{max(0.0, seconds):.1f}sec"


class MarqueeTitle(QLabel):
    def __init__(self, text):
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.offset = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(33)
        self.timer.timeout.connect(self.advance)
        self.sync()

    def setText(self, text):
        if text != self.text():
            super().setText(text)
            self.sync()

    def clear(self):
        self.setText("")

    def sync(self):
        self.timer.stop()
        self.offset = 0.0
        self.span = self.fontMetrics().horizontalAdvance(self.text()) + 48
        if (self.isVisible() and not self.window().isMinimized()
                and 0 < self.contentsRect().width() < self.span - 48):
            self.started = monotonic()
            self.timer.start()
        self.update()

    def advance(self):
        if not self.isVisible() or self.window().isMinimized():
            self.sync()
            return
        phase = (monotonic() - self.started) % (1.2 + self.span / 40)
        offset = max(0.0, phase - 1.2) * 40
        if offset != self.offset:
            self.offset = offset
            self.update()

    def event(self, event):
        result = super().event(event)
        if hasattr(self, "timer") and event.type() in (
                QEvent.Type.Show, QEvent.Type.Hide, QEvent.Type.Resize, QEvent.Type.FontChange):
            self.sync()
        return result

    def paintEvent(self, event):
        if not self.timer.isActive():
            return super().paintEvent(event)
        painter = QPainter(self)
        rect = self.contentsRect()
        painter.setClipRect(rect)
        painter.setPen(self.palette().windowText().color())
        metrics = self.fontMetrics()
        baseline = rect.y() + (rect.height() - metrics.height()) / 2 + metrics.ascent()
        x = rect.x() - self.offset
        for start in (x, x + self.span):
            painter.drawText(QPointF(start, baseline), self.text())
        painter.end()


class ChartOverlayWindow(QWidget):
    status_changed = pyqtSignal()
    fetched = pyqtSignal(str)
    capture_changed = pyqtSignal()
    observed = pyqtSignal(int, object, str)
    row_changed = pyqtSignal(int)

    def __init__(self, project_root: Path, frame_provider=None, *, capture_mode=False) -> None:
        super().__init__()
        self.started = monotonic()
        project_root = runtime_root(project_root)
        self.project_root = project_root
        self.cfg = load_config(project_root)

        app_cfg = self.cfg.get("app", {})
        ov_cfg = self.cfg.get("overlay", {})
        self.theme = resolve_theme(ov_cfg)
        disp_cfg = self.cfg.get("display", {})
        loop_cfg = disp_cfg.get("auto_loop", {})

        self.capture_mode = capture_mode
        self._generation = 0
        self._switching = False
        self.manual_hidden = False
        self.always_on_top = self.capture_mode or ov_cfg.get("always_on_top", True)
        self.frame_provider = frame_provider
        self.source_name = "Spout" if isinstance(frame_provider, SpoutCapture) else "BitBlt"
        self.resolver = ChartResolver(project_root, app_cfg.get("infnotebook_dir", "infnotebook"))
        fetch_cfg = self.cfg.get("auto_fetch") or {}
        self.fetch_enabled = fetch_cfg.get("textage_enabled", DEFAULT_CONFIG["auto_fetch"]["textage_enabled"]) is True
        self.fetched.connect(self._reload_chart, Qt.ConnectionType.QueuedConnection)
        def seconds(key, default):
            value = fetch_cfg.get(key) if isinstance(fetch_cfg, dict) else None
            return value if type(value) in (int, float) and 0 < value < float("inf") else default

        self.fetcher = TextageAutoFetcher(project_root, self.fetched.emit,
                                          debounce_sec=seconds("debounce_sec", 0.6),
                                          cooldown_sec=seconds("cooldown_sec", 1.0))
        self.fetch_retry = QTimer(self)
        self.fetch_retry.setSingleShot(True)
        self.fetch_retry.setTimerType(Qt.TimerType.PreciseTimer)
        self.fetch_retry.timeout.connect(self._request_chart)
        self.selecting = False
        self.chart = ChartData("")
        self.source = "none"
        self.recognition_error = None
        try:
            self.bridge = SpRecognitionBridge(
                project_root=project_root,
                infnotebook_dir=str(app_cfg.get("infnotebook_dir", "infnotebook")),
            )
        except Exception as exc:
            bug_logger.record("recognition")
            self.bridge = None
            self.recognition_error = type(exc).__name__

        legacy = self.cfg.get("right_panel")
        self.loop_enabled = loop_cfg.get("enabled") is True and legacy not in ("cpi", "radar")
        selected = disp_cfg.get("selected_items")
        if legacy in ("cpi", "radar"):
            selected = ["notes_radar" if legacy == "radar" else "clear_rate"]
        elif selected is None and self.loop_enabled:
            # Earlier versions enabled the three original pages implicitly.
            selected = ["clear_rate", "rival_score", "score_class"]
        self.selected_items = [k for k in PANEL_NAMES if isinstance(selected, list) and k in selected]
        if not any(k in self.selected_items for k in ("clear_rate", "notes_radar")):
            self.selected_items.insert(0, "clear_rate")
        self.current_index = 0

        self._last_obs_chart = None
        self._obs_confirmed = None
        self._obs_outside_select = False
        self._setup_window_flags(ov_cfg)
        self._build_ui()
        self._worker = None
        self._busy = self._stopped = False
        self._auto_hidden = False
        self._discard_result = False
        self._select_lost = None
        self._select_active = False
        self.capture_status = (f"{self.source_name}: 待機中", "#f3c878")
        if self.bridge is not None and (issubclass(type(frame_provider), SpoutCapture)
                or frame_provider is capture_informations or frame_provider is not None
                and getattr(frame_provider, "capture_once", False) is True):
            self.observed.connect(self._receive_current, Qt.ConnectionType.QueuedConnection)
            self.row_changed.connect(self._row_current, Qt.ConnectionType.QueuedConnection)
            QApplication.instance().aboutToQuit.connect(self._stop_capture)
            self._start_receiver()
        self._refresh_song()
        self._refresh_panel()

        self.recog_timer = QTimer(self)
        if self.always_on_top and not self.capture_mode:
            QTimer.singleShot(0, self._maintain_topmost)
        self.recog_timer.timeout.connect(self._refresh_song)
        self.recog_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.recog_timer.start(80 if self.capture_mode else 500)
        self.window_guard = QTimer(self)
        if self.capture_mode:
            self.window_guard.timeout.connect(self._check_window)
            self.window_guard.start(75)

        self.loop_timer = QTimer(self)
        self.loop_timer.timeout.connect(self._next_item)
        seconds = max(1, min(60, int(float(loop_cfg.get("interval_sec", 5)))))
        self.loop_timer.setInterval(seconds * 1000)
        self._restart_loop()
        self.obs_server = None
        self.obs_timer = QTimer(self)
        self.obs_timer.timeout.connect(self._publish_obs)
        QApplication.instance().aboutToQuit.connect(self._stop_obs)
        enabled, port = obs_server.options(self.cfg)
        if enabled:
            try:
                self._set_obs(self._obs_candidate(True, port))
            except (OSError, RuntimeError):
                bug_logger.record("obs")
                QTimer.singleShot(0, lambda: QMessageBox.warning(
                    None, "OBS連携", f"ポート {port} を使用できません。OBS連携で変更してください。"))

    def _obs_candidate(self, enabled, port):
        if not enabled:
            return None
        if self.obs_server is not None and self.obs_server.port == port:
            return self.obs_server
        return obs_server.Server(port)

    def _set_obs(self, server):
        old, self.obs_server = self.obs_server, server
        if server is None:
            self.obs_timer.stop()
        else:
            self._publish_obs()
            self.obs_timer.start(100)
        if old is not None and old is not server:
            old.close()

    def _stop_obs(self):
        self._set_obs(None)

    def _publish_obs(self):
        if self.obs_server is None:
            return
        display = obs_server.display_mode(self.cfg)
        active = not (self.manual_hidden or self._stopped or self._auto_hidden)
        if self.capture_mode:
            expired = self._selection_expired()
            in_select = self._select_active and not expired
            playing = expired and self._obs_outside_select and self._obs_confirmed is not None
        else:
            in_select = self.isVisible() and not self.isMinimized()
            playing = False
        visible = active and ((in_select and display != "play") or (playing and display != "select"))
        selecting = self.selecting or self.title_stack.currentWidget() is self.wait_title
        preview = obs_server.preview_enabled(self.cfg)
        if preview:
            visible, selecting = True, False
            state = dict(self._last_obs_chart or obs_server.sample())
        elif playing:
            selecting = False
            state = dict(self._obs_confirmed)
        else:
            state = self._obs_chart()
            if selecting:
                state["title"] = "SELECTING..."
        state["right_panel"] = self.right_panel
        if self.right_panel == "cpi":
            state["radar"] = None
        elif not state.get("radar"):
            state["radar"] = self._radar_state if state.get("title") == self.chart.songname else None
        state.update(visible=visible, preview_mode=preview, display_mode=display, theme=self.theme,
                     opacity=self.cfg.get("overlay", {}).get("opacity", 0.92),
                     mode="hidden" if not visible else "selecting" if selecting else "normal",
                     play_side=self.lane_graph.play_side,
                     countdown_text=self.countdown.text() if selecting else "")
        self.obs_server.publish(state)

    def _confirmed_obs_chart(self, title, difficulty):
        if (title, difficulty) != (self.chart.songname, self.chart.difficulty):
            return None
        if not (self.density_graph.values or self.chart.total_notes is not None):
            return None
        return self._obs_chart()

    def _obs_chart(self):
        c = self.chart
        graph = self.density_graph
        return dict(
            right_panel=self.right_panel, radar=self._radar_state,
            title=c.songname or "---",
            difficulty=c.difficulty, level=c.level, version=c.version,
            diff_color=self.theme["diff_colors"].get(c.difficulty, self.theme["text_color"]),
            bpm_text=self.bpm_label.text(), footer=self.footer_label.text(),
            total_notes=c.total_notes, density=graph.values, scratch_density=graph.scratch,
            bpm_series=graph.tempos, lane_counts=c.lane_counts or {},
            cpi=(c.cpi or {}) if c.level == 12 else {})

    def _panel_pages(self):
        # Preserve legacy custom pages outside the CPI/radar cycle.
        if "notes_radar" in self.selected_items:
            return [k for k in ("clear_rate", "notes_radar") if k in self.selected_items]
        return self.selected_items

    @property
    def right_panel(self):
        return "radar" if self._panel_pages()[self.current_index if self.loop_enabled else 0] == "notes_radar" else "cpi"

    def _restart_loop(self):
        if self.loop_enabled and len(self._panel_pages()) > 1:
            self.loop_timer.start()
        else:
            self.loop_timer.stop()

    def set_play_side(self, side):
        side = normalize_side(side)
        if side != self.lane_graph.play_side:
            save_setting(self.project_root, ("play_side",), side)
            self.cfg["play_side"] = side
            self._place_lanes(side)

    def _place_lanes(self, side):
        self.lane_graph.set_play_side(side)
        for name, frame in self.lane_frames.items():
            active = side == name
            edge = self.theme["accent_color"] if active else "#30394A"
            frame.setStyleSheet(f"QFrame#laneBox {{background: #101522; border: 1px solid {edge};}}")
            self.lane_labels[name].setStyleSheet(f"color: {edge if active else '#8390A5'};")
        self.lane_frames[side].layout().addWidget(self.lane_graph)
        self.lane_graph.show()

    def _setup_window_flags(self, ov_cfg: dict) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if self.always_on_top:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        if ov_cfg.get("no_activate", True):
            flags |= Qt.WindowType.WindowDoesNotAcceptFocus
        if ov_cfg.get("click_through", True):
            flags |= Qt.WindowType.WindowTransparentForInput

        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setWindowOpacity(float(ov_cfg.get("opacity", 0.92)))

        pos = self.cfg.get("display", {}).get("position")
        self.display_position = DEFAULT_CONFIG["display"]["position"].copy()
        if isinstance(pos, dict):
            for axis in self.display_position:
                value = pos.get(axis)
                if type(value) is int and -32768 <= value <= 32767:
                    self.display_position[axis] = value
        self.move(self.display_position["x"], self.display_position["y"])
        size = DEFAULT_CONFIG["overlay"]["position"]
        self.setFixedSize(size["width"], size["height"])

    def showEvent(self, event):
        super().showEvent(event)
        self.move(self.display_position["x"], self.display_position["y"])

    def _maintain_topmost(self) -> None:
        if (QApplication.platformName() != "windows" or not self.isVisible()
                or self.isMinimized()):
            return
        try:
            import ctypes as c
            from ctypes import wintypes as w

            user = c.WinDLL("user32", use_last_error=True)
            get_style = user.GetWindowLongW
            get_style.argtypes = (w.HWND, c.c_int)
            get_style.restype = w.LONG
            set_style = user.SetWindowLongW
            set_style.argtypes = (w.HWND, c.c_int, w.LONG)
            set_style.restype = w.LONG
            position = user.SetWindowPos
            position.argtypes = (w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)
            position.restype = w.BOOL

            GWL_EXSTYLE = -20
            WS_EX_TRANSPARENT, WS_EX_LAYERED, WS_EX_NOACTIVATE = 0x20, 0x80000, 0x08000000
            HWND_TOPMOST = -1
            SWP_NOMOVE, SWP_NOSIZE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 2, 1, 0x10, 0x40
            hwnd = int(self.winId())
            c.set_last_error(0)
            style = get_style(hwnd, GWL_EXSTYLE)
            if not style and c.get_last_error():
                return
            required = WS_EX_TRANSPARENT | WS_EX_LAYERED | WS_EX_NOACTIVATE
            if style & required != required:
                c.set_last_error(0)
                if not set_style(hwnd, GWL_EXSTYLE, style | required) and c.get_last_error():
                    return
            # Windows sets WS_EX_TOPMOST via SetWindowPos, even when reasserting Z-order.
            position(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                     SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
        except OSError:
            return  # Retry on the next recognition tick.

    def _build_ui(self) -> None:
        theme = self.theme
        font_family = theme["font_family"]
        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)

        self.card = QFrame()
        self.card.setObjectName("overlayCard")
        self.card.setStyleSheet(
            f"""
            QFrame#overlayCard {{
                background-color: {theme['bg_rgba']};
                border: 1px solid {theme['border_rgba']};
                border-radius: {theme['border_radius_px']}px;
            }}
            QLabel {{
                border: none;
                background: transparent;
                color: {theme['text_color']};
            }}
            """
        )
        root_layout.addWidget(self.card)

        split = QHBoxLayout(self.card)
        split.setContentsMargins(12, 8, 12, 8)
        split.setSpacing(12)
        layout = QVBoxLayout()
        layout.setSpacing(3)
        split.addLayout(layout, 1)
        header = QHBoxLayout()
        heading = QLabel("MUSIC DATA")
        heading.setStyleSheet(f"color: {theme['accent_color']}; font: bold 12px;")
        header.addWidget(heading)
        self.badge_label = QLabel("SP")
        self.badge_label.setFont(QFont(font_family, 10, QFont.Weight.Bold))
        self.badge_label.setStyleSheet(
            f"background-color: {theme['badge_bg']}; color: {theme['badge_fg']}; "
            "padding: 2px 8px; border-radius: 4px;"
        )
        self.title_label = MarqueeTitle("NO SONG DETECTED")
        self.title_label.setTextFormat(Qt.TextFormat.PlainText)
        self.title_label.setFont(QFont(font_family, 14, QFont.Weight.Bold))

        self.diff_label = QLabel("")
        self.diff_label.setFont(QFont(font_family, 11, QFont.Weight.Bold))

        header.addWidget(self.badge_label)
        self.title_stack = QStackedLayout()
        self.title_stack.addWidget(self.title_label)
        header.addLayout(self.title_stack, 1)
        self.wait_title = QLabel("SELECTING...")
        wait_font = self.title_label.font()
        wait_font.setPixelSize(17)
        self.wait_title.setFont(wait_font)
        self.wait_title.setStyleSheet("color: #77D9E9;")
        self.wait_title.setFixedWidth(148)
        self.wait_title.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.countdown = QLabel()
        timer_font = QFont("Consolas", 12, QFont.Weight.Bold)
        timer_font.setPixelSize(15)
        self.countdown.setFont(timer_font)
        self.countdown.setStyleSheet("color: #77D9E9;")
        self.countdown.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.countdown.setFixedWidth(68)
        self.countdown.hide()
        for label, sample in ((self.wait_title, "SELECTING..."), (self.countdown, "00.0sec")):
            font = label.font()
            while label.fontMetrics().horizontalAdvance(sample) > label.width() - 2 and font.pixelSize() > 8:
                font.setPixelSize(font.pixelSize() - 1)
                label.setFont(font)
        self.title_stack.addWidget(self.wait_title)
        header.addWidget(self.countdown)
        self._last_fetch_status = None
        self.fetch_display = QTimer(self)
        self.fetch_display.timeout.connect(self._sync_fetch_display)
        self.fetch_display.start(50)
        self.title_label.setMinimumWidth(0)
        layout.addLayout(header)
        details = QHBoxLayout()
        details.setSpacing(10)
        self.version_label = QLabel("---")
        self.version_label.setMinimumWidth(0)
        self.version_label.setTextFormat(Qt.TextFormat.PlainText)
        self.version_label.setFont(QFont(font_family, 10))
        self.version_label.setStyleSheet(f"color: {theme['muted_color']};")
        details.addWidget(self.diff_label)
        details.addWidget(self.version_label, 1)
        layout.addLayout(details)

        self.bpm_label = QLabel()
        self.bpm_label.setStyleSheet("color: #71EB99; font: bold 13px;")
        details.addWidget(self.bpm_label)

        upper = QHBoxLayout()
        upper.setSpacing(8)
        totals = QVBoxLayout()
        totals.setSpacing(0)
        caption = QLabel("TOTAL NOTES")
        caption.setStyleSheet(f"color: {theme['muted_color']}; font: bold 11px;")
        self.total_label = QLabel()
        self.total_label.setStyleSheet("font: bold 26px;")
        totals.addStretch()
        for label in (caption, self.total_label):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            totals.addWidget(label)
        totals.addStretch()
        upper.addLayout(totals)
        self.density_graph = DensityGraph(theme)
        self.density_graph.setFixedHeight(84)
        upper.addWidget(self.density_graph, 1)
        layout.addLayout(upper)

        lanes = QHBoxLayout()
        lanes.setSpacing(8)
        self.lane_frames = {}
        self.lane_labels = {}
        for i, side in enumerate(("1P", "2P"), 1):
            column = QVBoxLayout()
            column.setSpacing(1)
            frame = self.lane_frames[side] = QFrame()
            frame.setObjectName("laneBox")
            QVBoxLayout(frame).setContentsMargins(2, 1, 2, 1)
            column.addWidget(frame, 1)
            label = self.lane_labels[side] = QLabel(f"PLAYER 0{i} LANE")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setFont(QFont(font_family, 8, QFont.Weight.Bold))
            column.addWidget(label)
            lanes.addLayout(column, 1)
        layout.addLayout(lanes, 1)
        self.lane_graph = LaneGraph(theme)
        self._place_lanes(self.cfg["play_side"])

        panel = QFrame()
        panel.setObjectName("statsPanel")
        panel.setFixedWidth(200)
        panel.setStyleSheet("QFrame#statsPanel {background: #141D2D; border-radius: 6px;}")
        split.addWidget(panel)
        stats = QVBoxLayout(panel)
        stats.setContentsMargins(10, 10, 10, 10)
        self.item_title = QLabel(notes_radar.HEADER)
        self.item_title.setFont(QFont(font_family, 10, QFont.Weight.Bold))
        self.item_title.setStyleSheet(f"color: {theme['accent_color']};")
        stats.addWidget(self.item_title)

        self.item_body = QLabel("")
        self.item_body.setMinimumWidth(0)
        self.item_body.setStyleSheet("font-size: 13px;")
        self.item_body.setTextFormat(Qt.TextFormat.PlainText)
        self.item_body.setWordWrap(True)
        stats.addWidget(self.item_body, 1)
        self.cpi_panel = QWidget()
        grid = QGridLayout(self.cpi_panel)
        grid.setContentsMargins(0, 2, 0, 2)
        grid.setColumnStretch(1, 1)
        self.cpi_rows = {}
        colors = ("#4CE87A", "#4DB8FF", "#FF5555", "#FFD24D", "#E070FF")
        for row, (key, color) in enumerate(zip(CPI_KEYS, colors)):
            name, value = QLabel(key.upper()), QLabel()
            value.setMinimumWidth(0)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            for col, label in enumerate((name, value)):
                label.setTextFormat(Qt.TextFormat.PlainText)
                label.setStyleSheet(f"color: {color}; font: bold {13 + col * 2}px;")
                grid.addWidget(label, row, col)
            self.cpi_rows[key] = (name, value)
        stats.addWidget(self.cpi_panel, 1)
        self.radar_panel = QWidget()
        layout = QGridLayout(self.radar_panel)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setVerticalSpacing(0)
        layout.setHorizontalSpacing(2)
        layout.setColumnStretch(1, 1)
        self.radar_names = []
        self.radar_rows = []
        for i, (axis, color) in enumerate(zip(notes_radar.AXES, notes_radar.COLORS)):
            name, value = QLabel(axis), QLabel()
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            for col, label in enumerate((name, value)):
                label.setStyleSheet(f"color: {color}; font: bold {13 + col * 2}px;")
                label.ensurePolished()
                if label.fontMetrics().horizontalAdvance("200.00" if col else "★SCRATCH") > 88:
                    label.setStyleSheet(f"color: {color}; font: bold {12 + col * 2}px;")
                layout.addWidget(label, i, col)
            self.radar_names.append(name)
            self.radar_rows.append(value)
        self.radar_empty = QLabel("NO DATA")
        self.radar_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.radar_empty.setStyleSheet("font: bold 16px;")
        layout.addWidget(self.radar_empty, 0, 0, 6, 2)
        stats.addWidget(self.radar_panel, 1)
        self._radar_chart = None
        self._radar_state = None
        self.item_title.setTextFormat(Qt.TextFormat.PlainText)
        self.footer_label = QLabel("")
        self.footer_label.setMinimumWidth(0)
        self.footer_label.setFont(QFont(font_family, 9))
        self.footer_label.setStyleSheet(f"color: {theme['muted_color']};")
        stats.addWidget(self.footer_label)

    def _check_window(self):
        # Independent of OCR latency and the selection-loss grace period.
        watch_obs = self.obs_server is not None and obs_server.display_mode(self.cfg) != "select"
        if (self.isVisible() or watch_obs) and not self._stopped:
            if self._window_active() and self._selection_expired():
                self._select_active = False
                self.hide()

    def _selection_expired(self):
        # With the 75 ms window guard this hides within 420–495 ms.
        return self._select_lost is not None and monotonic() - self._select_lost >= 0.42

    def _window_active(self):
        try:
            active = game_window_visible()
        except Exception:
            active = False
        if not active:
            self.hide()
            self._select_active = False
            self._select_lost = None
            if self._busy:
                self._discard_result = True
            if not self._auto_hidden:
                self.fetch_retry.stop()
                self.fetcher.cancel()
                if self.bridge is not None:
                    self.bridge.invalidate()
        self._auto_hidden = not active
        return active

    def sync_visibility(self):
        if self.capture_mode:
            active = self._window_active()
            if not active or self._selection_expired():
                self._select_active = False
            self.setVisible(active and self._select_active and not self.manual_hidden)
            if not active and self.source_name != "Spout":
                self.capture_status = (f"{self.source_name}: 未起動・最小化のため非表示", "#f3c878")
                self.status_changed.emit()
            if not active:
                return False
        if self.always_on_top and self.isVisible():
            self._maintain_topmost()
        return True

    def toggle_visibility(self):
        if self.capture_mode:
            self.manual_hidden = not self.manual_hidden
            self.sync_visibility()
            self.status_changed.emit()
        else:
            self.setVisible(not self.isVisible())

    def _reload_chart(self, song):
        if (self._stopped or self._auto_hidden or self.chart.songname != song
                or self.fetcher.pending != (chart_key(song), self.chart.difficulty, self.fetch_enabled)):
            return
        self._refresh_db()
        self.chart = self.resolver.resolve(song, "SP", self.chart.difficulty, self.chart.level)
        self.source = self.chart.source
        self._refresh_panel()
        if self._select_active and not self.selecting:
            self._obs_confirmed = self._confirmed_obs_chart(song, self.chart.difficulty)
        self._sync_fetch_display()
        self.status_changed.emit()

    def _refresh_db(self):
        # The worker only changes song_db. Keep the loaded musictable and CPI data.
        try:
            db = json.loads(self.fetcher.db.read_bytes())
            if isinstance(db, dict):
                self.resolver.db = db
        except (OSError, ValueError):
            pass

    def _sync_fetch_display(self):
        status, seconds = self.fetcher.display_state()
        active = (self.fetch_enabled and status.startswith("待機中（")
                  and seconds is not None and seconds > 0 and not self.selecting
                  and not self._auto_hidden and not self.chart.density)
        self.countdown.setText(countdown_text(seconds) if active else "")
        waiting = (self.fetch_enabled and not self.chart.density and
                   status.startswith(("待機中（", "取得中:", "解析中:")))
        label = self.wait_title if self.selecting or waiting else self.title_label
        if self.title_stack.currentWidget() is not label:
            self.countdown.setVisible(label is self.wait_title)
            self.title_stack.setCurrentWidget(label)
        if status != self._last_fetch_status:
            self._last_fetch_status = status
            self.status_changed.emit()

    def _request_chart(self):
        if self._auto_hidden or self._stopped or self.selecting or self.chart.density:
            return
        remaining = self.fetcher.request(self.chart.songname, self.chart.difficulty, enabled=self.fetch_enabled)
        if remaining is not None and 0 < remaining <= 2147483:
            self.fetch_retry.start(int(remaining * 1000) + 1)

    def _start_receiver(self):
        generation = self._generation
        self._worker = CaptureWorker(
            self.frame_provider, self.bridge,
            lambda result, status: self.observed.emit(generation, result, status),
            lambda: self.row_changed.emit(generation))
        self._worker.start()

    def _receive_current(self, generation, result, status):
        if generation == self._generation:
            self._received(result, status)

    def _row_current(self, generation):
        if generation == self._generation:
            self._row_changed()

    def save_capture(self, mode, sender, changes=None):
        previous = capture_options(self.cfg)
        sender = sender.strip() or DEFAULT_SENDER
        self.cfg = save_settings(self.project_root, {
            **(changes or {}), ("capture", "mode"): mode,
            ("capture", "spout_sender"): sender})
        self.capture_changed.emit()
        if previous[0] == mode and (mode == "bitblt" or previous[1] == sender):
            return
        # Settings-only sessions must never start a live receiver.
        if not self.capture_mode or self._stopped or self._worker is None:
            return
        self.source_name = "Spout" if mode == "spout" else "BitBlt"
        self.capture_status = (f"{self.source_name}: 切替中", "#f3c878")
        self._generation += 1
        self._obs_confirmed = None
        self._obs_outside_select = False
        self.fetch_retry.stop()
        self.fetcher.cancel()
        self._show_selecting()
        self.status_changed.emit()
        if self._switching:
            return
        self._switching = True
        self.recog_timer.stop()
        # Let the old thread release its own GL context without blocking Qt.
        self._worker.stopping.set()
        self._worker.request.set()
        self._finish_switch()

    def _finish_switch(self):
        if self._stopped:
            return
        if self._worker.is_alive():
            QTimer.singleShot(15, self._finish_switch)
            return
        self._worker.join()
        self.frame_provider = make_provider(*capture_options(self.cfg))
        self.bridge.invalidate()
        self._busy = self._discard_result = self._switching = False
        self._start_receiver()
        self.recog_timer.start()
        self._refresh_song()

    def _stop_capture(self):
        if self._worker is not None and not self._stopped:
            self._stopped = True
            self.recog_timer.stop()
            self._worker.stop()

    def closeEvent(self, event):
        self._stop_obs()
        self.fetch_display.stop()
        self.window_guard.stop()
        self.fetch_retry.stop()
        self.fetcher.cancel()
        self._stop_capture()
        super().closeEvent(event)

    def _row_changed(self):
        if self._stopped or self._auto_hidden or self._discard_result or self.selecting:
            return
        if self.chart.songname:
            self._show_selecting()
            self.status_changed.emit()

    def _show_selecting(self):
        if self.selecting:
            return
        self.selecting = True
        self.fetch_retry.stop()
        self.fetcher.cancel()
        self.chart = ChartData("")
        self.source = "---"
        self._sync_fetch_display()
        self.title_label.clear()
        self.diff_label.setText("SEARCHING CHART...")
        self.diff_label.setStyleSheet("")
        self.version_label.setText("---")
        for _, label in self.cpi_rows.values():
            label.setText("---")
        self._refresh_panel()

    def _received(self, result, status):
        self._busy = False
        if self._stopped:
            return
        if self.capture_mode:
            active = self._window_active()
            if active and self._discard_result:
                self.bridge.invalidate()
                return
            if not active and self.source_name != "Spout":
                return
        self._apply_observation(result, status)

    def _refresh_song(self) -> None:
        if self._stopped or self._switching:
            return
        self._auto_hidden = not self.sync_visibility()
        if self._auto_hidden and self.source_name != "Spout":
            self.fetch_retry.stop()
            self.fetcher.cancel()
            return
        if self._worker is not None:
            if not self._busy:
                self._busy = True
                self._discard_result = self._auto_hidden
                self._worker.request.set()
            return
        self._apply_observation(None, "")

    def _apply_observation(self, result, status):
        self.fetch_retry.stop()
        pending = False
        selected = False
        outside_select = False
        try:
            self.capture_status = (f"{self.source_name}: 待機中", "#f3c878")
            if self.bridge is None:
                self.capture_status = (f"{self.source_name}: エラー (認識)", "#ff8787")
                return
            if self._worker is None:
                frame = self.frame_provider() if self.frame_provider is not None else None
                if self.frame_provider is None:
                    self.capture_status = ("取得モード: オフ（手動）", "#b5b5b5")
                elif self.source_name == "Spout":
                    status = self.frame_provider.status
                if frame is not None and isinstance(self.bridge, SpRecognitionBridge):
                    result = self.bridge.poll_changed(frame, self._row_changed)
                elif frame is not None or self.frame_provider is None:
                    result = self.bridge.poll(frame)
            if result is None:
                if status:
                    self.recognition_error = None
                    self.capture_status = (status, "#ff8787" if "エラー" in status else "#f3c878")
                return
            st, updated = result
            selected = st.playmode in ("SP", "DP")
            outside_select = not selected and not st.error
            self.recognition_error = st.error
            if self.source_name == "Spout":
                self.capture_status = (status, "#78dfad")
            if self.frame_provider is not None:
                self._set_capture_status(st, self._auto_hidden)
            if self._auto_hidden:
                return
            if st.selecting is True:
                self._show_selecting()
                return
            if (st.is_sp and st.songname and not st.error and
                    (updated or (st.songname, st.difficulty) != (self.chart.songname, self.chart.difficulty))):
                self._show_song(st)
            if ((self.fetch_enabled or self.capture_mode) and st.is_sp and not st.error and st.songname and st.difficulty
                    and (st.songname, st.difficulty) == (self.chart.songname, self.chart.difficulty)
                    and not self.chart.density):
                self._request_chart()
                pending = True
        except Exception as exc:
            self.recognition_error = capture_error(exc, "画面取得・表示")
            self.capture_status = (f"{self.source_name}: エラー ({self.recognition_error})", "#ff8787")
        finally:
            if self.capture_mode and not self._auto_hidden:
                # A missing frame or capture error is not evidence of gameplay.
                self._obs_outside_select = outside_select
                if selected:
                    if not st.is_sp:
                        self._obs_confirmed = None
                    elif st.songname and not st.error and not st.selecting:
                        self._obs_confirmed = self._confirmed_obs_chart(st.songname, st.difficulty)
                    self._select_lost = None
                    self._select_active = True
                elif self._select_lost is None:
                    self._select_lost = monotonic()
                if self._select_active != self.isVisible() and not self.manual_hidden:
                    self.sync_visibility()
            if not pending:
                self.fetcher.cancel()
            self._sync_fetch_display()
            self.status_changed.emit()

    def _set_capture_status(self, st, auto_hidden=False):
        if st.error:
            self.capture_status = (f"{self.source_name}: エラー ({st.error})", "#ff8787")
        elif st.playmode == "DP":
            suffix = "（直前SP保持）" if self.chart.songname else ""
            self.capture_status = (f"{self.source_name}: DP除外" + suffix, "#ffb078")
        elif st.is_sp and st.songname:
            label = "SP / オーバーレイ自動非表示" if auto_hidden else "SP"
            msg = f"Spout: 受信中 ({label})" if self.source_name == "Spout" else "BitBlt: 認識中 (SP)"
            self.capture_status = (msg, "#78dfad")
        elif st.is_sp:
            self.capture_status = (f"{self.source_name}: 曲名判定保留 (SP)", "#f3c878")

    def _show_song(self, st):
        difficulty = st.difficulty or ""
        if (st.songname, difficulty) != (self.chart.songname, self.chart.difficulty):
            self.fetch_retry.stop()
            self.fetcher.cancel()
            if (chart_key(st.songname), difficulty) in self.fetcher.done:
                self._refresh_db()
        self.chart = self.resolver.resolve(st.songname, "SP", difficulty, st.level)
        if self.selecting:
            self.selecting = False
        self.title_label.setText(st.songname)
        self.diff_label.setText(f"{difficulty or '---'} ★{self.chart.level or '---'}")
        self.version_label.setText(self.chart.version or "---")
        color = self.theme["diff_colors"].get(difficulty, self.theme["text_color"])
        style = f"color: {color};"
        if self.diff_label.styleSheet() != style:
            self.diff_label.setStyleSheet(style)
        self.source = self.chart.source
        self.current_index = 0
        self._refresh_panel()
        if hasattr(self, "loop_timer"):
            self._restart_loop()

    def _next_item(self) -> None:
        if self.loop_enabled and len(self._panel_pages()) > 1:
            self.current_index = (self.current_index + 1) % len(self._panel_pages())
            self._refresh_panel()
            self._publish_obs()

    def _has_cpi(self):
        return (self.chart.playmode == "SP" and bool(self.chart.cpi)
                and any(self.chart.cpi.get(k) is not None for k in CPI_KEYS)
                and (not self.loop_enabled or self._panel_pages()[self.current_index] == "clear_rate"))

    def _refresh_panel(self) -> None:
        c = self.chart
        if c is not self._radar_chart:
            self._radar_chart = c
            self._radar = None
        if self.right_panel == "radar" and self._radar is None and c.songname:
            entry = getattr(self.resolver, "db", {}).get(c.songname, {}).get(c.playmode, {}).get(c.difficulty) or {}
            self._radar = notes_radar.resolve(self.project_root, c.songname, c.playmode,
                                              c.difficulty or "", {**vars(c), **entry})
        key = self._panel_pages()[self.current_index if self.loop_enabled else 0]
        self.lane_graph.set_counts(self.chart.lane_counts)
        self.total_label.setText(str(self.chart.total_notes) if self.chart.total_notes is not None else "---")
        self.bpm_label.setText(f"BPM  {self.chart.bpm or '---'}")
        self.density_graph.set_density(self.chart.density, self.chart.scratch_density,
                                       self.chart.bpm_series)
        show_cpi = self.right_panel == "cpi" and self._has_cpi()
        radar = self._radar if self.right_panel == "radar" else None
        self.radar_panel.setVisible(bool(radar))
        self._radar_state = None
        if radar:
            heading = notes_radar.HEADER
            rows = notes_radar.display_rows(radar)
            self.radar_empty.setVisible(not rows)
            for label in self.radar_names + self.radar_rows:
                label.setVisible(bool(rows))
            for name, (axis, _, _) in zip(self.radar_names, rows):
                name.setText(axis)
            for label, (_, value, _) in zip(self.radar_rows, rows):
                label.setText(value)
            self._radar_state = dict(title=heading, rows=rows, no_data=not rows)
        self.cpi_panel.setVisible(show_cpi)
        self.item_body.setVisible(not show_cpi and not radar)
        if show_cpi:
            for grade, (_, label) in self.cpi_rows.items():
                value = self.chart.cpi.get(grade)
                if isinstance(value, (float, int)):
                    value = f"{value:.2f}"
                label.setText(value or "---")
        title = "CPIデータ" if key == "clear_rate" else PANEL_NAMES[key]
        if self.right_panel == "radar" and not radar:
            title = notes_radar.HEADER
            self._radar_state = dict(title=title, rows=[])
        self.item_title.setText(heading if radar else title)
        self._fit_panel_text(self.item_title, 13)
        self.item_body.setText("---" if self.selecting or self.right_panel == "radar" else panel_text(self.chart, key))
        self._update_footer(self.source)
        if self.chart.songname and (self.density_graph.values or self.chart.total_notes is not None):
            self._last_obs_chart = self._obs_chart()
            if self._obs_confirmed and self._obs_confirmed.get("title") == c.songname and self._obs_confirmed.get("difficulty") == c.difficulty:
                self._obs_confirmed = self._last_obs_chart

    @staticmethod
    def _fit_panel_text(label, pixels):
        font = label.font()
        for size in range(pixels, 5, -1):
            font.setPixelSize(size)
            label.setFont(font)
            if label.fontMetrics().horizontalAdvance(label.text()) <= 180:
                break

    def _update_footer(self, source: str) -> None:
        idx = self.current_index + 1
        total = len(self._panel_pages()) if self.loop_enabled else 1
        if not self.loop_enabled:
            idx = 1
        self.footer_label.setText(f"PAGE {idx}/{total}")
        self._fit_panel_text(self.footer_label, 12)


def capture_provider(project_root, args):
    if "--capture" not in args:
        return None
    source = make_provider(*capture_options(load_config(project_root)))
    if "--capture-dump-once" not in args:
        return source

    output = project_root / "debug_live_capture_1080p.png"
    if output.exists():
        raise SystemExit(f"Capture cancelled: {output} already exists")
    from time import monotonic

    done = False
    deadline = None
    last_mean = None

    def first_frame():
        nonlocal done, deadline, last_mean
        if done:
            return None
        if deadline is not None and monotonic() >= deadline:
            done = True
            print(f"timeout: all frames were black (last mean={last_mean:.3f})", flush=True)
            return None
        frame = source()
        if frame is None:
            return None
        # Start the retry window only after the first foreground frame.
        last_mean = float(frame.mean())
        if last_mean < 2.0:
            if deadline is None:
                deadline = monotonic() + 12.0
            return None
        done = True
        try:
            from PIL import Image
            with output.open("xb") as stream:
                Image.fromarray(frame).save(stream, "PNG")
            print(f"saved: {output} mean={last_mean:.3f}", flush=True)
        except Exception as exc:
            print(f"Capture stopped. Save failed: {type(exc).__name__}", file=sys.stderr)
        return frame

    first_frame.capture_once = True
    if isinstance(source, SpoutCapture):
        first_frame.close = source.close
    return first_frame


def main() -> None:
    project_root = runtime_root()
    bug_logger.configure(project_root if load_config(project_root)["bug_log_consent"] else None)
    try:
        _run(project_root)
    except Exception:
        bug_logger.record("startup")
        raise


def _run(project_root):
    app = QApplication(sys.argv)
    from threading import Thread
    from select_recognizer import warm_ocr
    from ocr_worker import worker
    app.aboutToQuit.connect(worker.close)
    Thread(target=warm_ocr, name="ocr-warmup", daemon=True).start()
    provider = capture_provider(project_root, sys.argv)
    win = ChartOverlayWindow(project_root, frame_provider=provider, capture_mode="--capture" in sys.argv)
    if not win.capture_mode:
        win.show()
    panel = SidePanel(win)
    panel.adjustSize()
    screen = win.screen().availableGeometry()
    panel.move(max(screen.left(), min(win.x() + win.width() + 20, screen.right() - panel.width())),
               max(screen.top() + 32, min(win.y(), screen.bottom() - panel.height() - 10)))
    panel.show()
    panel.prompt_bug_log_once()
    QTimer.singleShot(0, panel.check_updates)
    QTimer.singleShot(0, panel.sync_radar)
    QTimer.singleShot(0, panel.sync_official)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
