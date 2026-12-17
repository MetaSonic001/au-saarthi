"""Render the AU Saarthi demo video: framed screenshots, slow focus zooms, captions, crossfades -> MP4 via ffmpeg."""

import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

SHOTS = Path(sys.argv[1])
OUT = Path(sys.argv[2])
W, H, FPS = 1920, 1080, 30
FONTS = Path("C:/Windows/Fonts")
F = lambda name, size: ImageFont.truetype(str(FONTS / name), size)  # noqa: E731
ORANGE = (243, 112, 33)
WHITE = (255, 255, 255)
SOFT = (226, 214, 236)

# (file, step label, caption, focus point in screenshot px, zoom at the end)
SCENES = [
    ("01-au-home-launcher.jpg", "On AU's own website", "Saarthi lives on au.bank.in, one tap away.", (1320, 660), 1.45),
    ("02-savings-page-hint.jpg", "Page-aware", "It knows the page you are on, and what people ask there.", (1270, 590), 1.5),
    ("03-welcome-page-aware.jpg", "Banking, made easier", "Find a product, check rates, or get help. Or just ask.", (1195, 360), 1.5),
    ("04-answer-with-sources.jpg", "Grounded", "Plain-language answers, built only from AU's pages.", (1200, 290), 1.55),
    ("05-citation-highlights-faq-line.jpg", "Cited", "Tap a source: the exact line lights up on AU's page.", (620, 350), 1.35),
    ("06-fd-rate-card-sentence-chips.jpg", "Live rates", "Rates straight from AU's tables, with the date they apply from.", (1205, 300), 1.55),
    ("07-rates-page-row-highlighted.jpg", "Every number, traceable", "One click opens the rate table, at the row behind the answer.", (720, 355), 1.3),
    ("09-hinglish-maturity.jpg", "Hinglish", "Ask the way you talk. It answers the same way.", (1205, 290), 1.55),
    ("10-fd-calculator.jpg", "Plan it", "See what your money earns, at AU's real rates.", (1205, 440), 1.5),
    ("11-hindi-senior-rate.jpg", "Hindi", "Hindi, end to end, down to the buttons.", (1205, 300), 1.55),
    ("08-card-not-working-chooser.jpg", "Help that listens", "A vague problem? It asks the right question first.", (1205, 300), 1.55),
    ("12-lost-card-secure-path.jpg", "Safe by design", "Card numbers are hidden. Urgent problems go straight to official channels.", (1205, 330), 1.5),
]
SCENE_S, XFADE_S, TITLE_S, OUTRO_S = 4.4, 0.45, 3.6, 4.6


def ease(t: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, t)))


def background() -> Image.Image:
    bg = Image.new("RGB", (W, H))
    top, bot = (34, 10, 48), (74, 26, 98)
    d = ImageDraw.Draw(bg)
    for y in range(H):
        k = y / H
        d.line([(0, y), (W, y)], fill=tuple(int(top[i] + (bot[i] - top[i]) * k) for i in range(3)))
    glow = Image.new("L", (W, H), 0)
    ImageDraw.Draw(glow).ellipse((W * 0.15, -H * 0.4, W * 0.85, H * 0.7), fill=70)
    glow = glow.filter(ImageFilter.GaussianBlur(160))
    bg = Image.composite(Image.new("RGB", (W, H), (120, 60, 150)), bg, glow)
    return bg


BG = background()
CARD_W = 1560
CARD_X = (W - CARD_W) // 2
CARD_Y = 64


def card_frame(shot: Image.Image, focus, zoom: float) -> Image.Image:
    sw, sh = shot.size
    cw, ch = sw / zoom, sh / zoom
    fx, fy = focus
    x0 = min(max(fx - cw / 2, 0), sw - cw)
    y0 = min(max(fy - ch / 2, 0), sh - ch)
    card_h = round(CARD_W * sh / sw)
    return shot.resize((CARD_W, card_h), Image.LANCZOS, box=(x0, y0, x0 + cw, y0 + ch))


def rounded_mask(w: int, h: int, r: int) -> Image.Image:
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, w - 1, h - 1), r, fill=255)
    return m


def shadow_layer(w: int, h: int) -> Image.Image:
    s = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(s).rounded_rectangle((CARD_X, CARD_Y + 18, CARD_X + w, CARD_Y + h + 18), 22, fill=(8, 0, 16, 150))
    return s.filter(ImageFilter.GaussianBlur(28))


