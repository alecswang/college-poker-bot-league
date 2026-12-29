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
    im = Image.new("RGB", (W, H), FELT)
    d = ImageDraw.Draw(im)
    # felt: a soft darker edge so the middle reads as the table
    for i in range(60):
        a = i / 60
        c = tuple(int(FELT_DARK[j] + (FELT[j] - FELT_DARK[j]) * a) for j in range(3))
        d.rectangle([i, i, W - 1 - i, H - 1 - i], outline=c)
    d.rectangle([0, 0, W, 14], fill=RED)

    x0 = 80
    logo = _logo(64)
    im.paste(logo, (x0, 62), logo)
    d.text((x0 + 82, 94), "College Poker Bot League", font=serif(38), fill=WHITE, anchor="lm")

    date = time.strftime("%b %-d", time.gmtime(when)) if when else ""
    pill = f"{season} · After Night {night}" + (f" · {date}" if date else "")
    f = sans(26, bold=True)
    pw = d.textlength(pill, font=f)
    d.rounded_rectangle([x0, 160, x0 + pw + 40, 206], radius=23, fill=RED)
    d.text((x0 + 20, 183), pill, font=f, fill=WHITE, anchor="lm")

    # left: the rank, big
    if rank:
        big, small = f"#{rank}", f"of {of} teams"
    else:
        big, small = "Exhibition", "plays every night, unranked"
    bf = serif(210 if len(big) <= 3 else 170 if len(big) == 4 else 140 if len(big) <= 5 else 92)
    d.text((x0 - 6, 430), big, font=bf, fill=WHITE, anchor="ls")
    d.text((x0, 488), small, font=sans(34), fill=SOFT, anchor="ls")

    # right: team, school, score
    rx = 560
    width = W - rx - 80
    name, nf = _fit(d, team, lambda s: sans(s, bold=True), 64, 30, width)
    d.text((rx, 300), name, font=nf, fill=WHITE, anchor="ls")
    if school:
        sch, sf = _fit(d, school, sans, 34, 24, width)
        d.text((rx, 350), sch, font=sf, fill=SOFT, anchor="ls")
    d.line([rx, 392, rx + width, 392], fill=(255, 255, 255), width=2)
    d.text((rx, 448), f"{mbb:+.1f}", font=serif(52), fill=WHITE, anchor="ls")
    sw = d.textlength(f"{mbb:+.1f}", font=serif(52))
    d.text((rx + sw + 14, 446), "mbb/hand", font=sans(26), fill=SOFT, anchor="ls")

    d.text((x0, H - 56), "6-max No-Limit Hold'em bots, every night at 2 AM PT", font=sans(24), fill=SOFT, anchor="ls")
    d.text((W - 80, H - 56), "pokerbotleague.com", font=sans(26, bold=True), fill=WHITE, anchor="rs")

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
