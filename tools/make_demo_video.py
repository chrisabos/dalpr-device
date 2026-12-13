"""Generate a synthetic dash-cam clip with passing plates (no real vehicles or people).

    python tools/make_demo_video.py demo/demo.mp4
"""
import sys

import cv2
import numpy as np

PLATES = ["7ABC123", "KXT4821", "BHN2047"]
FPS, W, H, SECONDS_PER_CAR = 30, 1280, 720, 3


def plate_img(text, w=300, h=150):
    img = np.full((h, w, 3), 245, np.uint8)
    cv2.rectangle(img, (4, 4), (w - 5, h - 5), (40, 40, 40), 6)
    cv2.putText(img, "CALIFORNIA", (int(w * 0.25), int(h * 0.22)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (40, 40, 160), 2)
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, 2.0, 5)
    s = min(1.0, (w - 30) / tw)
    cv2.putText(img, text, (int((w - tw * s) / 2), int(h * 0.75)), cv2.FONT_HERSHEY_DUPLEX, 2.0 * s, (20, 20, 20), 5)
    return img


def main(out):
    vw = cv2.VideoWriter(out, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
    rng = np.random.default_rng(0)
    for p in PLATES:
        plate = plate_img(p)
        for f in range(FPS * SECONDS_PER_CAR):
            frame = np.full((H, W, 3), 90, np.uint8)
            frame[H // 2:] = 60  # road
            k = f / (FPS * SECONDS_PER_CAR)
            scale = 0.6 + 0.6 * k  # car getting closer
            cw, ch = int(520 * scale), int(360 * scale)
            x0, y0 = W // 2 - cw // 2, H // 2 - ch // 3
            cv2.rectangle(frame, (x0, y0), (x0 + cw, y0 + ch), (30, 30, 120), -1)  # car body
            pw, ph = int(plate.shape[1] * scale * 0.7), int(plate.shape[0] * scale * 0.7)
            pi = cv2.resize(plate, (pw, ph))
            px, py = W // 2 - pw // 2, y0 + int(ch * 0.55)
            frame[py:py + ph, px:px + pw] = pi
            noise = rng.normal(0, 4, frame.shape).astype(np.int16)
            vw.write(np.clip(frame.astype(np.int16) + noise, 0, 255).astype(np.uint8))
        for _ in range(FPS):  # gap between cars
            frame = np.full((H, W, 3), 90, np.uint8); frame[H // 2:] = 60
            vw.write(frame)
    vw.release()


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "demo/demo.mp4")
