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
BG, MUTED, LINE = (14, 58, 45), (160, 193, 180), (64, 106, 92)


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


def render_card(team: str, school: str, night: int, rank: int | None, of: int, mbb: float,
                when: float | None = None, season: str = "Preseason") -> bytes:
    """A quiet, solid felt-green card: the team's name first, then its rank and score. One thin red
    accent; everything else white or muted."""
    im = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(im)
    x0, right = 80, W - 80

    logo = _logo(44)
    im.paste(logo, (x0, 62), logo)
    d.text((x0 + 60, 84), "College Poker Bot League", font=serif(30), fill=WHITE, anchor="lm")
    date = time.strftime("%b %-d", time.gmtime(when)) if when else ""
    label = f"{season} · Night {night}" + (f" · {date}" if date else "")
    d.text((right, 84), label, font=sans(24), fill=MUTED, anchor="rm")

    d.rectangle([x0, 196, x0 + 56, 200], fill=RED)
    name, nf = _fit(d, team, serif, 96, 48, right - x0)
    d.text((x0 - 2, 300), name, font=nf, fill=WHITE, anchor="ls")
    if school:
        sch, sf = _fit(d, school, sans, 34, 24, right - x0)
        d.text((x0, 366), sch, font=sf, fill=MUTED, anchor="ls")

    base = 530
    if rank:
        big, small = f"#{rank}", f"of {of}"
    else:
        big, small = "Exhibition", "unranked"
    bf = serif(132 if len(big) <= 4 else 110 if len(big) == 5 else 80)
    d.text((x0 - 4, base), big, font=bf, fill=WHITE, anchor="ls")
    bx = x0 + d.textlength(big, font=bf) + 14
    d.text((bx, base), small, font=sans(32), fill=MUTED, anchor="ls")
    sx = bx + d.textlength(small, font=sans(32)) + 48
    d.line([sx, base - 92, sx, base], fill=LINE, width=2)
    score = f"{mbb:+.1f}"
    d.text((sx + 48, base), score, font=serif(72), fill=WHITE, anchor="ls")
    ux = sx + 48 + d.textlength(score, font=serif(72)) + 12
    d.text((ux, base), "mbb/hand", font=sans(28), fill=MUTED, anchor="ls")
    end = ux + d.textlength("mbb/hand", font=sans(28))
    site = "pokerbotleague.com"
    if end + 48 + d.textlength(site, font=sans(24)) <= right:
        d.text((right, base), site, font=sans(24), fill=MUTED, anchor="rs")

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
