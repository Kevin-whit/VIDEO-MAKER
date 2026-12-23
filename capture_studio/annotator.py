"""Screenshot callout annotator for Interactive Capture Studio.

Draws crisp 4x supersampled numbered orange/red callout badges (1, 2, 3...)
and optional element highlight boxes onto captured PNG screenshots.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

DEFAULT_BADGE_COLOR = "#EA580C"  # High-visibility orange-red
DEFAULT_BORDER_COLOR = "#FFFFFF"


def _hex_to_rgba(color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    c = (color or DEFAULT_BADGE_COLOR).strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6:
        return (234, 88, 12, alpha)
    return (int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16), alpha)


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "arialbd.ttf",
        "segoeuib.ttf",
        "calibrib.ttf",
        "DejaVuSans-Bold.ttf",
        "arial.ttf",
    ]
    for name in candidates:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def apply_privacy_blur(
    image_path: str | Path,
    blur_boxes: list[dict[str, Any] | list[float] | tuple[float, ...]],
    radius: float = 10.0,
) -> Path:
    """Permanently blur sensitive bounding boxes inside a captured PNG so private data
    never leaks into raw screenshots, manuals, or videos."""
    target = Path(image_path)
    if not blur_boxes or not target.is_file():
        return target

    img = Image.open(target).convert("RGBA")
    w, h = img.size
    modified = False

    for entry in blur_boxes:
        box = entry.get("box") if isinstance(entry, dict) else entry
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        x1, y1, x2, y2 = [float(v) for v in box]
        if 0.0 <= x1 <= 1.0 and 0.0 <= x2 <= 1.0 and x2 > x1:
            x1, x2 = x1 * w, x2 * w
        if 0.0 <= y1 <= 1.0 and 0.0 <= y2 <= 1.0 and y2 > y1:
            y1, y2 = y1 * h, y2 * h
        ix1 = max(0, min(w, int(round(x1))))
        iy1 = max(0, min(h, int(round(y1))))
        ix2 = max(0, min(w, int(round(x2))))
        iy2 = max(0, min(h, int(round(y2))))
        if ix2 - ix1 < 2 or iy2 - iy1 < 2:
            continue
        crop = img.crop((ix1, iy1, ix2, iy2))
        blurred = crop.filter(ImageFilter.GaussianBlur(radius=radius))
        img.paste(blurred, (ix1, iy1))
        modified = True

    if modified:
        img.save(target, format="PNG")
    return target


def annotate_capture(
    raw_path: str | Path,
    annotated_path: str | Path,
    callouts: list[dict[str, Any]],
    badge_color: str = DEFAULT_BADGE_COLOR,
    default_radius: int = 18,
) -> Path:
    """Annotate a raw screenshot with numbered orange/red callout circles and optional highlight boxes.

    Each callout dict supports:
      - num: int | str (badge label, e.g. 1, 2, 3)
      - x, y: float | int (pixel coordinates; values <= 1.0 are treated as normalized ratios)
      - radius: optional int badge radius in pixels
      - color: optional hex override
      - box: optional [x1, y1, x2, y2] highlight rectangle around target UI control
    """
    src = Path(raw_path)
    dst = Path(annotated_path)
    dst.parent.mkdir(parents=True, exist_ok=True)

    base = Image.open(src).convert("RGBA")
    w, h = base.size

    if not callouts:
        base.save(dst, format="PNG")
        return dst

    scale = 4  # 4x supersampling for crisp anti-aliased circles & text
    overlay = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    for idx, item in enumerate(callouts, start=1):
        label = str(item.get("num", item.get("label", idx)))
        fill_hex = str(item.get("color") or badge_color)
        fill_rgba = _hex_to_rgba(fill_hex, 255)
        box_fill = _hex_to_rgba(fill_hex, 36)
        border_rgba = _hex_to_rgba(DEFAULT_BORDER_COLOR, 255)

        # Optional element bounding box highlight
        box = item.get("box")
        if isinstance(box, (list, tuple)) and len(box) == 4:
            bx1, by1, bx2, by2 = [float(v) for v in box]
            if 0.0 <= bx1 <= 1.0 and 0.0 <= bx2 <= 1.0 and bx2 > bx1:
                bx1, bx2 = bx1 * w, bx2 * w
            if 0.0 <= by1 <= 1.0 and 0.0 <= by2 <= 1.0 and by2 > by1:
                by1, by2 = by1 * h, by2 * h
            bx1, by1 = max(2.0, bx1), max(2.0, by1)
            bx2, by2 = min(float(w - 2), bx2), min(float(h - 2), by2)
            if bx2 > bx1 and by2 > by1:
                rect = (
                    int(bx1 * scale),
                    int(by1 * scale),
                    int(bx2 * scale),
                    int(by2 * scale),
                )
                draw.rounded_rectangle(
                    rect,
                    radius=6 * scale,
                    fill=box_fill,
                    outline=fill_rgba,
                    width=3 * scale,
                )

        rx = float(item.get("x", 0))
        ry = float(item.get("y", 0))
        if 0.0 <= rx <= 1.0 and 0.0 <= ry <= 1.0:
            rx *= w
            ry *= h

        radius = int(item.get("radius") or default_radius)
        cx = int(max(radius + 4, min(w - radius - 4, rx)) * scale)
        cy = int(max(radius + 4, min(h - radius - 4, ry)) * scale)
        r = radius * scale

        # Soft drop shadow
        sh = 3 * scale
        draw.ellipse(
            (cx - r + sh, cy - r + sh, cx + r + sh, cy + r + sh),
            fill=(15, 23, 42, 110),
        )
        # Outer white ring
        ring = 3 * scale
        draw.ellipse(
            (cx - r - ring, cy - r - ring, cx + r + ring, cy + r + ring),
            fill=border_rgba,
        )
        # Core orange/red badge
        draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=fill_rgba)

        # Centered number
        font_size = int((radius * 1.15 if len(label) <= 1 else radius * 0.92) * scale)
        font = _load_bold_font(max(12, font_size))
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = cx - tw // 2 - bbox[0]
        ty = cy - th // 2 - bbox[1]
        draw.text((tx, ty), label, font=font, fill=(255, 255, 255, 255))

    downsampled = overlay.resize((w, h), Image.Resampling.LANCZOS)
    combined = Image.alpha_composite(base, downsampled)
    combined.save(dst, format="PNG")
    return dst
