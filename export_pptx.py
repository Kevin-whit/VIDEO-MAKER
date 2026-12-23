"""Generate a 16:9 widescreen PowerPoint (.pptx) deck from a Video Studio project.

Each slide includes:
- Dark slate/navy tech slide styling matching the video presentation
- Formatted slide title banner
- Centered high-resolution screenshot (or styled title card)
- Optional footer_link URL badge
- Full narration script in Speaker Notes
- Embedded TTS narration audio (.mp3) with a clean speaker icon
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

import build_video

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)

BG_DARK = RGBColor(15, 23, 42)
BANNER_DARK = RGBColor(11, 18, 34)
ACCENT_BLUE = RGBColor(37, 99, 235)
TEXT_WHITE = RGBColor(248, 250, 252)
TEXT_MUTED = RGBColor(148, 163, 184)
PILL_BG = RGBColor(15, 23, 42)


def _make_audio_icon_png(out_path: Path) -> Path:
    """Create a crisp circular blue/slate speaker icon poster frame for embedded audio."""
    if out_path.exists():
        return out_path
    size = 128
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse([(6, 6), (size - 6, size - 6)], fill=(37, 99, 235, 255), outline=(147, 197, 253, 255), width=4)
    # Speaker body
    draw.polygon([(34, 52), (52, 52), (72, 34), (72, 94), (52, 76), (34, 76)], fill=(255, 255, 255, 255))
    # Sound waves
    draw.arc([(72, 46), (92, 82)], start=-50, end=50, fill=(255, 255, 255, 255), width=5)
    draw.arc([(78, 36), (106, 92)], start=-50, end=50, fill=(219, 234, 254, 255), width=4)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, format="PNG")
    return out_path


def _find_or_create_slide_audio(
    index: int,
    slide: dict,
    media_path: Path | None,
    cache_dir: Path,
    config: dict,
) -> Path | None:
    """Reuse cached TTS audio from build_video.py, or synthesize it on demand."""
    script = (slide.get("script") or "").strip()
    if not script:
        return None

    provider = slide.get("tts_provider") or config.get("tts_provider", build_video.DEFAULT_PROVIDER)
    voice = slide.get("voice") or config.get("voice", build_video.DEFAULT_VOICE)
    rate = slide.get("rate") or config.get("rate", build_video.DEFAULT_RATE)

    audio_hash = build_video.compute_audio_hash(script, provider, voice, rate)
    cached_audio = cache_dir / f"audio_{index:03d}_{audio_hash}.mp3"
    if cached_audio.exists():
        return cached_audio

    # Fallback: synthesize audio directly so PPTX export works even before video render
    try:
        build_video.synthesize_tts_to_file(script, provider, voice, rate, cached_audio)
        return cached_audio if cached_audio.exists() else None
    except Exception:
        return None


def _add_centered_image(slide_obj, image_path: Path, top_in: float, bottom_in: float, side_in: float = 0.55) -> None:
    avail_w = 13.333 - (2 * side_in)
    avail_h = 7.5 - top_in - bottom_in

    with Image.open(image_path) as im:
        img_w, img_h = im.size
        # Convert webp or unusual modes to PNG bytes in memory so PowerPoint always displays it
        fmt = (im.format or "").upper()
        if fmt not in {"PNG", "JPEG", "JPG"}:
            buf = io.BytesIO()
            im.convert("RGB").save(buf, format="PNG")
            buf.seek(0)
            img_source = buf
        else:
            img_source = str(image_path)

    scale = min(avail_w / img_w, avail_h / img_h)
    w_in = img_w * scale
    h_in = img_h * scale
    left_in = (13.333 - w_in) / 2.0
    pos_top_in = top_in + (avail_h - h_in) / 2.0

    slide_obj.shapes.add_picture(
        img_source,
        Inches(left_in),
        Inches(pos_top_in),
        width=Inches(w_in),
        height=Inches(h_in),
    )


def export_presentation_pptx(config_path: str | Path) -> Path:
    cfg_file = Path(config_path).resolve()
    if not cfg_file.exists():
        raise FileNotFoundError(f"Project JSON not found: {cfg_file}")

    project_dir = cfg_file.parent
    config = json.loads(cfg_file.read_text(encoding="utf-8"))
    media_dir = project_dir / config.get("media_dir", "media")
    cache_dir = project_dir / ".build_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)

    output_pptx = project_dir / f"{cfg_file.stem}.pptx"
    poster_icon = _make_audio_icon_png(cache_dir / "_pptx_audio_icon.png")

    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H
    blank_layout = prs.slide_layouts[6]

    video_exts = {".mp4", ".mov", ".mkv", ".avi", ".webm"}
    slides = config.get("slides", [])

    for idx, slide_cfg in enumerate(slides, start=1):
        sl = prs.slides.add_slide(blank_layout)

        # Dark slate slide background
        bg_fill = sl.background.fill
        bg_fill.solid()
        bg_fill.fore_color.rgb = BG_DARK

        title = (slide_cfg.get("title") or "").strip()
        footer_link = (slide_cfg.get("footer_link") or "").strip()
        script = (slide_cfg.get("script") or "").strip()
        media_name = (slide_cfg.get("media") or "").strip()
        media_path = (media_dir / media_name) if media_name else None

        has_image = (
            media_path is not None
            and media_path.exists()
            and media_path.suffix.lower() not in video_exts
        )

        if has_image:
            # Top title banner
            if title:
                banner = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), SLIDE_W, Inches(0.68))
                banner.fill.solid()
                banner.fill.fore_color.rgb = BANNER_DARK
                banner.line.fill.background()

                accent = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0.65), SLIDE_W, Inches(0.04))
                accent.fill.solid()
                accent.fill.fore_color.rgb = ACCENT_BLUE
                accent.line.fill.background()

                tb = sl.shapes.add_textbox(Inches(0.45), Inches(0.11), Inches(12.2), Inches(0.48))
                tf = tb.text_frame
                tf.word_wrap = True
                p = tf.paragraphs[0]
                p.text = title
                p.font.name = "Segoe UI"
                p.font.size = Pt(22)
                p.font.bold = True
                p.font.color.rgb = TEXT_WHITE

            top_margin = 0.85 if title else 0.35
            bottom_margin = 0.95 if footer_link else 0.40
            _add_centered_image(sl, media_path, top_in=top_margin, bottom_in=bottom_margin)
        else:
            # Styled title/text card slide
            top_bar = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(0), SLIDE_W, Inches(0.10))
            top_bar.fill.solid()
            top_bar.fill.fore_color.rgb = ACCENT_BLUE
            top_bar.line.fill.background()

            bot_bar = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0), Inches(7.40), SLIDE_W, Inches(0.10))
            bot_bar.fill.solid()
            bot_bar.fill.fore_color.rgb = ACCENT_BLUE
            bot_bar.line.fill.background()

            blocks = slide_cfg.get("card_blocks") or ([title] if title else [f"Slide {idx}"])
            tb = sl.shapes.add_textbox(Inches(1.2), Inches(1.8), Inches(10.933), Inches(3.8))
            tf = tb.text_frame
            tf.word_wrap = True
            for b_idx, block in enumerate(blocks):
                p = tf.paragraphs[0] if b_idx == 0 else tf.add_paragraph()
                p.text = str(block)
                p.alignment = PP_ALIGN.CENTER
                p.font.name = "Segoe UI"
                p.font.size = Pt(38 if b_idx == 0 else 22)
                p.font.bold = b_idx == 0
                p.font.color.rgb = TEXT_WHITE if b_idx == 0 else TEXT_MUTED
                p.space_after = Pt(18)

        # Optional Footer Link pill
        if footer_link:
            pill_w = min(10.5, max(4.2, len(footer_link) * 0.14 + 1.2))
            pill_h = 0.46
            pill_x = (13.333 - pill_w) / 2.0
            pill_y = 6.72
            pill = sl.shapes.add_shape(
                MSO_SHAPE.ROUNDED_RECTANGLE,
                Inches(pill_x),
                Inches(pill_y),
                Inches(pill_w),
                Inches(pill_h),
            )
            pill.fill.solid()
            pill.fill.fore_color.rgb = PILL_BG
            pill.line.color.rgb = ACCENT_BLUE
            pill.line.width = Pt(1.5)
            tf = pill.text_frame
            tf.word_wrap = False
            p = tf.paragraphs[0]
            p.text = footer_link
            p.alignment = PP_ALIGN.CENTER
            p.font.name = "Segoe UI"
            p.font.size = Pt(15)
            p.font.bold = True
            p.font.color.rgb = TEXT_WHITE

        # Speaker Notes with full narration script
        if script:
            notes_slide = sl.notes_slide
            notes_tf = notes_slide.notes_text_frame
            notes_tf.text = script

        # Embedded TTS narration audio on slide
        audio_path = _find_or_create_slide_audio(idx, slide_cfg, media_path, cache_dir, config)
        if audio_path and audio_path.exists():
            try:
                sl.shapes.add_movie(
                    str(audio_path),
                    Inches(12.58),
                    Inches(6.75),
                    width=Inches(0.50),
                    height=Inches(0.50),
                    poster_frame_image=str(poster_icon),
                    mime_type="audio/mpeg",
                )
            except Exception:
                pass

    prs.save(str(output_pptx))
    print(f"PPTX exported to: {output_pptx}")
    return output_pptx


if __name__ == "__main__":
    if len(sys.argv) > 1:
        target = sys.argv[1]
    else:
        target = str(Path(__file__).resolve().parent / "projects" / "gescie_v2" / "gescie_v2.json")
    export_presentation_pptx(target)

