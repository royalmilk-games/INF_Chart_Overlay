from pathlib import Path
import cv2
import numpy as np


def generate_sample_sp_chart(out_path: Path | None = None) -> Path:
    project_root = Path(__file__).resolve().parent
    target = out_path or (project_root / "data" / "textage_cache" / "sample_textage_sp.png")

    w, h = 280, 720
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[:] = (22, 22, 28)

    # SP 8レーン（皿 + 1〜7鍵, 1P側のみ）
    lane_rects = {
        "scratch": (16, 48),
        "k1": (54, 82),
        "k2": (84, 112),
        "k3": (114, 142),
        "k4": (144, 172),
        "k5": (174, 202),
        "k6": (204, 232),
        "k7": (234, 262),
    }

    for x0, x1 in lane_rects.values():
        cv2.rectangle(img, (x0, 0), (x1, h - 1), (38, 38, 46), 1)

    for y in range(0, h, 60):
        cv2.line(img, (12, y), (w - 12, y), (90, 90, 105), 1)

    rng = np.random.default_rng(34)

    for y in range(20, h - 20, 12):
        progress = y / h
        density_prob = 0.25 + 0.55 * (progress ** 1.4)

        for name, (x0, x1) in lane_rects.items():
            if rng.random() > density_prob:
                continue

            if name == "scratch":
                color = (60, 70, 235)
                cv2.rectangle(img, (x0 + 2, y - 3), (x1 - 2, y + 3), color, -1)
            else:
                is_white = name in ("k1", "k3", "k5", "k7")
                color = (235, 235, 240) if is_white else (235, 150, 60)
                cv2.rectangle(img, (x0 + 3, y - 2), (x1 - 3, y + 2), color, -1)

    # CN/BSS検証用の縦帯
    sx0, sx1 = lane_rects["scratch"]
    cv2.rectangle(img, (sx0 + 6, 180), (sx1 - 6, 260), (50, 50, 160), 2)

    target.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(target), img):
        raise RuntimeError(f"画像の保存に失敗しました: {target}")
    return target


if __name__ == "__main__":
    saved = generate_sample_sp_chart()
    print(f"Generated: {saved}")