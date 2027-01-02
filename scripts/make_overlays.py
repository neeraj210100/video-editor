"""Build the 5 callout/spotlight overlays for edit/edl.json with PIL + ffmpeg.

Each overlay is a 1920x1080@30 RGBA .mov (qtrle) with alpha, rendered to
edit/animations/slot_<name>/render.mov. Frames are piped to ffmpeg as rawvideo.
"""
from __future__ import annotations

import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ANIM = ROOT / "edit" / "animations"

W, H, FPS = 1920, 1080, 30
SEGOE_B = "C:/Windows/Fonts/segoeuib.ttf"
SEGOE = "C:/Windows/Fonts/segoeui.ttf"

ACCENT = (108, 59, 244)
ACCENT_LIGHT = (156, 120, 255)
WHITE = (255, 255, 255)
MUTED = (178, 172, 198)
CARD_BG = (13, 10, 21, 238)


def ease_out_cubic(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def fade(t: float, t_in: float, t_out: float, d_in: float = 0.4, d_out: float = 0.35) -> float:
    """0..1 visibility envelope: fade in at t_in, fade out ending at t_out."""
    if t < t_in or t > t_out:
        return 0.0
    a = ease_out_cubic((t - t_in) / d_in) if d_in > 0 else 1.0
    b = ease_out_cubic((t_out - t) / d_out) if d_out > 0 else 1.0
    return min(a, b)


class Slot:
    def __init__(self, name: str, duration: float):
        self.name = name
        self.duration = duration
        self.dir = ANIM / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.nframes = int(round(duration * FPS))
        self.proc = subprocess.Popen(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
             "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
             "-c:v", "qtrle", "-pix_fmt", "argb", str(self.dir / "render.mov")],
            stdin=subprocess.PIPE,
        )

    def frame(self, img: Image.Image):
        self.proc.stdin.write(img.tobytes())

    def close(self):
        self.proc.stdin.close()
        rc = self.proc.wait()
        if rc != 0:
            sys.exit(f"ffmpeg failed for {self.name} (rc={rc})")
        print(f"built {self.dir / 'render.mov'} ({self.duration:.2f}s, {self.nframes} frames)")


def rounded_mask(size, rect, radius):
    m = Image.new("L", size, 0)
    d = ImageDraw.Draw(m)
    d.rounded_rectangle(rect, radius=radius, fill=255)
    return m


