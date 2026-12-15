#!/usr/bin/env python3
"""Cover images for the private "History in order" feeds.

One 1400x1400 JPEG per feed in covers/<slug>.jpg, in the family's colour from the map trial.
The covers hold only the feed's name, so they are safe to publish on the public site; the feeds
point at https://kdoerfer-cloud.github.io/rest-is-history/covers/<slug>.jpg.

Usage: python3 scripts/make_covers.py        (makes a cover for every feed in .claude/feeds/gists.json)
Expected output: one file per feed (56 on 2026-12-15), about 40 KB each.
"""
import json, re, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "covers"
GISTS = ROOT / ".claude" / "feeds" / "gists.json"
MAP = ROOT / ".claude" / "spike" / "packed.html"
SIZE = 1400
FONT = "/System/Library/Fonts/Avenir Next.ttc"
SERIF = "/System/Library/Fonts/NewYork.ttf"
NATION_FAMILY = {"Ireland": "British Isles"}      # nation feeds take a family colour
OTHER = "#6b6b6b"                                   # "Everything else"


def colours():
    """Family -> colour, read from the map's FAMS list."""
    h = MAP.read_text()
    block = h[h.index("const FAMS="):h.index("];", h.index("const FAMS="))]
    return dict(re.findall(r"\['([^']+)','(#[0-9a-fA-F]{6})'\]", block))


def wrap(draw, text, font, width):
    lines, line = [], ""
    for w in text.split():
        t = (line + " " + w).strip()
        if draw.textlength(t, font=font) <= width or not line:
            line = t
        else:
            lines.append(line); line = w
    return lines + [line]


def cover(name, colour, path):
    fam, _, stream = name.partition(" – ")
    img = Image.new("RGB", (SIZE, SIZE), colour)
    d = ImageDraw.Draw(img)
    small = ImageFont.truetype(FONT, 64, index=0)
    d.text((110, 110), "THE REST IS HISTORY", font=small, fill="white")
    d.text((110, 200), "in historical order", font=ImageFont.truetype(SERIF, 72), fill="white")
    d.rectangle((110, 330, 410, 342), fill="white")
    main = stream or fam
    for size in (190, 160, 130, 110, 90):                # largest size whose block clears the header
        big = ImageFont.truetype(FONT, size, index=2)    # Avenir Next demi-bold
        lines = wrap(d, main, big, SIZE - 220)
        y = SIZE - 140 - len(lines) * int(size * 1.12)
        fits = max(d.textlength(ln, font=big) for ln in lines) <= SIZE - 220
        if fits and y - (110 if stream else 0) >= 430:
            break
    if stream:
        d.text((110, y - 110), fam.upper(), font=ImageFont.truetype(FONT, 70, index=0), fill="white")
    for ln in lines:
        d.text((110, y), ln, font=big, fill="white")
        y += int(size * 1.12)
    img.save(path, "JPEG", quality=85, optimize=True)


def main():
    cols = colours()
    feeds = json.loads(GISTS.read_text())
    OUT.mkdir(exist_ok=True)
    n = 0
    for slug, f in feeds.items():
        name = f.get("nation") if isinstance(f, dict) else slug
        fam = name.split(" – ")[0]
        colour = cols.get(fam) or cols.get(NATION_FAMILY.get(name, ""), OTHER)
        cover(name, colour, OUT / f"{slug}.jpg")
        n += 1
    print(f"{n} covers in {OUT.relative_to(ROOT)}/")


if __name__ == "__main__":
    sys.exit(main())
