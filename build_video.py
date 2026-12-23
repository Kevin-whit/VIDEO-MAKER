import asyncio
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

import edge_tts
import imageio_ffmpeg
import numpy as np
import requests
from dotenv import load_dotenv
from moviepy import (
    AudioClip,
    AudioFileClip,
    CompositeVideoClip,
    ImageClip,
    VideoClip,
    VideoFileClip,
    afx,
    concatenate_audioclips,
    vfx,
)
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

WORKSPACE_ROOT = Path(__file__).resolve().parent
RENDER_VERSION = "v7"

WIDTH, HEIGHT = 1920, 1080
FPS = 30
DEFAULT_PROVIDER = "edge"
DEFAULT_VOICE = "fr-FR-HenriNeural"
DEFAULT_RATE = "+0%"
LEAD_PADDING_SEC = 0.15
END_PADDING_SEC = 0.6
AUDIO_FADE_IN_SEC = 0.03
OVERLAY_ANIM_SEC = 0.35

DEFAULT_MOTION = "ken_burns_in"
DEFAULT_TRANSITION = "slide_left"
DEFAULT_TRANSITION_DURATION = 0.4
DEFAULT_BG_MUSIC_VOLUME = 0.08

VALID_MOTIONS = {"none", "ken_burns_in", "ken_burns_out", "pan_right", "float_pulse"}
VALID_TRANSITIONS = {"none", "crossfade", "slide_left", "slide_right", "slide_up", "zoom_fade"}
FFMPEG_XFADE_MAP = {
    "crossfade": "fade",
    "slide_left": "slideleft",
    "slide_right": "slideright",
    "slide_up": "slideup",
    "zoom_fade": "zoomin",
}

BG_COLOR = (15, 23, 42)
ACCENT_COLOR = (37, 99, 235)
TEXT_COLOR = (248, 250, 252)
CARD_RADIUS = 20

_GRADIENT_BG_CACHE: Image.Image | None = None


def get_gradient_background() -> Image.Image:
    """Create a rich luminous midnight-navy/indigo tech showcase backdrop with dual ambient glows & subtle dot grid."""
    global _GRADIENT_BG_CACHE
    if _GRADIENT_BG_CACHE is not None:
        return _GRADIENT_BG_CACHE.copy()

    y = np.linspace(0.0, 1.0, HEIGHT, dtype=np.float32)[:, None]
    x = np.linspace(0.0, 1.0, WIDTH, dtype=np.float32)[None, :]

    # Deep studio midnight-navy to indigo gradient
    diag = np.clip(0.55 * y + 0.45 * x, 0.0, 1.0)
    r = 7.0 + (17.0 - 7.0) * diag
    g = 12.0 + (26.0 - 12.0) * diag
    b = 27.0 + (54.0 - 27.0) * diag

    # Ambient electric cyan-blue orb (upper-left / center-top)
    d1 = ((x - 0.28) * 1.2) ** 2 + ((y - 0.18) * 1.4) ** 2
    g1 = np.exp(-d1 * 3.4)
    r += g1 * 14.0
    g += g1 * 56.0
    b += g1 * 112.0

    # Ambient royal indigo-violet orb (lower-right)
    d2 = ((x - 0.78) * 1.15) ** 2 + ((y - 0.82) * 1.35) ** 2
    g2 = np.exp(-d2 * 3.2)
    r += g2 * 34.0
    g += g2 * 24.0
    b += g2 * 96.0

    # Soft central spotlight behind the card
    d3 = ((x - 0.5) * 1.1) ** 2 + ((y - 0.52) * 1.25) ** 2
    g3 = np.exp(-d3 * 4.5)
    r += g3 * 12.0
    g += g3 * 24.0
    b += g3 * 48.0

    arr = np.stack([np.clip(r, 0, 255), np.clip(g, 0, 255), np.clip(b, 0, 255)], axis=-1).astype(np.uint8)
    img = Image.fromarray(arr, mode="RGB").convert("RGBA")

    # Subtle architectural micro-dot grid for modern SaaS keynote texture
    grid = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(grid)
    step = 48
    for gy in range(24, HEIGHT, step):
        for gx in range(24, WIDTH, step):
            g_draw.ellipse([(gx - 1, gy - 1), (gx + 1, gy + 1)], fill=(148, 163, 184, 22))
    img = Image.alpha_composite(img, grid).convert("RGB")

    _GRADIENT_BG_CACHE = img
    return _GRADIENT_BG_CACHE.copy()


def enhance_screenshot(img: Image.Image) -> Image.Image:
    """Subtle clarity, contrast, and vibrance micro-boost so UI screenshots pop crisply."""
    out = ImageEnhance.Contrast(img).enhance(1.05)
    out = ImageEnhance.Color(out).enhance(1.06)
    out = ImageEnhance.Sharpness(out).enhance(1.16)
    return out