def spotlight_frame(rect, radius, dim_alpha, ring_alpha=255, ring_color=ACCENT_LIGHT, ring_w=5):
    """Full-frame dim layer with a transparent rounded cutout + accent ring."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, int(255 * dim_alpha)))
    cut = rounded_mask((W, H), rect, radius)
    img.putalpha(Image.composite(Image.new("L", (W, H), 0), img.getchannel("A"), cut))
    d = ImageDraw.Draw(img)
    if ring_alpha > 0:
        d.rounded_rectangle(rect, radius=radius, outline=(*ring_color, int(ring_alpha)), width=ring_w)
    return img


def fit_font(path, size):
    return ImageFont.truetype(path, size)


def draw_card(base_alpha, card_rect, draw_fn, slide=0.0, alpha=1.0):
    """Draw a card whose top-left slides by `slide` px; card is composited with alpha."""
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = card_rect
    y0 += slide
    y1 += slide
    # soft shadow
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((x0 + 6, y0 + 10, x1 + 6, y1 + 10), radius=26, fill=(0, 0, 0, 110))
    layer = Image.alpha_composite(layer, sh)
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((x0, y0, x1, y1), radius=26, fill=CARD_BG, outline=(*ACCENT, 255), width=3)
    d.rounded_rectangle((x0, y0 + 22, x0 + 10, y1 - 22), radius=5, fill=(*ACCENT, 255))
    draw_fn(d, x0, y0)
    if alpha < 1.0:
        a = layer.getchannel("A").point(lambda v: int(v * alpha))
        layer.putalpha(a)
    return Image.alpha_composite(base_alpha, layer)


def build_onekey():
    """B: ONE API KEY -> ALL LLMs, 7.2s."""
    dur = 7.2
    s = Slot("slot_b_card_onekey", dur)
    card = (360, 118, 1560, 322)
    f_title = fit_font(SEGOE_B, 60)
    f_sub = fit_font(SEGOE, 32)
    title, sub = "ONE API KEY  \u2192  ALL LLMs", "OpenRouter gives you one key for every model"
    for i in range(s.nframes):
        t = i / FPS
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        a = fade(t, 0.0, dur, 0.45, 0.35)
        if a > 0:
            slide = -34 * (1 - ease_out_cubic(t / 0.5)) if t < 0.5 else 0
            def draw(d, x0, y0):
                d.text((x0 + 44, y0 + 34), title, font=f_title, fill=WHITE)
                d.text((x0 + 46, y0 + 120), sub, font=f_sub, fill=MUTED)
            img = draw_card(img, card, draw, slide=slide, alpha=a)
        s.frame(img)
    s.close()


def build_steps():
    """C: HOW TO START: 1 LOGIN, 2 SET API KEY, 8.2s, sequential reveal."""
    dur = 8.2
    s = Slot("slot_c_card_steps", dur)
    card = (400, 104, 1520, 366)
    f_head = fit_font(SEGOE_B, 26)
    f_step = fit_font(SEGOE_B, 52)
    f_num = fit_font(SEGOE_B, 34)
    t_rev1, t_rev2 = 0.45, 4.85   # reveal times
    for i in range(s.nframes):
        t = i / FPS
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        a = fade(t, 0.0, dur, 0.45, 0.35)
        if a > 0:
            slide = -34 * (1 - ease_out_cubic(t / 0.5)) if t < 0.5 else 0
            def draw(d, x0, y0):
                d.text((x0 + 48, y0 + 26), "HOW TO START", font=f_head, fill=ACCENT_LIGHT)
                # step 1
                a1 = ease_out_cubic((t - t_rev1) / 0.45) if t >= t_rev1 else 0.0
                if a1 > 0:
                    x = x0 + 48 - 24 * (1 - a1)
                    d.rounded_rectangle((x, y0 + 78, x + 54, y0 + 132), radius=14, fill=(*ACCENT, int(255 * a1)))
                    d.text((x + 27, y0 + 105), "1", font=f_num, fill=(*WHITE, int(255 * a1)), anchor="mm")
                    d.text((x + 76, y0 + 105), "Log in to OpenRouter", font=f_step, fill=(*WHITE, int(255 * a1)), anchor="lm")
                # step 2
                a2 = ease_out_cubic((t - t_rev2) / 0.45) if t >= t_rev2 else 0.0
                if a2 > 0:
                    x = x0 + 48 - 24 * (1 - a2)
                    d.rounded_rectangle((x, y0 + 158, x + 54, y0 + 212), radius=14, fill=(*ACCENT, int(255 * a2)))
                    d.text((x + 27, y0 + 185), "2", font=f_num, fill=(*WHITE, int(255 * a2)), anchor="mm")
                    d.text((x + 76, y0 + 185), "Create an API key", font=f_step, fill=(*WHITE, int(255 * a2)), anchor="lm")
            img = draw_card(img, card, draw, slide=slide, alpha=a)
        s.frame(img)
    s.close()


def build_topup():
    """E: OPTIONAL $10 TOP-UP card, 5.6s."""
    dur = 5.6
    s = Slot("slot_e_card_topup", dur)
    card = (520, 118, 1400, 322)
    f_title = fit_font(SEGOE_B, 58)
    f_sub = fit_font(SEGOE, 32)
    title, sub = "OPTIONAL: $10 TOP-UP", "Unlocks premium models like DeepSeek"
    for i in range(s.nframes):
        t = i / FPS
        img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        a = fade(t, 0.0, dur, 0.45, 0.35)
        if a > 0:
            slide = -34 * (1 - ease_out_cubic(t / 0.5)) if t < 0.5 else 0
            def draw(d, x0, y0):
                d.text((x0 + 44, y0 + 36), title, font=f_title, fill=WHITE)
                d.text((x0 + 46, y0 + 122), sub, font=f_sub, fill=MUTED)
            img = draw_card(img, card, draw, slide=slide, alpha=a)
        s.frame(img)
    s.close()


def build_spot_models():
    """A: spotlight on the Models category tabs, 3.7s."""
    dur = 3.7
    s = Slot("slot_a_spot_models", dur)
    rect = (352, 402, 1548, 472)
    for i in range(s.nframes):
        t = i / FPS
        if t < 0.4:
            k = ease_out_cubic(t / 0.4)
            dim = 0.46 * k
            ring = 255 * k
        elif t > dur - 0.35:
            k = ease_out_cubic((dur - t) / 0.35)
            dim = 0.46 * k
            ring = 255 * k
        else:
            dim = 0.46
            # gentle breathing ring
            ring = 190 + 65 * (0.5 + 0.5 * math.sin((t - 0.4) * 2.4))
        img = spotlight_frame(rect, 22, dim, ring_alpha=ring) if dim > 0 else Image.new("RGBA", (W, H), (0, 0, 0, 0))
        s.frame(img)
    s.close()


def build_spot_credits():
    """D: spotlight on Credits panel + Add credits button, 6.2s."""
    dur = 6.2
    s = Slot("slot_d_spot_credits", dur)
    rect = (296, 380, 1888, 846)
    btn = (334, 704, 1068, 768)
    for i in range(s.nframes):
        t = i / FPS
        if t < 0.4:
            k = ease_out_cubic(t / 0.4)
            dim = 0.46 * k
            ring = 255 * k
        elif t > dur - 0.35:
            k = ease_out_cubic((dur - t) / 0.35)
            dim = 0.46 * k
            ring = 255 * k
        else:
            dim = 0.46
            ring = 255
        img = spotlight_frame(rect, 26, dim, ring_alpha=ring) if dim > 0 else Image.new("RGBA", (W, H), (0, 0, 0, 0))
        if dim > 0:
            # highlight the "Add credits" button with a pulsing accent ring
            d = ImageDraw.Draw(img)
            pulse = 0.5 + 0.5 * math.sin((t - 0.4) * 4.2) if 0.4 < t < dur - 0.35 else 0
            d.rounded_rectangle(btn, radius=8, outline=(*ACCENT_LIGHT, int(255 * (dim / 0.46))), width=5)
            if pulse > 0:
                d.rounded_rectangle((btn[0] - 8, btn[1] - 8, btn[2] + 8, btn[3] + 8), radius=12,
                                    outline=(*WHITE, int(150 * pulse)), width=3)
        s.frame(img)
    s.close()


if __name__ == "__main__":
    build_spot_models()
    build_onekey()
    build_steps()
    build_spot_credits()
    build_topup()
