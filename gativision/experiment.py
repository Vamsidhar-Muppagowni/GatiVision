"""Reproducible CPU training and held-out end-to-end plate benchmark."""
import argparse
import json
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .vision import ALPHABET, ROOT, glyph_features, ink_mask, recognize, segment

FONTS = ["DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf", "DejaVuSans.ttf", "DejaVuSans-Bold.ttf"]


def glyph(char, font, rng):
    tile = Image.new("L", (50, 54), 255)
    ImageDraw.Draw(tile).text((25, 27), char, fill=10, font=font, anchor="mm")
    return tile.rotate(rng.uniform(-4, 4), resample=Image.Resampling.BICUBIC, fillcolor=255)


def train():
    from sklearn.neural_network import MLPClassifier

    rng = np.random.default_rng(41)
    samples, labels = [], []
    for index, char in enumerate(ALPHABET):
        for _ in range(150):
            font = ImageFont.truetype(rng.choice(FONTS), int(rng.integers(24, 44)))
            tile = glyph(char, font, rng)
            size = int(rng.integers(26, 50))
            tile = tile.resize((size, size)).filter(ImageFilter.GaussianBlur(rng.uniform(0, 0.65)))
            samples.append(glyph_features(ink_mask(tile)))
            labels.append(index)
    model = MLPClassifier(hidden_layer_sizes=(128, 64), max_iter=100, random_state=41,
                          early_stopping=True, n_iter_no_change=10)
    model.fit(np.asarray(samples), labels)
    params = {f"w{i}": w for i, w in enumerate(model.coefs_)}
    params.update({f"b{i}": b for i, b in enumerate(model.intercepts_)})
    np.savez_compressed(ROOT / "models/ocr.npz", **params)


def render(plate, rng, font_name, width):
    font = ImageFont.truetype(font_name, 34)
    out = Image.new("L", (len(plate)*32 + 8, 48), 255)
    for i, char in enumerate(plate):
        tile = glyph(char, font, rng)
        out.paste(tile.crop((10, 3, 41, 51)), (4 + i*32, 0))
    return out.resize((width, round(width * out.height / out.width)), Image.Resampling.LANCZOS)


def evaluate():
    # Same segmentation and input features for the non-neural control.
    font = ImageFont.truetype(FONTS[0], 34)
    templates = []
    for char in ALPHABET:
        tile = Image.new("L", (50, 54), 255)
        ImageDraw.Draw(tile).text((25, 27), char, fill=10, font=font, anchor="mm")
        templates.append(glyph_features(ink_mask(tile)))
    templates = np.asarray(templates)
    rows = []
    for font in [FONTS[0], "DejaVuSerif.ttf"]:
        for width in (120, 240, 360):
            rng = np.random.default_rng(2026)
            exact = accepted = wrong = baseline_exact = 0
            durations = []
            for _ in range(100):
                plate = f"{rng.choice(['KA','TS','MH','DL'])}{rng.integers(1,99):02d}" + ''.join(rng.choice(list(ALPHABET[10:]), 2)) + f"{rng.integers(10000):04d}"
                image = render(plate, rng, font, width)
                start = time.perf_counter()
                result = recognize(image)
                durations.append(1000*(time.perf_counter()-start))
                baseline = "".join(ALPHABET[np.square(templates - vector).sum(axis=1).argmin()]
                                   for vector in segment(image))
                baseline_exact += baseline == plate
                correct = result["candidate"] == plate
                exact += correct
                accepted += result["reason"] is None
                wrong += result["reason"] is None and not correct
            rows.append(dict(font=font, width_px=width, plates=100, exact=exact, template_exact=baseline_exact, accepted=accepted,
                             incorrect_accepted=wrong, median_ms=round(float(np.median(durations)), 2)))
    (ROOT / "models/benchmark.json").write_text(json.dumps(rows, indent=2) + "\n")
    render("KA01AB1234", np.random.default_rng(17), FONTS[0], 328).save(ROOT / "examples/demo.png")
    frame = Image.new("RGB", (720, 400), "#35393b")
    frame.paste(Image.open(ROOT / "examples/demo.png"), (196, 245))
    frame.save(ROOT / "examples/lane.png")
    print(json.dumps(rows, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["train", "evaluate"])
    args = parser.parse_args()
    (train if args.action == "train" else evaluate)()
