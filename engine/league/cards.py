"""Shareable result card: a 1200x630 PNG for one team on one night ("Night 2: #4 of 76").

Used as the team page's preview image (og:image), so a LinkedIn or Discord link to the team page
shows it, and as a download. Brand: felt green and red, Times-style serif headings (Tinos),
Instrument Sans body. Fonts are bundled in league/fonts (Tinos: Apache 2.0, Instrument Sans: OFL).
"""
from __future__ import annotations

import io
import time
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path(__file__).resolve().parent / "fonts"
W, H = 1200, 630
FELT, FELT_DARK, RED, WHITE = (13, 92, 67), (11, 42, 33), (200, 38, 44), (255, 255, 255)
SOFT = (205, 224, 215)
MUTED = (163, 196, 182)
MEDAL = {1: (222, 184, 92), 2: (200, 208, 214), 3: (205, 140, 88)}


@lru_cache(maxsize=None)
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS / name), size)


def serif(size):
    return _font("Tinos-Bold.ttf", size)


def sans(size, bold=False):
    return _font("InstrumentSans-Bold.ttf" if bold else "InstrumentSans-Medium.ttf", size)


def _fit(d: ImageDraw.ImageDraw, text: str, make, start: int, smallest: int, width: int):
    """Largest font size (down to `smallest`) at which text fits `width`; cut with an ellipsis below that."""
    for size in range(start, smallest - 1, -2):
        f = make(size)
        if d.textlength(text, font=f) <= width:
            return text, f
    f = make(smallest)
    while text and d.textlength(text + "…", font=f) > width:
        text = text[:-1]
    return text.rstrip() + "…", f


def _logo(size: int) -> Image.Image:
    """The site's chip logo (apple-touch-icon.png, copied to league/static)."""
    return Image.open(Path(__file__).resolve().parent / "static" / "logo180.png").convert("RGBA").resize((size, size), Image.LANCZOS)


def _felt() -> Image.Image:
    """The card background: felt green with a soft light toward the rank and a fine grain (pre-rendered)."""
    return Image.open(Path(__file__).resolve().parent / "static" / "card-felt.png").convert("RGB")


def render_card(team: str, school: str, night: int, rank: int | None, of: int, mbb: float,
                when: float | None = None, season: str = "Preseason") -> bytes:
    """The team on the left (name, school, score), its rank as one big numeral on the right:
    gold, silver or bronze for the top 3, white otherwise. Small text kept to "Night N" and "of N teams"."""
    from PIL import ImageFilter
    im = _felt()
    d = ImageDraw.Draw(im)
    M = 80
    logo = _logo(40)
    im.paste(logo, (M, 64), logo)
    d.text((M + 54, 84), "College Poker Bot League", font=serif(28), fill=WHITE, anchor="lm")
    d.text((W - M, 84), f"Night {night}", font=sans(24), fill=MUTED, anchor="rm")

    col = MEDAL.get(rank, WHITE)
    if rank:
        big, small = f"#{rank}", f"of {of} teams"
        bf = serif(300 if len(big) <= 2 else 250 if len(big) == 3 else 200)
    else:
        big, small = "Exhibition", "unranked"
        bf = serif(110)
    base, rx = 486, W - M
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).text((rx, base), big, font=bf, fill=150, anchor="rs")
    glow = glow.filter(ImageFilter.GaussianBlur(30)).point(lambda v: v // 3)
    im.paste(Image.new("RGB", (W, H), tuple(int(c * 0.5) for c in col)), (0, 0), glow)
    d = ImageDraw.Draw(im)
    d.text((rx + 4, base), big, font=bf, fill=col, anchor="rs")
    d.text((rx, base + 52), small, font=sans(26), fill=MUTED, anchor="rs")

    left = rx - d.textlength(big, font=bf) - 70 - M
    name, nf = _fit(d, team, serif, 78, 36, left)
    d.text((M, 318), name, font=nf, fill=WHITE, anchor="ls")
    if school:
        sch, sf = _fit(d, school, sans, 30, 20, left)
        d.text((M, 366), sch, font=sf, fill=MUTED, anchor="ls")
    score = f"{mbb:+.1f}"
    d.text((M, base), score, font=serif(56), fill=WHITE, anchor="ls")
    d.text((M + d.textlength(score, font=serif(56)) + 12, base), "mbb/hand", font=sans(24), fill=MUTED, anchor="ls")

    buf = io.BytesIO()
    im.save(buf, "PNG", optimize=True)
    return buf.getvalue()


_CARD_CACHE: dict = {}


def card_png(**kw) -> bytes:
    key = tuple(sorted(kw.items()))
    png = _CARD_CACHE.get(key)
    if png is None:
        if len(_CARD_CACHE) > 400:
            _CARD_CACHE.clear()
        png = _CARD_CACHE[key] = render_card(**kw)
    return png


_JPG_CACHE: dict = {}


def card_jpg(**kw) -> bytes:
    """The same card as a JPEG (about 80 KB instead of 900 KB), for emails, pages and link previews."""
    key = tuple(sorted(kw.items()))
    jpg = _JPG_CACHE.get(key)
    if jpg is None:
        if len(_JPG_CACHE) > 400:
            _JPG_CACHE.clear()
        im = Image.open(io.BytesIO(card_png(**kw))).convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=82, optimize=True, progressive=True, subsampling=0)
        jpg = _JPG_CACHE[key] = buf.getvalue()
    return jpg


_WEBP_CACHE: dict = {}


def card_webp(**kw) -> bytes:
    """The card as WebP (about 35 KB) for the team page; emails and link previews use the JPEG."""
    key = tuple(sorted(kw.items()))
    out = _WEBP_CACHE.get(key)
    if out is None:
        if len(_WEBP_CACHE) > 400:
            _WEBP_CACHE.clear()
        im = Image.open(io.BytesIO(card_png(**kw))).convert("RGB")
        buf = io.BytesIO()
        im.save(buf, "WEBP", quality=82, method=6)
        out = _WEBP_CACHE[key] = buf.getvalue()
    return out
