"""Facebook image-post cards: page logo + post number (+ a short AI teaser, "summary").

Three styles, picked by the admin in the round-2 review (mockups B, C, D):
  b — green card: logo on top, big yellow number, summary underneath
  c — big number in front of a faded logo, summary in quotes
  d — light card: summary as the headline, number on top, small logo at the bottom
Every style works without a summary (d falls back to b, since d's headline IS the summary).

Which posts become images is decided once, at approval (choose_format), and stored in
entries.post_format so later renumbering never flips a post between text and image.
"""
import io
import os
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

_HERE = os.path.dirname(os.path.abspath(__file__))
FONT_PATH = os.path.join(_HERE, 'fonts', 'Assistant.ttf')
LOGO_PATH = os.path.join(_HERE, 'static', 'images', 'page-logo.png')

W, H = 1080, 1350          # 4:5 portrait — the most feed space Facebook gives a single image
STYLES = ('b', 'c', 'd')
GREEN, YELLOW = (0x46, 0x65, 0x29), (0xFA, 0xCA, 0x19)
OLIVE_LIGHT = (0xCC, 0xDF, 0xA0)
NAVY_BG, NAVY_TX, NAVY_MUTE, NAVY_LINE = (0xF1, 0xF4, 0xF9), (0x15, 0x24, 0x3F), (0x5A, 0x6F, 0x93), (0xD2, 0xDA, 0xE6)

MODES = ('off', 'alternate', 'all')
DEFAULT_MODE = 'alternate'


def choose_format(post_number, mode: str = DEFAULT_MODE) -> str:
    """'text' or an image style. 'alternate' = every other post is an image, and the
    image posts rotate b → c → d, so each style gets an even share for the comparison."""
    if mode not in MODES or mode == 'off' or post_number is None:
        return 'text'
    n = int(post_number)
    if mode == 'all':
        return STYLES[n % 3]
    if n % 2:
        return 'text'
    return STYLES[(n // 2) % 3]


def is_image(post_format) -> bool:
    return post_format in STYLES


@lru_cache(maxsize=64)
def _font(size: int, weight: int = 800):
    f = ImageFont.truetype(FONT_PATH, size)
    try:
        f.set_variation_by_axes([weight])
    except Exception:
        pass
    return f


@lru_cache(maxsize=8)
def _logo(size: int, alpha: float = 1.0) -> Image.Image:
    im = Image.open(LOGO_PATH).convert('RGBA')
    r = size / max(im.size)
    im = im.resize((int(im.width * r), int(im.height * r)), Image.LANCZOS)
    if alpha < 1:
        im.putalpha(im.getchannel('A').point(lambda v: int(v * alpha)))
    return im


def _text_box(d, text, f, rtl, stroke=0):
    kw = {'direction': 'rtl', 'language': 'he'} if rtl else {}
    return d.textbbox((0, 0), text, font=f, stroke_width=stroke, **kw), kw


def _center(d, y, text, f, fill, rtl=False, stroke=0, stroke_fill=None) -> int:
    box, kw = _text_box(d, text, f, rtl, stroke)
    x = (W - (box[2] - box[0])) / 2 - box[0]
    d.text((x, y - box[1]), text, font=f, fill=fill, stroke_width=stroke, stroke_fill=stroke_fill, **kw)
    return box[3] - box[1]


def _fit(d, text, size, weight, max_w, rtl=True, min_size=40):
    """Largest font ≤ size whose rendering of text fits max_w."""
    while size > min_size:
        box, _ = _text_box(d, text, _font(size, weight), rtl)
        if box[2] - box[0] <= max_w:
            break
        size -= 4
    return _font(size, weight)


def _split_two(text: str):
    """Split into two lines of similar length at a word boundary (for the d headline)."""
    words = text.split()
    if len(words) < 2:
        return [text]
    best = min(range(1, len(words)),
               key=lambda i: abs(len(' '.join(words[:i])) - len(' '.join(words[i:]))))
    return [' '.join(words[:best]), ' '.join(words[best:])]


def _block(d, y, text, size, weight, fill, max_w, gap=24) -> int:
    """Centered RTL text: one line if it fits at ≥80% of size, else two balanced lines.
    Returns the block height."""
    one = _fit(d, text, size, weight, max_w)
    lines = [text] if one.size >= size * 0.8 or len(text.split()) < 2 else _split_two(text)
    f = min((_fit(d, ln, size, weight, max_w) for ln in lines), key=lambda x: x.size)
    h = 0
    for i, ln in enumerate(lines):
        h += _center(d, y + h, ln, f, fill, rtl=True) + (gap if i < len(lines) - 1 else 0)
    return h


def render(style: str, post_number, summary: str = '') -> bytes:
    """JPEG bytes of the card for this post."""
    summary = (summary or '').strip()
    num = f'#{post_number}'
    if style == 'd' and not summary:
        style = 'b'

    if style == 'b':
        im = Image.new('RGB', (W, H), GREEN)
        d = ImageDraw.Draw(im)
        logo = _logo(600)
        top = 110 if summary else 200
        im.paste(logo, ((W - logo.width) // 2, top), logo)
        _center(d, top + 700, num, _fit(d, num, 230, 800, W - 160, rtl=False), YELLOW)
        if summary:
            _block(d, top + 970, summary, 78, 700, OLIVE_LIGHT, W - 140)

    elif style == 'c':
        im = Image.new('RGB', (W, H), GREEN)
        d = ImageDraw.Draw(im)
        logo = _logo(980, 0.22)
        im.paste(logo, ((W - logo.width) // 2, (H - logo.height) // 2 - 40), logo)
        y = 500 if summary else 560
        _center(d, y, num, _fit(d, num, 270, 800, W - 100, rtl=False), YELLOW, stroke=10, stroke_fill=GREEN)
        if summary:
            _block(d, 880, f'״{summary}״', 84, 700, (255, 255, 255), W - 140)

    elif style == 'd':
        im = Image.new('RGB', (W, H), NAVY_BG)
        d = ImageDraw.Draw(im)
        _center(d, 120, 'וידוי', _font(64, 600), NAVY_MUTE, rtl=True)
        _center(d, 210, num, _fit(d, num, 200, 800, W - 200, rtl=False), NAVY_TX)
        d.line((W / 2 - 160, 500, W / 2 + 160, 500), fill=NAVY_LINE, width=6)
        # The headline wraps by length (not only when it overflows): two big lines read better
        lines = _split_two(summary) if len(summary) > 14 else [summary]
        f = min((_fit(d, ln, 130, 800, W - 140) for ln in lines), key=lambda x: x.size)
        y = 590 if len(lines) == 2 else 660
        for ln in lines:
            y += _center(d, y, ln, f, NAVY_TX, rtl=True) + 40
        logo = _logo(260)
        im.paste(logo, ((W - logo.width) // 2, 1010), logo)
    else:
        raise ValueError(f'unknown card style {style!r}')

    buf = io.BytesIO()
    im.save(buf, 'JPEG', quality=88, optimize=True)
    return buf.getvalue()
