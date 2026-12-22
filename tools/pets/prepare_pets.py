"""Prepare companion thumbnails: var/pet-renders/<id>/<expr>.png (from render_stills.mjs) -> app/static/pets/<id>/<expr>.webp.

Every expression of a species is cropped to one shared, bottom-anchored square (so the pet's feet stay on the same
line whatever it is doing); the ones with a prop (bed, bowl, book) are framed on their own. Saved as 224px WebP.

    make pets            # renders the stills from the 3D engine, then runs this
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "var" / "pet-renders"
DST = ROOT / "app" / "static" / "pets"
SPECIES = ["cat", "dog", "rabbit", "bot", "owl", "panda"]
EXPRESSIONS = ["happy", "wave", "think", "study", "celebrate", "love", "eat", "hungry", "sleep", "sad", "cry", "sick"]
SIZE, FIRM = 224, 40
PROPS = {"sleep", "eat", "study"}               # expressions that bring a bed, bowl or book
CORE = ["wave", "hungry", "sad"]                # poses without particles: they set the shared frame


def bbox(im: Image.Image) -> tuple[int, int, int, int]:
    return im.getchannel("A").point(lambda v: 255 if v > FIRM else 0).getbbox() or (0, 0, *im.size)


def square(boxes: list[tuple[int, int, int, int]]) -> tuple[int, int, int, int]:
    """One bottom-anchored square around all the boxes."""
    l, t = min(b[0] for b in boxes), min(b[1] for b in boxes)
    r, b = max(b[2] for b in boxes), max(b[3] for b in boxes)
    side = int(max(r - l, b - t) * 1.04)
    cx = (l + r) // 2
    return cx - side // 2, b + side // 50 - side, cx - side // 2 + side, b + side // 50


def main() -> int:
    for sid in SPECIES:
        ims = {e: Image.open(SRC / sid / f"{e}.png").convert("RGBA") for e in EXPRESSIONS}
        shared = square([bbox(ims[e]) for e in CORE])          # floating hearts/notes may clip; the pet never does
        out = DST / sid
        out.mkdir(parents=True, exist_ok=True)
        for e, im in ims.items():
            box = square([bbox(im)]) if e in PROPS else shared    # a bed, bowl or book gets its own frame
            im.crop(box).resize((SIZE, SIZE), Image.LANCZOS).save(out / f"{e}.webp", "WEBP", quality=88, method=6)
        print(f"{sid}: {len(ims)} expressions")
    return 0


if __name__ == "__main__":
    sys.exit(main())