def text_center(d, y, text, font, fill):
    w = d.textlength(text, font=font)
    d.text(((W - w) / 2, y), text, font=font, fill=fill)


LABEL_F, CAP_F = F("seguisb.ttf", 26), F("seguisb.ttf", 46)


def scene_frames(i, file, label, caption, focus, zoom_end):
    shot = Image.open(SHOTS / file).convert("RGB")
    card_h = round(CARD_W * shot.height / shot.width)
    mask = rounded_mask(CARD_W, card_h, 22)
    base = BG.copy()
    base.paste(Image.alpha_composite(BG.convert("RGBA"), shadow_layer(CARD_W, card_h)).convert("RGB"))
    n = int(SCENE_S * FPS)
    for f in range(n):
        t = f / (n - 1)
        z = 1 + (zoom_end - 1) * ease((t - 0.12) / 0.88)
        frame = base.copy()
        frame.paste(card_frame(shot, focus, z), (CARD_X, CARD_Y), mask)
        d = ImageDraw.Draw(frame, "RGBA")
        a = ease(t / 0.14)
        dy = round((1 - a) * 18)
        cy = CARD_Y + card_h + 46
        lab = f"{i + 1:02d}  ·  {label.upper()}"
        lw = d.textlength(lab, font=LABEL_F)
        d.text(((W - lw) / 2, cy + dy), lab, font=LABEL_F, fill=ORANGE + (int(255 * a),))
        cw = d.textlength(caption, font=CAP_F)
        d.text(((W - cw) / 2, cy + 40 + dy), caption, font=CAP_F, fill=WHITE + (int(255 * a),))
        yield frame


def card_slide(lines, seconds):
    n = int(seconds * FPS)
    for f in range(n):
        t = f / (n - 1)
        frame = BG.copy()
        d = ImageDraw.Draw(frame, "RGBA")
        for k, (y, text, font, fill) in enumerate(lines):
            a = ease((t - 0.08 * k) / 0.22)
            col = fill + (int(255 * a),)
            w = d.textlength(text, font=font)
            d.text(((W - w) / 2, y + round((1 - a) * 22)), text, font=font, fill=col)
        yield frame


def title():
    return card_slide(
        [
            (350, "AU Saarthi", F("seguibl.ttf", 132), WHITE),
            (540, "Ask anything about AU. Get answers you can check.", F("segoeuisl.ttf", 50), SOFT),
            (650, "English  ·  Hindi  ·  Hinglish", F("seguisb.ttf", 40), ORANGE),
            (900, "AUreka 2026  ·  PS-01 AI Discovery", F("seguisb.ttf", 28), SOFT),
        ],
        TITLE_S,
    )


def outro():
    return card_slide(
        [
            (300, "Grounded.  Cited.  Multilingual.  Safe.", F("seguibl.ttf", 74), WHITE),
            (440, "Every answer from au.bank.in, every number one click from its source.", F("segoeuisl.ttf", 40), SOFT),
            (560, "Drop-in widget  ·  Chrome extension  ·  Admin console with kill switch", F("seguisb.ttf", 32), ORANGE),
            (900, "AU Saarthi  ·  AUreka 2026  ·  PS-01", F("seguisb.ttf", 28), SOFT),
        ],
        OUTRO_S,
    )


def all_clips():
    yield title()
    for i, s in enumerate(SCENES):
        yield scene_frames(i, *s)
    yield outro()


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT)]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    xf = int(XFADE_S * FPS)
    tail: list[Image.Image] = []
    total = 0
    for clip in all_clips():
        frames = iter(clip)
        if tail:
            for k, old in enumerate(tail):
                new = next(frames)
                p.stdin.write(Image.blend(old, new, ease((k + 1) / (xf + 1))).tobytes())
                total += 1
        buf: list[Image.Image] = []
        for fr in frames:
            buf.append(fr)
            if len(buf) > xf:
                p.stdin.write(buf.pop(0).tobytes())
                total += 1
        tail = buf
    for fr in tail:
        p.stdin.write(fr.tobytes())
        total += 1
    p.stdin.close()
    p.wait()
    print("frames", total, "seconds", round(total / FPS, 1), "->", OUT)


main()