def get_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
        if bold
        else ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"]
    )
    for font_name in candidates:
        try:
            return ImageFont.truetype(font_name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def wrap_text(
    draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_width: int
) -> list[str]:
    words = text.split()
    lines, current = [], []
    for word in words:
        test_line = " ".join(current + [word])
        bbox = draw.textbbox((0, 0), test_line, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current.append(word)
        else:
            if current:
                lines.append(" ".join(current))
            current = [word]
    if current:
        lines.append(" ".join(current))
    return lines


def make_title_overlay(
    title: str, slide_index: int = 0, total_slides: int = 0
) -> Image.Image | None:
    if not title:
        return None
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    banner_h = 88
    # Translucent midnight glass bar
    draw.rectangle([(0, 0), (WIDTH, banner_h)], fill=(9, 15, 31, 224))
    # Subtle baseline divider
    draw.rectangle([(0, banner_h - 3), (WIDTH, banner_h)], fill=(30, 41, 59, 255))

    # Vibrant blue-to-cyan progress indicator bar along bottom of header
    progress_frac = (slide_index / total_slides) if (slide_index > 0 and total_slides > 0) else 1.0
    prog_w = max(8, int(WIDTH * min(max(progress_frac, 0.0), 1.0)))
    for x in range(0, prog_w, 4):
        frac = x / max(WIDTH, 1)
        cr = int(37 + (6 - 37) * frac)
        cg = int(99 + (182 - 99) * frac)
        cb = int(235 + (212 - 235) * frac)
        draw.rectangle([(x, banner_h - 3), (min(x + 4, prog_w), banner_h)], fill=(cr, cg, cb, 255))

    text_x = 48
    if slide_index > 0 and total_slides > 0:
        badge_text = f"{slide_index:02d} / {total_slides:02d}"
        badge_font = get_font(20, bold=True)
        bb = draw.textbbox((0, 0), badge_text, font=badge_font)
        bw = (bb[2] - bb[0]) + 28
        bh = 36
        bx0, by0 = 48, (banner_h - bh) // 2
        draw.rounded_rectangle(
            [(bx0, by0), (bx0 + bw, by0 + bh)],
            radius=18,
            fill=(37, 99, 235, 220),
            outline=(96, 165, 250, 220),
            width=1,
        )
        tx = bx0 + (bw - (bb[2] - bb[0])) // 2 - bb[0]
        ty = by0 + (bh - (bb[3] - bb[1])) // 2 - bb[1]
        draw.text((tx, ty), badge_text, font=badge_font, fill=(255, 255, 255, 255))
        text_x = bx0 + bw + 20

    font = get_font(34, bold=True)
    tb = draw.textbbox((0, 0), title, font=font)
    title_y = (banner_h - (tb[3] - tb[1])) // 2 - tb[1] - 1
    draw.text((text_x, title_y), title, font=font, fill=(248, 250, 252, 255))
    return overlay


def make_footer_overlay(footer_link: str, has_subtitles: bool = False) -> Image.Image | None:
    if not footer_link:
        return None
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font = get_font(26, bold=True)
    bbox = draw.textbbox((0, 0), footer_link, font=font)
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    pad_x = 40
    pad_y = 14
    pill_w = min(WIDTH - 96, text_w + 2 * pad_x)
    pill_h = max(56, text_h + 2 * pad_y)
    x0 = (WIDTH - pill_w) // 2
    y1 = HEIGHT - (188 if has_subtitles else 126)
    y0 = y1 - pill_h
    x1 = x0 + pill_w

    draw.rounded_rectangle(
        [(x0, y0), (x1, y1)],
        radius=pill_h // 2,
        fill=(15, 23, 42, 240),
        outline=(59, 130, 246, 255),
        width=2,
    )

    text_x = (WIDTH - text_w) // 2 - bbox[0]
    text_y = y0 + (pill_h - text_h) // 2 - bbox[1]
    draw.text((text_x, text_y), footer_link, font=font, fill=(248, 250, 252, 255))
    return overlay


def split_caption_chunks(script: str, max_chars: int = 86) -> list[str]:
    """Split narration text into readable 1-2 line caption chunks respecting punctuation."""
    clean = re.sub(r"\s+", " ", (script or "").strip())
    if not clean:
        return []

    # First split into clause-level pieces on sentence/clause boundaries
    raw_clauses = re.split(r"(?<=[.!?;:])\s+", clean)
    chunks: list[str] = []
    for clause in raw_clauses:
        clause = clause.strip()
        if not clause:
            continue
        if len(clause) <= max_chars:
            chunks.append(clause)
            continue
        # Further split long clauses gently at commas or word boundaries
        sub_parts = re.split(r"(?<=,)\s+", clause)
        buf = ""
        for part in sub_parts:
            if not buf:
                buf = part
            elif len(buf) + 1 + len(part) <= max_chars:
                buf = f"{buf} {part}"
            else:
                chunks.append(buf)
                buf = part
        if buf:
            # Final safeguard for very long comma-less segments
            words = buf.split()
            line = ""
            for w in words:
                if not line:
                    line = w
                elif len(line) + 1 + len(w) <= max_chars:
                    line = f"{line} {w}"
                else:
                    chunks.append(line)
                    line = w
            if line:
                chunks.append(line)
    return chunks


def build_caption_timeline(
    script: str, start_sec: float, speech_duration: float
) -> list[tuple[float, float, str]]:
    """Distribute caption chunks across [start_sec, start_sec + speech_duration] by speaking weight."""
    chunks = split_caption_chunks(script)
    if not chunks:
        return []

    weights = []
    for ch in chunks:
        punct_bonus = 4.0 if ch.endswith((".", "!", "?")) else (2.0 if ch.endswith((",", ";", ":")) else 0.0)
        weights.append(max(len(ch), 6) + punct_bonus)

    total_w = sum(weights) or 1.0
    timeline: list[tuple[float, float, str]] = []
    cursor = start_sec
    for ch, w in zip(chunks, weights):
        dur = speech_duration * (w / total_w)
        timeline.append((cursor, cursor + dur, ch))
        cursor += dur
    return timeline


def make_subtitle_overlay(caption_text: str) -> Image.Image:
    """Render a high-contrast broadcast-style translucent caption pill near the bottom."""
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font = get_font(28, bold=True)
    max_text_w = WIDTH - 320
    lines = wrap_text(draw, caption_text, font, max_text_w)[:2]
    if not lines:
        return overlay

    line_metrics = [draw.textbbox((0, 0), ln, font=font) for ln in lines]
    max_line_w = max((b[2] - b[0]) for b in line_metrics)
    line_h = font.size + 10
    total_text_h = len(lines) * line_h - 6

    pad_x = 32
    pad_y = 14
    box_w = min(WIDTH - 160, max_line_w + 2 * pad_x)
    box_h = total_text_h + 2 * pad_y
    x0 = (WIDTH - box_w) // 2
    y1 = HEIGHT - 50
    y0 = y1 - box_h
    x1 = x0 + box_w

    draw.rounded_rectangle(
        [(x0, y0), (x1, y1)],
        radius=16,
        fill=(8, 13, 25, 224),
        outline=(148, 163, 184, 75),
        width=1,
    )

    y = y0 + pad_y
    for ln, bbox in zip(lines, line_metrics):
        lw = bbox[2] - bbox[0]
        tx = (WIDTH - lw) // 2 - bbox[0]
        draw.text((tx, y - bbox[1]), ln, font=font, fill=(248, 250, 252, 255))
        y += line_h
    return overlay


def _format_srt_time(seconds: float) -> str:
    ms = max(0, int(round(seconds * 1000)))
    hrs, rem = divmod(ms, 3600000)
    mins, rem = divmod(rem, 60000)
    secs, msec = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{msec:03d}"


def _write_project_srt(
    srt_path: Path,
    slides: list[dict],
    durations: list[float],
    slide_transitions: list[str],
    transition_duration: float,
) -> None:
    """Export a standard .srt subtitle file synchronized to the assembled video timeline."""
    entries: list[str] = []
    cue_idx = 1
    slide_start = 0.0
    for i, (slide, dur) in enumerate(zip(slides, durations)):
        if i > 0:
            tr = slide_transitions[i] if i < len(slide_transitions) else "none"
            if tr != "none" and transition_duration > 0.0 and tr in FFMPEG_XFADE_MAP:
                xf = min(transition_duration, durations[i - 1] * 0.4, dur * 0.4)
                slide_start -= xf

        speech_dur = max(0.5, dur - LEAD_PADDING_SEC - END_PADDING_SEC)
        for st, en, text in build_caption_timeline(slide.get("script", ""), slide_start + LEAD_PADDING_SEC, speech_dur):
            entries.append(f"{cue_idx}\n{_format_srt_time(st)} --> {_format_srt_time(en)}\n{text}\n")
            cue_idx += 1
        slide_start += dur

    srt_path.write_text("\n".join(entries), encoding="utf-8")


def composite_animated_overlay(
    canvas_rgba: Image.Image,
    overlay: Image.Image | None,
    t: float,
    animate: bool,
    slide_px: int = 24,
) -> Image.Image:
    if overlay is None:
        return canvas_rgba
    if not animate or t >= OVERLAY_ANIM_SEC:
        return Image.alpha_composite(canvas_rgba, overlay)

    progress = min(max(t / OVERLAY_ANIM_SEC, 0.0), 1.0)
    eased = 1.0 - (1.0 - progress) ** 3  # smooth cubic ease-out
    y_shift = int(round(slide_px * (1.0 - eased)))

    # Scale alpha smoothly and shift vertically
    layer = overlay.copy()
    alpha = layer.getchannel("A").point(lambda a: int(a * eased))
    layer.putalpha(alpha)

    shifted = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    shifted.paste(layer, (0, y_shift))
    return Image.alpha_composite(canvas_rgba, shifted)


def render_title_banner(canvas: Image.Image, title: str) -> Image.Image:
    ov = make_title_overlay(title)
    if ov is None:
        return canvas
    return Image.alpha_composite(canvas.convert("RGBA"), ov).convert("RGB")


def render_footer_banner(canvas: Image.Image, footer_link: str, has_subtitles: bool = False) -> Image.Image:
    ov = make_footer_overlay(footer_link, has_subtitles=has_subtitles)
    if ov is None:
        return canvas
    return Image.alpha_composite(canvas.convert("RGBA"), ov).convert("RGB")


def compute_image_layout(
    src_w: int,
    src_h: int,
    has_title: bool,
    has_footer: bool,
    has_subtitles: bool = False,
) -> tuple[int, int, int, int]:
    top_margin = 104 if has_title else 40
    if has_footer and has_subtitles:
        bottom_margin = 262
    elif has_footer:
        bottom_margin = 200
    elif has_subtitles:
        bottom_margin = 172
    else:
        bottom_margin = 44
    side_margin = 52

    avail_w = WIDTH - (2 * side_margin)
    avail_h = HEIGHT - top_margin - bottom_margin

    scale = min(avail_w / src_w, avail_h / src_h)
    new_w, new_h = int(src_w * scale), int(src_h * scale)
    paste_x = (WIDTH - new_w) // 2
    paste_y = top_margin + (avail_h - new_h) // 2
    return new_w, new_h, paste_x, paste_y


def _prepare_card_assets(new_w: int, new_h: int, paste_x: int, paste_y: int) -> tuple[Image.Image, Image.Image, Image.Image]:
    """Return (bg_with_shadow_rgba, rounded_mask_L, border_overlay_rgba)."""
    bg = get_gradient_background().convert("RGBA")

    # Subtle electric cyan-blue outer ambient glow behind card
    glow_layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    g_draw = ImageDraw.Draw(glow_layer)
    g_draw.rounded_rectangle(
        [(paste_x - 4, paste_y - 4), (paste_x + new_w + 4, paste_y + new_h + 4)],
        radius=CARD_RADIUS + 4,
        fill=(56, 189, 248, 42),
    )
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=30))
    bg = Image.alpha_composite(bg, glow_layer)

    # Deep crisp drop shadow beneath rounded card
    shadow_layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(shadow_layer)
    s_draw.rounded_rectangle(
        [(paste_x, paste_y + 14), (paste_x + new_w, paste_y + new_h + 14)],
        radius=CARD_RADIUS,
        fill=(2, 6, 23, 200),
    )
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=24))
    bg_with_shadow = Image.alpha_composite(bg, shadow_layer)

    # Rounded mask for screenshot card
    mask = Image.new("L", (new_w, new_h), 0)
    m_draw = ImageDraw.Draw(mask)
    m_draw.rounded_rectangle([(0, 0), (new_w - 1, new_h - 1)], radius=CARD_RADIUS, fill=255)

    # Crisp luminous showcase rim border on top of rounded card
    border_layer = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    b_draw = ImageDraw.Draw(border_layer)
    b_draw.rounded_rectangle(
        [(paste_x, paste_y), (paste_x + new_w - 1, paste_y + new_h - 1)],
        radius=CARD_RADIUS,
        outline=(148, 163, 184, 115),
        width=2,
    )
    # Subtle bright cyan-white top edge specular highlight
    b_draw.line(
        [(paste_x + CARD_RADIUS, paste_y + 1), (paste_x + new_w - CARD_RADIUS, paste_y + 1)],
        fill=(186, 230, 253, 140),
        width=2,
    )
    return bg_with_shadow, mask, border_layer


