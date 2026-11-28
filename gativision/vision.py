"""Projection segmentation and two-hidden-layer neural OCR for single-line crops."""
import re
import string
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
ALPHABET = string.digits + string.ascii_uppercase
PATTERN = re.compile(r"[A-Z]{2}[0-9]{2}[A-Z]{1,3}[0-9]{4}")
THRESHOLD = 0.90


def ink_mask(image):
    pixels = np.asarray(image.convert("L"))
    # Otsu's split maximizes between-class variance.
    counts = np.bincount(pixels.ravel(), minlength=256).astype(float)
    weights = counts.cumsum()
    sums = (counts * np.arange(256)).cumsum()
    score = (sums[-1] * weights - sums * weights[-1]) ** 2.0
    split = score / np.maximum(weights.astype(float) * (weights[-1] - weights), 1)
    return pixels <= split.argmax()


def glyph_features(mask):
    y, x = np.nonzero(mask)
    crop = Image.fromarray(mask[y.min():y.max()+1, x.min():x.max()+1].astype("uint8") * 255)
    scale = min(16 / crop.width, 22 / crop.height)
    crop = crop.resize((max(1, round(crop.width * scale)), max(1, round(crop.height * scale))), Image.Resampling.LANCZOS)
    canvas = Image.new("L", (18, 24))
    canvas.paste(crop, ((18 - crop.width) // 2, (24 - crop.height) // 2))
    return np.asarray(canvas, dtype=np.float32).ravel() / 255


def segment(image):
    mask = ink_mask(image)
    occupied = mask.sum(axis=0) >= max(1, image.height // 32)
    edges = np.flatnonzero(np.diff(np.r_[False, occupied, False]))
    return [glyph_features(mask[:, a:b]) for a, b in edges.reshape(-1, 2)
            if mask[:, a:b].any(axis=1).sum() >= image.height * 0.30]


@lru_cache
def weights():
    with np.load(ROOT / "models/ocr.npz", allow_pickle=False) as data:
        return tuple(data[key] for key in ("w0", "b0", "w1", "b1", "w2", "b2"))


def recognize(image):
    features = segment(image)
    if not 9 <= len(features) <= 11:
        return {"candidate": "", "score": 0.0, "reason": "segmentation"}
    w0, b0, w1, b1, w2, b2 = weights()
    hidden = np.maximum(0, np.asarray(features) @ w0 + b0)
    logits = np.maximum(0, hidden @ w1 + b1) @ w2 + b2
    probs = np.exp(logits - logits.max(axis=1, keepdims=True))
    probs /= probs.sum(axis=1, keepdims=True)
    candidate = "".join(ALPHABET[i] for i in probs.argmax(axis=1))
    score = float(probs.max(axis=1).min())
    reason = ("format" if not PATTERN.fullmatch(candidate) else
              "low_score" if score < THRESHOLD else None)
    return {"candidate": candidate, "score": score, "reason": reason}


def plate_box(image):
    """Find a single light, horizontal plate against a darker vehicle body."""
    from scipy import ndimage

    gray = image.convert("L")
    preview = gray.copy()
    preview.thumbnail((640, 480))
    bright = np.asarray(preview) >= 170
    labels, _ = ndimage.label(bright)
    boxes = []
    for i, region in enumerate(ndimage.find_objects(labels), 1):
        if region is None:
            continue
        y, x = region
        w, h = x.stop - x.start, y.stop - y.start
        if h < 12 or not 2.8 <= w / h <= 9:
            continue
        if np.mean(labels[region] == i) < 0.45:
            continue
        sx, sy = gray.width / preview.width, gray.height / preview.height
        boxes.append((round(x.start*sx), round(y.start*sy), round(x.stop*sx), round(y.stop*sy)))
    return boxes[0] if len(boxes) == 1 else None


def locate(image):
    box = plate_box(image)
    return image.crop(box).convert("L") if box else None
