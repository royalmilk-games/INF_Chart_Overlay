from pathlib import Path
import json
import cv2
import numpy as np


# make_sample_textage_sp.py と同じ SP 8レーン（px範囲）
LANE_RECTS: dict[str, tuple[int, int]] = {
    "scratch": (16, 48),
    "k1": (54, 82),
    "k2": (84, 112),
    "k3": (114, 142),
    "k4": (144, 172),
    "k5": (174, 202),
    "k6": (204, 232),
    "k7": (234, 262),
}


def run_debug_detection(
    image_path: Path | None = None,
    out_image_path: Path | None = None,
    out_json_path: Path | None = None,
) -> tuple[Path, dict]:
    root = Path(__file__).resolve().parent
    src = image_path or (root / "data" / "textage_cache" / "sample_textage_sp.png")
    out_img = out_image_path or (root / "data" / "chart_cache" / "debug_sample_textage_sp.png")
    out_json = out_json_path or (root / "data" / "chart_cache" / "debug_sample_textage_sp.json")

    img = cv2.imread(str(src))
    if img is None:
        raise FileNotFoundError(f"画像を読み込めません: {src}")

    h, w, _ = img.shape
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)

    # 背景の暗色を除外してノーツ候補を抽出（サンプル基準）
    mask = cv2.inRange(hsv, np.array([0, 40, 140]), np.array([180, 255, 255]))

    num_labels, _, stats, centroids = cv2.connectedComponentsWithStats(mask)
    debug_img = img.copy()

    lane_counts = {k: 0 for k in LANE_RECTS}
    detected_points: list[tuple[int, int, str]] = []

    for i in range(1, num_labels):
        area = int(stats[i, cv2.CC_STAT_AREA])
        bw = int(stats[i, cv2.CC_STAT_WIDTH])
        bh = int(stats[i, cv2.CC_STAT_HEIGHT])
        # CN/BSSの縦長枠や微小ノイズを除外する簡易フィルタ
        if not (6 <= area <= 450 and bw >= 3 and bh <= 20):
            continue

        cx, cy = centroids[i]
        ix, iy = int(round(cx)), int(round(cy))

        matched_lane = None
        for lane_name, (x0, x1) in LANE_RECTS.items():
            if x0 <= ix <= x1:
                matched_lane = lane_name
                lane_counts[lane_name] += 1
                break

        if matched_lane is not None:
            detected_points.append((ix, iy, matched_lane))
            # 検出点（マゼンタ）を描画
            cv2.circle(debug_img, (ix, iy), 2, (255, 0, 255), -1)

    # レーン境界線とラベルを描画
    for lane_name, (x0, x1) in LANE_RECTS.items():
        cv2.rectangle(debug_img, (x0, 0), (x1, h - 1), (0, 255, 255), 1)
        cv2.putText(
            debug_img,
            lane_name[:2],
            (x0 + 2, 14),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.35,
            (0, 255, 255),
            1,
            cv2.LINE_AA,
        )

    # 上部に集計サマリー帯を少し足して見やすくする
    header_h = 34
    canvas = np.zeros((h + header_h, w, 3), dtype=np.uint8)
    canvas[:] = (16, 16, 20)
    canvas[header_h:, :] = debug_img

    total = sum(lane_counts.values())
    summary = f"TOTAL:{total}  " + " ".join(f"{k[:2]}:{v}" for k, v in lane_counts.items())
    cv2.putText(
        canvas,
        summary[:52],
        (6, 14),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.34,
        (230, 255, 230),
        1,
        cv2.LINE_AA,
    )
    if len(summary) > 52:
        cv2.putText(
            canvas,
            summary[52:],
            (6, 28),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.34,
            (230, 255, 230),
            1,
            cv2.LINE_AA,
        )

    out_img.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(out_img), canvas):
        raise RuntimeError(f"デバッグ画像の保存に失敗しました: {out_img}")

    summary_data = {
        "source_image": str(src),
        "debug_image": str(out_img),
        "total_detected": total,
        "lane_counts": lane_counts,
    }
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(summary_data, indent=2, ensure_ascii=False), encoding="utf-8")
    return out_img, summary_data


if __name__ == "__main__":
    saved_path, info = run_debug_detection()
    print(f"Saved debug image: {saved_path}")
    print(json.dumps(info["lane_counts"], ensure_ascii=False))