def build_image_frame(
    media_path: Path | None,
    title: str,
    card_blocks: list[str] | None,
    out_img_path: Path,
    footer_link: str = "",
    has_subtitles: bool = False,
    slide_index: int = 0,
    total_slides: int = 0,
) -> Path:
    if media_path and media_path.exists():
        src = enhance_screenshot(Image.open(media_path).convert("RGB"))
        new_w, new_h, paste_x, paste_y = compute_image_layout(
            src.width, src.height, bool(title), bool(footer_link), has_subtitles=has_subtitles
        )
        bg_with_shadow, mask, border_layer = _prepare_card_assets(new_w, new_h, paste_x, paste_y)
        resized = src.resize((new_w, new_h), Image.Resampling.LANCZOS)
        card = bg_with_shadow.copy()
        card.paste(resized, (paste_x, paste_y), mask)
        card = Image.alpha_composite(card, border_layer)
        title_ov = make_title_overlay(title, slide_index=slide_index, total_slides=total_slides)
        if title_ov is not None:
            card = Image.alpha_composite(card, title_ov)
        footer_ov = make_footer_overlay(footer_link, has_subtitles=has_subtitles)
        if footer_ov is not None:
            card = Image.alpha_composite(card, footer_ov)
        canvas = card.convert("RGB")
    else:
        canvas = get_gradient_background()
        draw = ImageDraw.Draw(canvas)
        draw.rectangle([(0, 0), (WIDTH, 10)], fill=ACCENT_COLOR)
        draw.rectangle([(0, HEIGHT - 10), (WIDTH, HEIGHT)], fill=ACCENT_COLOR)

        blocks = card_blocks if card_blocks else ([title] if title else [])
        title_font = get_font(54, bold=True)
        sub_font = get_font(36, bold=False)

        rendered_blocks = []
        total_h = 0
        for idx, block in enumerate(blocks):
            font = title_font if idx == 0 else sub_font
            lines = wrap_text(draw, block, font, WIDTH - 240)
            block_h = len(lines) * (font.size + 16)
            rendered_blocks.append((lines, font, block_h))
            total_h += block_h + 48

        y = max(120, (HEIGHT - total_h) // 2)
        for idx, (lines, font, block_h) in enumerate(rendered_blocks):
            color = TEXT_COLOR if idx == 0 else (148, 163, 184)
            for line in lines:
                bbox = draw.textbbox((0, 0), line, font=font)
                x = (WIDTH - (bbox[2] - bbox[0])) // 2
                draw.text((x, y), line, font=font, fill=color)
                y += font.size + 16
            y += 40
        canvas = render_footer_banner(canvas, footer_link, has_subtitles=has_subtitles)

    canvas.save(out_img_path, quality=95)
    return out_img_path


def _compute_motion_box(src_w: int, src_h: int, motion: str, t: float, duration: float) -> tuple[float, float, float, float]:
    safe_dur = max(duration, 0.01)
    p = min(max(t / safe_dur, 0.0), 1.0)
    eased = 0.5 - 0.5 * np.cos(np.pi * p)

    if motion == "ken_burns_in":
        zoom = 1.0 + 0.040 * eased
        crop_w, crop_h = src_w / zoom, src_h / zoom
        x0 = (src_w - crop_w) * 0.5
        y0 = (src_h - crop_h) * 0.5
    elif motion == "ken_burns_out":
        zoom = 1.045 - 0.045 * eased
        crop_w, crop_h = src_w / zoom, src_h / zoom
        x0 = (src_w - crop_w) * 0.5
        y0 = (src_h - crop_h) * 0.5
    elif motion == "pan_right":
        zoom = 1.055
        crop_w, crop_h = src_w / zoom, src_h / zoom
        x0 = (src_w - crop_w) * eased
        y0 = (src_h - crop_h) * 0.5
    elif motion == "float_pulse":
        wave = np.sin(2.0 * np.pi * t / 6.0)
        zoom = 1.022 + 0.014 * wave
        crop_w, crop_h = src_w / zoom, src_h / zoom
        x0 = (src_w - crop_w) * 0.5
        y_drift = 0.5 + 0.18 * np.sin(2.0 * np.pi * t / 7.5)
        y0 = (src_h - crop_h) * np.clip(y_drift, 0.0, 1.0)
    else:
        return (0.0, 0.0, float(src_w), float(src_h))

    return (float(x0), float(y0), float(x0 + crop_w), float(y0 + crop_h))


def build_animated_image_clip(
    media_path: Path,
    title: str,
    footer_link: str,
    duration: float,
    motion: str,
    animate_overlays: bool,
    caption_timeline: list[tuple[float, float, str]] | None = None,
    slide_index: int = 0,
    total_slides: int = 0,
) -> VideoClip:
    """Render a rounded-card screenshot with optional camera motion, animated banners & synced subtitles."""
    has_subtitles = bool(caption_timeline)
    src = enhance_screenshot(Image.open(media_path).convert("RGB"))
    src_w, src_h = src.size
    new_w, new_h, paste_x, paste_y = compute_image_layout(
        src_w, src_h, bool(title), bool(footer_link), has_subtitles=has_subtitles
    )
    bg_with_shadow, mask, border_layer = _prepare_card_assets(new_w, new_h, paste_x, paste_y)

    title_ov = make_title_overlay(title, slide_index=slide_index, total_slides=total_slides)
    footer_ov = make_footer_overlay(footer_link, has_subtitles=has_subtitles)

    # Pre-render subtitle chunk overlays once per slide (only ~3-6 chunks)
    sub_overlays: list[tuple[float, float, Image.Image]] = []
    if caption_timeline:
        for st, en, txt in caption_timeline:
            sub_overlays.append((st, en, make_subtitle_overlay(txt)))

    # Pre-composite steady-state background + overlays for fast frames after t >= OVERLAY_ANIM_SEC
    static_resized = src.resize((new_w, new_h), Image.Resampling.LANCZOS) if motion == "none" else None

    steady_overlay = border_layer
    if title_ov is not None:
        steady_overlay = Image.alpha_composite(steady_overlay, title_ov)
    if footer_ov is not None:
        steady_overlay = Image.alpha_composite(steady_overlay, footer_ov)

    steady_static_rgba: Image.Image | None = None
    steady_static_arr: np.ndarray | None = None
    steady_sub_cache: dict[int, np.ndarray] = {}
    if motion == "none" and static_resized is not None:
        steady_static_rgba = bg_with_shadow.copy()
        steady_static_rgba.paste(static_resized, (paste_x, paste_y), mask)
        steady_static_rgba = Image.alpha_composite(steady_static_rgba, steady_overlay)
        steady_static_arr = np.asarray(steady_static_rgba.convert("RGB"))

    def _active_sub_idx(t: float) -> int:
        for s_idx, (st, en, _) in enumerate(sub_overlays):
            if st <= t <= en:
                return s_idx
        return -1

    def make_frame(t: float) -> np.ndarray:
        sub_idx = _active_sub_idx(t) if sub_overlays else -1

        if motion == "none" and steady_static_arr is not None and (not animate_overlays or t >= OVERLAY_ANIM_SEC):
            if sub_idx < 0:
                return steady_static_arr
            if sub_idx not in steady_sub_cache and steady_static_rgba is not None:
                comp = Image.alpha_composite(steady_static_rgba, sub_overlays[sub_idx][2])
                steady_sub_cache[sub_idx] = np.asarray(comp.convert("RGB"))
            return steady_sub_cache[sub_idx]

        if motion == "none" and static_resized is not None:
            card_img = static_resized
        else:
            box = _compute_motion_box(src_w, src_h, motion, t, duration)
            card_img = src.resize((new_w, new_h), Image.Resampling.BICUBIC, box=box)

        frame_rgba = bg_with_shadow.copy()
        frame_rgba.paste(card_img, (paste_x, paste_y), mask)

        if animate_overlays and t < OVERLAY_ANIM_SEC:
            frame_rgba = Image.alpha_composite(frame_rgba, border_layer)
            frame_rgba = composite_animated_overlay(frame_rgba, title_ov, t, True, slide_px=20)
            frame_rgba = composite_animated_overlay(frame_rgba, footer_ov, t, True, slide_px=24)
        else:
            frame_rgba = Image.alpha_composite(frame_rgba, steady_overlay)

        if sub_idx >= 0:
            frame_rgba = Image.alpha_composite(frame_rgba, sub_overlays[sub_idx][2])

        return np.asarray(frame_rgba.convert("RGB"))

    return VideoClip(make_frame, duration=duration)


def overlay_subtitles_on_clip(
    base_clip: VideoClip,
    caption_timeline: list[tuple[float, float, str]],
) -> CompositeVideoClip:
    """Burn timed transcription overlays onto any MoviePy clip (used for video/title-card slides)."""
    if not caption_timeline:
        return base_clip
    layers = [base_clip]
    for st, en, txt in caption_timeline:
        dur = max(0.05, en - st)
        ov_arr = np.asarray(make_subtitle_overlay(txt))
        layers.append(ImageClip(ov_arr).with_start(st).with_duration(dur))
    return CompositeVideoClip(layers, size=(WIDTH, HEIGHT))


# ---------------------------------------------------------------------------
# Multi-TTS Synthesis
# ---------------------------------------------------------------------------


async def _synthesize_edge_tts(text: str, voice: str, rate: str, out_path: Path) -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(str(out_path))


def _synthesize_elevenlabs_tts(text: str, voice_id: str, out_path: Path) -> None:
    load_dotenv(WORKSPACE_ROOT / ".env", override=True)
    api_key = os.getenv("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError(
            "ELEVENLABS_API_KEY is not set. Add your ElevenLabs API key in the Video Studio sidebar or .env file."
        )
    if not voice_id:
        raise ValueError("ElevenLabs voice_id is required.")

    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    headers = {
        "xi-api-key": api_key,
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    payload = {
        "text": text,
        "model_id": "eleven_multilingual_v2",
        "voice_settings": {
            "stability": 0.5,
            "similarity_boost": 0.75,
        },
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=60)
    if resp.status_code != 200:
        err_code = ""
        err_msg = resp.text[:300]
        try:
            err_json = resp.json().get("detail", {})
            if isinstance(err_json, dict):
                err_code = str(err_json.get("code") or err_json.get("status") or "")
                err_msg = str(err_json.get("message") or err_msg)
            elif isinstance(err_json, str):
                err_msg = err_json
        except Exception:
            pass

        if resp.status_code == 402 or "paid_plan_required" in err_code or "payment_required" in err_code:
            raise RuntimeError(
                "ElevenLabs Shared Library voices require a paid ElevenLabs plan (Starter+) via API. "
                "Pick any voice marked 'Free API · FR/EN' (My Voices — all speak natural French via eleven_multilingual_v2) or switch to Edge-TTS."
            )
        raise RuntimeError(f"ElevenLabs TTS failed (HTTP {resp.status_code}): {err_msg}")
    out_path.write_bytes(resp.content)


def _synthesize_kokoro_tts(text: str, voice: str, rate: str, out_path: Path) -> None:
    try:
        from kokoro_onnx import Kokoro  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Kokoro ONNX is not installed. Run `.\\.venv\\Scripts\\pip.exe install kokoro-onnx` "
            "and place `kokoro-v1.0.onnx` & `voices-v1.0.bin` in `assets/models/kokoro/`."
        ) from exc

    model_dir = WORKSPACE_ROOT / "assets" / "models" / "kokoro"
    model_path = Path(os.getenv("KOKORO_MODEL_PATH", str(model_dir / "kokoro-v1.0.onnx")))
    voices_path = Path(os.getenv("KOKORO_VOICES_PATH", str(model_dir / "voices-v1.0.bin")))
    if not model_path.exists() or not voices_path.exists():
        raise RuntimeError(
            f"Kokoro model weights not found. Download `kokoro-v1.0.onnx` and `voices-v1.0.bin` "
            f"from the kokoro-onnx release into `{model_dir}`."
        )

    speed = 1.0
    if rate and rate.endswith("%"):
        try:
            speed = max(0.5, min(2.0, 1.0 + float(rate[:-1]) / 100.0))
        except ValueError:
            speed = 1.0

    lang = "fr-fr" if voice.startswith("ff_") else "en-us"
    kokoro = Kokoro(str(model_path), str(voices_path))
    samples, sample_rate = kokoro.create(text, voice=voice, speed=speed, lang=lang)

    import wave

    tmp_wav = out_path.with_suffix(".wav")
    pcm = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    pcm16 = (pcm * 32767.0).astype("<i2")
    with wave.open(str(tmp_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm16.tobytes())

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run(
        [ffmpeg_exe, "-y", "-i", str(tmp_wav), "-c:a", "libmp3lame", "-b:a", "192k", str(out_path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if tmp_wav.exists():
        tmp_wav.unlink()


def _synthesize_piper_tts(text: str, voice: str, out_path: Path) -> None:
    piper_exe = shutil.which("piper")
    venv_piper = WORKSPACE_ROOT / ".venv" / "Scripts" / "piper.exe"
    if not piper_exe and venv_piper.exists():
        piper_exe = str(venv_piper)

    if not piper_exe:
        raise RuntimeError(
            "Piper TTS is not installed. Run `.\\.venv\\Scripts\\pip.exe install piper-tts` "
            "and place a `.onnx` + `.onnx.json` voice model (e.g., `fr_FR-siwis-medium.onnx`) "
            "in `assets/models/piper/`."
        )

    model_dir = WORKSPACE_ROOT / "assets" / "models" / "piper"
    candidate = model_dir / (voice if voice.endswith(".onnx") else f"{voice}.onnx")
    if not candidate.exists():
        env_model = os.getenv("PIPER_MODEL_PATH", "")
        if env_model and Path(env_model).exists():
            candidate = Path(env_model)
        else:
            raise RuntimeError(
                f"Piper voice model `{candidate.name}` not found in `{model_dir}`. "
                "Download a Piper `.onnx` + `.onnx.json` model from HuggingFace (rhasspy/piper-voices) "
                f"and place it in `{model_dir}`."
            )

    tmp_wav = out_path.with_suffix(".wav")
    subprocess.run(
        [piper_exe, "--model", str(candidate), "--output_file", str(tmp_wav)],
        input=text.encode("utf-8"),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run(
        [ffmpeg_exe, "-y", "-i", str(tmp_wav), "-c:a", "libmp3lame", "-b:a", "192k", str(out_path)],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if tmp_wav.exists():
        tmp_wav.unlink()


def find_available_piper_voice(preferred_voice: str = "") -> tuple[str | None, Path | None]:
    """Locate local Piper executable and an available `.onnx` model in `assets/models/piper/`."""
    piper_exe = shutil.which("piper")
    venv_piper = WORKSPACE_ROOT / ".venv" / "Scripts" / "piper.exe"
    if not piper_exe and venv_piper.exists():
        piper_exe = str(venv_piper)

    model_dir = WORKSPACE_ROOT / "assets" / "models" / "piper"
    if not piper_exe or not model_dir.exists():
        return piper_exe, None

    if preferred_voice:
        cand = model_dir / (preferred_voice if preferred_voice.endswith(".onnx") else f"{preferred_voice}.onnx")
        if cand.is_file():
            return piper_exe, cand

    env_model = os.getenv("PIPER_MODEL_PATH", "")
    if env_model and Path(env_model).is_file():
        return piper_exe, Path(env_model)

    models = sorted(model_dir.glob("*.onnx"), key=lambda p: (0 if p.stem.lower().startswith("fr") else 1, p.name.lower()))
    return piper_exe, (models[0] if models else None)


def synthesize_tts_to_file(
    text: str,
    provider: str,
    voice: str,
    rate: str,
    out_mp3: Path,
    offline_fallback: bool = True,
    fallback_voice: str = "",
    status_callback: Callable[[str], None] | None = None,
) -> Path:
    """Unified multi-provider TTS entry point used by build_video.py, export_pptx.py, and app.py.

    When `provider == 'edge'` fails (e.g., offline or corporate firewall blocking Edge-TTS)
    and `offline_fallback=True`, automatically falls back to a local Piper `.onnx` model if installed.
    """
    clean_text = (text or "").strip()
    if not clean_text:
        raise ValueError("Narration script cannot be empty.")

    prov = (provider or DEFAULT_PROVIDER).strip().lower()
    out_mp3.parent.mkdir(parents=True, exist_ok=True)

    if prov == "edge":
        try:
            asyncio.run(_synthesize_edge_tts(clean_text, voice or DEFAULT_VOICE, rate or DEFAULT_RATE, out_mp3))
        except Exception as edge_exc:
            if not offline_fallback:
                raise
            piper_exe, piper_model = find_available_piper_voice(fallback_voice)
            if piper_exe and piper_model is not None:
                msg = (
                    f"Edge-TTS unreachable ({type(edge_exc).__name__}); "
                    f"falling back to offline Piper voice '{piper_model.stem}'."
                )
                print(f"  [OFFLINE FALLBACK] {msg}")
                if status_callback:
                    status_callback(msg)
                _synthesize_piper_tts(clean_text, piper_model.stem, out_mp3)
            else:
                raise RuntimeError(
                    f"Edge-TTS failed ({edge_exc}) and no local Piper fallback model was found in "
                    f"`{WORKSPACE_ROOT / 'assets' / 'models' / 'piper'}`. "
                    "Check internet/firewall access or install `piper-tts` + a `.onnx` voice model for offline synthesis."
                ) from edge_exc
    elif prov == "elevenlabs":
        _synthesize_elevenlabs_tts(clean_text, voice, out_mp3)
    elif prov == "kokoro":
        _synthesize_kokoro_tts(clean_text, voice, rate or DEFAULT_RATE, out_mp3)
    elif prov == "piper":
        _synthesize_piper_tts(clean_text, voice, out_mp3)
    else:
        raise ValueError(f"Unsupported tts_provider: '{prov}'. Expected edge, elevenlabs, kokoro, or piper.")

    return out_mp3


def make_silence_clip(duration: float, nchannels: int, fps: int) -> AudioClip:
    return AudioClip(
        lambda t: np.zeros((len(t), nchannels))
        if isinstance(t, np.ndarray)
        else np.zeros(nchannels),
        duration=duration,
        fps=fps,
    )


def compute_audio_hash(script: str, provider: str, voice: str, rate: str) -> str:
    h = hashlib.sha256()
    h.update(f"{provider}|{voice}|{rate}|{script.strip()}".encode("utf-8"))
    return h.hexdigest()[:16]


def compute_slide_hash(
    slide: dict,
    media_path: Path | None,
    provider: str,
    voice: str,
    rate: str,
    effective_motion: str,
    effective_animate_overlays: bool,
    enable_subtitles: bool,
) -> str:
    h = hashlib.sha256()
    h.update(json.dumps(slide, sort_keys=True).encode("utf-8"))
    h.update(
        f"{RENDER_VERSION}|{provider}|{voice}|{rate}|{effective_motion}|{effective_animate_overlays}|{enable_subtitles}|{WIDTH}x{HEIGHT}".encode(
            "utf-8"
        )
    )
    if media_path and media_path.exists():
        stat = media_path.stat()
        h.update(f"{media_path.name}|{stat.st_size}|{stat.st_mtime_ns}".encode("utf-8"))
    return h.hexdigest()[:16]


def resolve_bg_music_path(bg_music_cfg: str | None, project_dir: Path) -> Path | None:
    if not bg_music_cfg:
        return None
    raw = Path(bg_music_cfg)
    candidates = [
        raw if raw.is_absolute() else project_dir / raw,
        WORKSPACE_ROOT / raw,
        WORKSPACE_ROOT / "assets" / "music" / raw.name,
    ]
    for cand in candidates:
        if cand.exists() and cand.is_file():
            return cand.resolve()
    raise FileNotFoundError(f"Background music file not found: {bg_music_cfg}")


def resolve_slide_motion(slide: dict, config: dict) -> tuple[str, bool]:
    """Return (effective_motion, effective_animate_overlays) for a single slide."""
    enable_animations = bool(config.get("enable_animations", config.get("ken_burns", True)))
    default_motion = str(config.get("default_motion") or DEFAULT_MOTION).strip().lower()
    if default_motion not in VALID_MOTIONS:
        default_motion = DEFAULT_MOTION
    animate_overlays = bool(config.get("animate_overlays", True))

    slide_motion = str(slide.get("motion") or "default").strip().lower()
    if slide_motion == "default":
        # Legacy per-slide ken_burns=False support
        if slide.get("ken_burns") is False:
            return "none", False
        if not enable_animations:
            return "none", False
        return default_motion, animate_overlays

    if slide_motion not in VALID_MOTIONS:
        slide_motion = "none"

    if slide_motion == "none":
        # Explicitly static camera; animate overlays only if global enable_animations & animate_overlays are on
        return "none", (enable_animations and animate_overlays)

    # Slide explicitly overrides with an active camera motion
    return slide_motion, animate_overlays


def resolve_slide_transition(slide: dict, config: dict) -> str:
    """Return effective transition entering this slide: 'none' or one of VALID_TRANSITIONS."""
    enable_transitions = bool(config.get("enable_transitions", config.get("crossfade", True)))
    default_tr = str(config.get("default_transition") or DEFAULT_TRANSITION).strip().lower()
    if default_tr not in VALID_TRANSITIONS:
        default_tr = DEFAULT_TRANSITION

    slide_tr = str(slide.get("transition") or "default").strip().lower()
    if slide_tr == "default":
        return default_tr if enable_transitions else "none"
    return slide_tr if slide_tr in VALID_TRANSITIONS else "none"


def render_single_slide(
    index: int,
    slide: dict,
    config: dict,
    media_dir: Path,
    cache_dir: Path,
    status_callback: Callable[[str], None] | None = None,
) -> Path:
    provider = slide.get("tts_provider") or config.get("tts_provider", DEFAULT_PROVIDER)
    voice = slide.get("voice") or config.get("voice", DEFAULT_VOICE)
    rate = slide.get("rate") or config.get("rate", DEFAULT_RATE)
    effective_motion, effective_animate_overlays = resolve_slide_motion(slide, config)
    enable_subtitles = bool(config.get("enable_subtitles", False))

    media_name = slide.get("media")
    media_path = (media_dir / media_name) if media_name else None

    if media_path and not media_path.exists():
        raise FileNotFoundError(f"Slide {index}: Media file not found -> {media_path}")

    # Always ensure per-slide TTS audio is cached so PPTX export & visual tweaks reuse it
    audio_hash = compute_audio_hash(slide["script"], provider, voice, rate)
    cached_audio = cache_dir / f"audio_{index:03d}_{audio_hash}.mp3"

    slide_hash = compute_slide_hash(
        slide,
        media_path,
        provider,
        voice,
        rate,
        effective_motion,
        effective_animate_overlays,
        enable_subtitles,
    )
    cached_clip = cache_dir / f"slide_{index:03d}_{slide_hash}.mp4"

    if cached_clip.exists():
        print(f"  [CACHED] Slide {index:03d}: {slide.get('title', 'Untitled')} (motion={effective_motion})")
        return cached_clip

    for old in cache_dir.glob(f"slide_{index:03d}_*.mp4"):
        old.unlink()

    print(
        f"  [BUILD ] Slide {index:03d}: {slide.get('title', 'Untitled')} "
        f"({provider}: {voice}, motion={effective_motion}, overlays_anim={effective_animate_overlays}) ..."
    )
    temp_img = cache_dir / f"temp_{index:03d}.png"

    if not cached_audio.exists():
        for old_a in cache_dir.glob(f"audio_{index:03d}_*.mp3"):
            old_a.unlink()
        synthesize_tts_to_file(
            slide["script"],
            provider,
            voice,
            rate,
            cached_audio,
            offline_fallback=bool(config.get("offline_tts_fallback", True)),
            fallback_voice=str(config.get("piper_fallback_voice") or ""),
            status_callback=status_callback,
        )

    audio_clip = AudioFileClip(str(cached_audio))
    target_duration = (
        LEAD_PADDING_SEC
        + audio_clip.duration
        + float(slide.get("pause_after", END_PADDING_SEC))
    )
    footer_link = slide.get("footer_link", "")
    caption_timeline = (
        build_caption_timeline(slide["script"], LEAD_PADDING_SEC, audio_clip.duration)
        if enable_subtitles
        else []
    )

    video_exts = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
    is_video = media_path is not None and media_path.suffix.lower() in video_exts

    raw_vid = None
    if is_video:
        raw_vid = VideoFileClip(str(media_path)).without_audio()
        if footer_link and enable_subtitles:
            vid_bottom_margin = 262
        elif footer_link:
            vid_bottom_margin = 200
        elif enable_subtitles:
            vid_bottom_margin = 172
        else:
            vid_bottom_margin = 44
        scale = min((WIDTH - 104) / raw_vid.w, (HEIGHT - 104 - vid_bottom_margin) / raw_vid.h)
        new_w, new_h = int(raw_vid.w * scale), int(raw_vid.h * scale)
        fitted_vid = raw_vid.resized((new_w, new_h)).with_position(("center", 104))

        bg_frame = build_image_frame(
            None,
            slide.get("title", ""),
            None,
            temp_img,
            footer_link=footer_link,
            has_subtitles=enable_subtitles,
        )
        bg_clip = ImageClip(str(bg_frame)).with_duration(target_duration)

        fit_mode = slide.get("video_fit", "freeze_end")
        if raw_vid.duration < target_duration:
            if fit_mode == "speed_adjust":
                speed_factor = raw_vid.duration / target_duration
                fitted_vid = fitted_vid.with_effects([vfx.MultiplySpeed(speed_factor)])
                clip = CompositeVideoClip([bg_clip, fitted_vid], size=(WIDTH, HEIGHT))
            else:
                last_frame_img = raw_vid.get_frame(max(0, raw_vid.duration - 0.05))
                freeze_clip = (
                    ImageClip(last_frame_img)
                    .resized((new_w, new_h))
                    .with_position(("center", 104))
                    .with_start(raw_vid.duration)
                    .with_duration(target_duration - raw_vid.duration)
                )
                clip = CompositeVideoClip([bg_clip, fitted_vid, freeze_clip], size=(WIDTH, HEIGHT))
        else:
            if fit_mode == "speed_adjust":
                speed_factor = raw_vid.duration / target_duration
                fitted_vid = fitted_vid.with_effects([vfx.MultiplySpeed(speed_factor)])
                clip = CompositeVideoClip([bg_clip, fitted_vid], size=(WIDTH, HEIGHT))
            else:
                target_duration = raw_vid.duration + 0.4
                bg_clip = bg_clip.with_duration(target_duration)
                clip = CompositeVideoClip([bg_clip, fitted_vid], size=(WIDTH, HEIGHT))
        if caption_timeline:
            clip = overlay_subtitles_on_clip(clip, caption_timeline)
    elif media_path is not None and (effective_motion != "none" or effective_animate_overlays or enable_subtitles):
        clip = build_animated_image_clip(
            media_path=media_path,
            title=slide.get("title", ""),
            footer_link=footer_link,
            duration=target_duration,
            motion=effective_motion,
            animate_overlays=effective_animate_overlays,
            caption_timeline=caption_timeline,
        )
    else:
        frame_path = build_image_frame(
            media_path,
            slide.get("title", ""),
            slide.get("card_blocks"),
            temp_img,
            footer_link=footer_link,
            has_subtitles=enable_subtitles,
        )
        clip = ImageClip(str(frame_path)).with_duration(target_duration)
        if caption_timeline:
            clip = overlay_subtitles_on_clip(clip, caption_timeline)

    faded_speech = audio_clip.with_effects(
        [afx.AudioFadeIn(AUDIO_FADE_IN_SEC), afx.AudioFadeOut(0.03)]
    )
    audio_segments = []
    if LEAD_PADDING_SEC > 0:
        audio_segments.append(
            make_silence_clip(LEAD_PADDING_SEC, audio_clip.nchannels, audio_clip.fps)
        )
    audio_segments.append(faded_speech)
    trail_duration = target_duration - (LEAD_PADDING_SEC + audio_clip.duration)
    if trail_duration > 0:
        audio_segments.append(
            make_silence_clip(trail_duration, audio_clip.nchannels, audio_clip.fps)
        )
    final_audio = concatenate_audioclips(audio_segments).with_effects(
        [afx.AudioFadeIn(AUDIO_FADE_IN_SEC)]
    )

    final_slide = clip.with_duration(target_duration).with_audio(final_audio)
    final_slide.write_videofile(
        str(cached_clip),
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        audio_fps=44100,
        preset="medium",
        logger=None,
    )

    final_audio.close()
    audio_clip.close()
    final_slide.close()
    if raw_vid is not None:
        raw_vid.close()
    if temp_img.exists():
        temp_img.unlink()

    return cached_clip


def _probe_durations(segment_paths: list[Path]) -> list[float]:
    durations = []
    for seg in segment_paths:
        c = VideoFileClip(str(seg))
        try:
            durations.append(float(c.duration))
        finally:
            c.close()
    return durations


def _assemble_final_video(
    segment_paths: list[Path],
    slide_transitions: list[str],
    transition_duration: float,
    output_video: Path,
    cache_dir: Path,
    bg_music_path: Path | None,
    bg_music_volume: float,
) -> None:
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    n = len(segment_paths)
    if n == 0:
        raise ValueError("Cannot build a presentation with 0 slides.")

    has_any_transition = (
        n > 1
        and transition_duration > 0.0
        and any(tr != "none" for tr in slide_transitions[1:])
    )

    # Fast video stream-copy path when all transitions are 'none' and no background music,
    # still applying EBU R128 broadcast loudness normalization to narration audio.
    if not has_any_transition and bg_music_path is None:
        concat_list = cache_dir / "concat_list.txt"
        with open(concat_list, "w", encoding="utf-8") as f:
            for seg in segment_paths:
                safe_path = str(seg).replace("\\", "/")
                f.write(f"file '{safe_path}'\n")
        cmd = [
            ffmpeg_exe,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list),
            "-c:v",
            "copy",
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "44100",
            "-movflags",
            "+faststart",
            str(output_video),
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return

    durations = _probe_durations(segment_paths)
    cmd = [ffmpeg_exe, "-y"]
    for seg in segment_paths:
        cmd.extend(["-i", str(seg)])

    music_idx = None
    if bg_music_path is not None:
        music_idx = n
        cmd.extend(["-stream_loop", "-1", "-i", str(bg_music_path)])

    filters: list[str] = []
    for i in range(n):
        filters.append(f"[{i}:v]fps={FPS},settb=1/{FPS},format=yuv420p[v{i}]")
        filters.append(f"[{i}:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[a{i}]")

    v_cur = "[v0]"
    a_cur = "[a0]"
    running_dur = durations[0]

    for i in range(1, n):
        tr = slide_transitions[i] if i < len(slide_transitions) else "none"
        v_next = f"[vx{i}]"
        a_next = f"[ax{i}]"

        if tr == "none" or transition_duration <= 0.0 or tr not in FFMPEG_XFADE_MAP:
            # Clean hard cut with zero overlap
            filters.append(f"{v_cur}{a_cur}[v{i}][a{i}]concat=n=2:v=1:a=1{v_next}{a_next}")
            running_dur += durations[i]
        else:
            xf = min(transition_duration, durations[i - 1] * 0.4, durations[i] * 0.4)
            offset = max(0.0, running_dur - xf)
            ff_tr = FFMPEG_XFADE_MAP[tr]
            filters.append(
                f"{v_cur}[v{i}]xfade=transition={ff_tr}:duration={xf:.4f}:offset={offset:.4f}{v_next}"
            )
            filters.append(
                f"{a_cur}[a{i}]acrossfade=d={xf:.4f}:c1=tri:c2=tri{a_next}"
            )
            running_dur = running_dur + durations[i] - xf

        v_cur = v_next
        a_cur = a_next

    v_out = v_cur
    a_out = a_cur
    total_dur = running_dur

    # Broadcast EBU R128 loudness normalization on narration track before music mix
    filters.append(
        f"{a_out}loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[anorm]"
    )
    a_out = "[anorm]"

    if music_idx is not None:
        vol = max(0.0, min(1.0, float(bg_music_volume)))
        fade_in = min(1.5, total_dur * 0.25)
        fade_out = min(2.0, total_dur * 0.25)
        fade_out_start = max(0.0, total_dur - fade_out)
        filters.append(
            f"[{music_idx}:a]atrim=0:{total_dur:.4f},asetpts=PTS-STARTPTS,"
            f"aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
            f"volume={vol:.4f},afade=t=in:st=0:d={fade_in:.4f},"
            f"afade=t=out:st={fade_out_start:.4f}:d={fade_out:.4f}[bgm]"
        )
        filters.append(
            f"{a_out}[bgm]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[afinal]"
        )
        a_out = "[afinal]"

    filter_complex = ";".join(filters)
    cmd.extend(
        [
            "-filter_complex",
            filter_complex,
            "-map",
            v_out,
            "-map",
            a_out,
            "-c:v",
            "libx264",
            "-preset",
            "medium",
            "-crf",
            "19",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-ar",
            "44100",
            "-movflags",
            "+faststart",
            str(output_video),
        ]
    )
    result = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg final assembly failed:\n{result.stderr[-1000:]}")


def build_presentation(
    config_path: str | Path,
    progress_callback: Callable[[int, int, str], None] | None = None,
    auto_export_pptx: bool = True,
) -> Path:
    cfg_file = Path(config_path).resolve()
    if not cfg_file.exists():
        raise FileNotFoundError(f"Project JSON not found: {cfg_file}")

    project_dir = cfg_file.parent
    with open(cfg_file, "r", encoding="utf-8") as f:
        config = json.load(f)

    media_dir = project_dir / config.get("media_dir", "media")
    cache_dir = project_dir / ".build_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    output_video = project_dir / config.get("output_file", f"{cfg_file.stem}.mp4")

    # Resolve transition duration (also honor legacy crossfade_duration)
    tr_dur = float(
        config.get(
            "transition_duration",
            config.get("crossfade_duration", DEFAULT_TRANSITION_DURATION),
        )
    )
    bg_music_path = resolve_bg_music_path(config.get("bg_music"), project_dir)
    bg_music_volume = float(config.get("bg_music_volume", DEFAULT_BG_MUSIC_VOLUME))

    slides = config.get("slides", [])
    total_slides = len(slides)
    if total_slides == 0:
        raise ValueError("Project contains no slides to render.")

    print(f"\nBuilding '{output_video.name}' ({total_slides} slides)...")
    segment_paths: list[Path] = []
    slide_transitions: list[str] = []

    for idx, slide in enumerate(slides, start=1):
        title = slide.get("title", f"Slide {idx}")
        if progress_callback:
            progress_callback(idx, total_slides, f"Rendering slide {idx}/{total_slides}: {title}")
        seg = render_single_slide(
            index=idx,
            slide=slide,
            config=config,
            media_dir=media_dir,
            cache_dir=cache_dir,
            status_callback=(
                (lambda msg, _i=idx, _t=total_slides: progress_callback(_i, _t, msg))
                if progress_callback
                else None
            ),
        )
        segment_paths.append(seg)
        slide_transitions.append(resolve_slide_transition(slide, config))

    if progress_callback:
        progress_callback(total_slides, total_slides, "Assembling transitions & mixing audio...")

    _assemble_final_video(
        segment_paths=segment_paths,
        slide_transitions=slide_transitions,
        transition_duration=max(0.0, tr_dur),
        output_video=output_video,
        cache_dir=cache_dir,
        bg_music_path=bg_music_path,
        bg_music_volume=bg_music_volume,
    )

    if config.get("enable_subtitles", False):
        try:
            seg_durs = _probe_durations(segment_paths)
            srt_path = project_dir / f"{cfg_file.stem}.srt"
            _write_project_srt(srt_path, slides, seg_durs, slide_transitions, max(0.0, tr_dur))
            print(f"SRT transcript exported to: {srt_path}")
        except Exception as exc:
            print(f"  [WARN] SRT export skipped: {exc}")

    if auto_export_pptx:
        try:
            if progress_callback:
                progress_callback(total_slides, total_slides, "Exporting PowerPoint (.pptx) deck...")
            import export_pptx

            export_pptx.export_presentation_pptx(cfg_file)
        except Exception as exc:
            print(f"  [WARN] Auto PPTX export skipped: {exc}")

    if progress_callback:
        progress_callback(total_slides, total_slides, "Done")

    print(f"\nDONE! Video saved to: {output_video}\n")
    return output_video


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target_json = sys.argv[1]
    else:
        default_migrated = WORKSPACE_ROOT / "projects" / "gescie_v2" / "gescie_v2.json"
        target_json = str(default_migrated) if default_migrated.exists() else "gescie_v2.json"
    build_presentation(target_json)
