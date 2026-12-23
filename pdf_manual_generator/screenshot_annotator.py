"""Annotate raw UI screenshots with crisp numbered callout badges AND arrows.

Supports both programmatic usage (called automatically by `generate.py` when a
screenshot defines `callouts` or `arrows`) and standalone CLI invocation:

    python -m pdf_manual_generator.screenshot_annotator \
        --input samples/login.png \
        --output output/login_annotated.png \
        --callouts "1:640:285,2:640:355,3:640:435"
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path
from typing import Any, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageFont

DEFAULT_BADGE_FILL = "#EA580C"  # Vibrant enterprise orange-red
DEFAULT_BADGE_BORDER = "#FFFFFF"
DEFAULT_TEXT_COLOR = "#FFFFFF"
DEFAULT_BOX_COLOR = "#EA580C"


def _hex_to_rgba(hex_color: str, alpha: int = 255) -> tuple[int, int, int, int]:
    cleaned = (hex_color or DEFAULT_BADGE_FILL).strip().lstrip("#")
    if len(cleaned) == 3:
        cleaned = "".join(c * 2 for c in cleaned)
    if len(cleaned) != 6:
        return (234, 88, 12, alpha)
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
        return (r, g, b, alpha)
    except ValueError:
        return (234, 88, 12, alpha)


def _load_bold_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _draw_arrows_layer(
    w: int,
    h: int,
    arrows: Sequence[dict[str, Any]],
    default_color: str,
    auto_radius: int,
) -> Image.Image:
    """Render 4x supersampled anti-aliased directional arrows with white halo outlines."""
    ss = 4
    hi = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(hi)

    base_shaft = max(4, int(round(auto_radius * 0.28)))

    for item in arrows:
        if not isinstance(item, dict):
            continue
        is_norm = bool(item.get("normalized", False))
        x1 = float(item.get("x1", 0)) * (w if is_norm else 1.0)
        y1 = float(item.get("y1", 0)) * (h if is_norm else 1.0)
        x2 = float(item.get("x2", 0)) * (w if is_norm else 1.0)
        y2 = float(item.get("y2", 0)) * (h if is_norm else 1.0)

        dx = x2 - x1
        dy = y2 - y1
        dist = math.hypot(dx, dy)
        if dist < 4.0:
            continue

        ux, uy = dx / dist, dy / dist
        px, py = -uy, ux  # perpendicular unit vector

        color_hex = str(item.get("color") or default_color)
        shaft_w = float(item.get("width") or base_shaft) * ss
        head_len = min(dist * 0.45, max(shaft_w * 3.1 / ss, 20.0)) * ss
        head_half_w = head_len * 0.46

        sx1, sy1 = x1 * ss, y1 * ss
        sx2, sy2 = x2 * ss, y2 * ss
        bx = sx2 - ux * head_len
        by = sy2 - uy * head_len

        # Compute clean arrow polygon (shaft + flared head) so halo and fill match seamlessly
        hw = shaft_w * 0.5
        shaft_end_x = sx2 - ux * (head_len * 0.72)
        shaft_end_y = sy2 - uy * (head_len * 0.72)

        def _arrow_poly(inflate: float = 0.0) -> list[tuple[float, float]]:
            ihw = hw + inflate
            ih_half = head_half_w + inflate * 1.4
            tip_x = sx2 + ux * inflate * 1.3
            tip_y = sy2 + uy * inflate * 1.3
            tail_x = sx1 - ux * inflate
            tail_y = sy1 - uy * inflate
            base_x = bx - ux * inflate * 0.4
            base_y = by - uy * inflate * 0.4
            se_x = shaft_end_x + ux * inflate * 0.2
            se_y = shaft_end_y + uy * inflate * 0.2
            return [
                (tail_x + px * ihw, tail_y + py * ihw),
                (se_x + px * ihw, se_y + py * ihw),
                (base_x + px * ih_half, base_y + py * ih_half),
                (tip_x, tip_y),
                (base_x - px * ih_half, base_y - py * ih_half),
                (se_x - px * ihw, se_y - py * ihw),
                (tail_x - px * ihw, tail_y - py * ihw),
            ]

        # Subtle dark drop shadow
        sh_off = 3 * ss
        shadow_poly = [(pt[0] + sh_off, pt[1] + sh_off) for pt in _arrow_poly(inflate=2.2 * ss)]
        draw.polygon(shadow_poly, fill=(15, 23, 42, 95))

        # Crisp white halo border
        draw.polygon(_arrow_poly(inflate=2.6 * ss), fill=(255, 255, 255, 245))

        # Vibrant core arrow fill
        draw.polygon(_arrow_poly(inflate=0.0), fill=_hex_to_rgba(color_hex, 255))

    return hi.resize((w, h), Image.Resampling.LANCZOS)


def annotate_screenshot(
    input_path: str | Path,
    output_path: str | Path,
    callouts: Sequence[dict[str, Any]] = (),
    default_radius: int | None = None,
    badge_color: str = DEFAULT_BADGE_FILL,
    arrows: Sequence[dict[str, Any]] = (),
) -> Path:
    """Draw numbered callout badges, highlight boxes, and directional arrows onto a screenshot.

    Each item in `callouts` is a dict:
        {
            "number": 1,            # Optional (defaults to 1-based list index)
            "x": 450,               # Pixel X (or 0.0..1.0 if normalized=True)
            "y": 220,               # Pixel Y (or 0.0..1.0 if normalized=True)
            "normalized": False,    # Optional: treat x,y (and box) as fractions of width/height
            "radius": 20,           # Optional custom radius in px
            "color": "#DC2626",     # Optional hex fill color override
            "box": [x1, y1, x2, y2] # Optional highlight rectangle around target UI control
        }

    Each item in `arrows` is a dict:
        {
            "x1": 180, "y1": 120,   # Tail coordinates
            "x2": 360, "y2": 220,   # Arrowhead tip coordinates
            "color": "#EA580C",     # Optional hex fill color override
            "width": 6,             # Optional shaft width in px
            "normalized": False     # Optional: 0.0..1.0 coordinates
        }
    """
    src_path = Path(input_path).resolve()
    dst_path = Path(output_path).resolve()
    dst_path.parent.mkdir(parents=True, exist_ok=True)

    base = Image.open(src_path).convert("RGBA")
    w, h = base.size

    if not callouts and not arrows:
        base.convert("RGB").save(dst_path, format="PNG")
        return dst_path

    auto_radius = default_radius if default_radius else max(15, min(28, int(round(w * 0.017))))

    # 1. Draw optional highlight boxes directly on a clean RGBA overlay
    if callouts:
        box_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        box_draw = ImageDraw.Draw(box_layer)
        for item in callouts:
            box = item.get("box")
            if not box or len(box) != 4:
                continue
            is_norm = bool(item.get("normalized", False))
            x1, y1, x2, y2 = box
            if is_norm:
                x1, y1, x2, y2 = x1 * w, y1 * h, x2 * w, y2 * h
            color_hex = item.get("color") or badge_color or DEFAULT_BOX_COLOR
            stroke_w = max(2, int(round(auto_radius * 0.14)))
            box_draw.rounded_rectangle(
                [(x1, y1), (x2, y2)],
                radius=6,
                fill=_hex_to_rgba(color_hex, alpha=22),
                outline=_hex_to_rgba(color_hex, alpha=230),
                width=stroke_w,
            )
        base = Image.alpha_composite(base, box_layer)

    # 2. Draw crisp 4x supersampled directional arrows (underneath badges so numbers stay crisp on top)
    if arrows:
        arrow_layer = _draw_arrows_layer(w, h, arrows, badge_color or DEFAULT_BADGE_FILL, auto_radius)
        base = Image.alpha_composite(base, arrow_layer)

    # 3. Draw crisp 4x supersampled numbered callout badges with subtle drop shadows
    ss = 4
    for idx, item in enumerate(callouts, start=1):
        label = str(item.get("number", idx))
        is_norm = bool(item.get("normalized", False))
        cx = float(item["x"]) * w if is_norm else float(item["x"])
        cy = float(item["y"]) * h if is_norm else float(item["y"])
        r = int(item.get("radius") or auto_radius)
        fill_hex = item.get("color") or badge_color

        pad = r + 6
        cx = max(pad, min(w - pad, cx))
        cy = max(pad, min(h - pad, cy))

        tile_r = r + 8
        tile_size = tile_r * 2
        hi_size = tile_size * ss
        hi_center = hi_size // 2
        hi_r = r * ss
        ring_w = max(2, int(round(r * 0.14))) * ss

        shadow = Image.new("RGBA", (tile_size, tile_size), (0, 0, 0, 0))
        s_draw = ImageDraw.Draw(shadow)
        s_draw.ellipse(
            [(tile_r - r, tile_r - r + 2), (tile_r + r, tile_r + r + 2)],
            fill=(15, 23, 42, 115),
        )
        shadow = shadow.filter(ImageFilter.GaussianBlur(radius=3))

        hi_badge = Image.new("RGBA", (hi_size, hi_size), (0, 0, 0, 0))
        b_draw = ImageDraw.Draw(hi_badge)
        b_draw.ellipse(
            [(hi_center - hi_r, hi_center - hi_r), (hi_center + hi_r, hi_center + hi_r)],
            fill=_hex_to_rgba(fill_hex, 255),
            outline=_hex_to_rgba(DEFAULT_BADGE_BORDER, 255),
            width=ring_w,
        )

        font_scale = 1.12 if len(label) == 1 else (0.92 if len(label) == 2 else 0.72)
        font = _load_bold_font(int(round(hi_r * font_scale)))
        bbox = b_draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = hi_center - tw / 2 - bbox[0]
        ty = hi_center - th / 2 - bbox[1] - (ss * 0.5)
        b_draw.text((tx, ty), label, font=font, fill=_hex_to_rgba(DEFAULT_TEXT_COLOR, 255))

        badge = hi_badge.resize((tile_size, tile_size), Image.Resampling.LANCZOS)

        px = int(round(cx - tile_r))
        py = int(round(cy - tile_r))
        base.alpha_composite(shadow, dest=(px, py))
        base.alpha_composite(badge, dest=(px, py))

    base.convert("RGB").save(dst_path, format="PNG")
    return dst_path


def _parse_cli_callouts(spec: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for token in spec.split(","):
        token = token.strip()
        if not token:
            continue
        parts = token.split(":")
        if len(parts) == 3:
            num, x, y = parts
            items.append({"number": num.strip(), "x": float(x), "y": float(y)})
        elif len(parts) == 2:
            x, y = parts
            items.append({"x": float(x), "y": float(y)})
        else:
            raise ValueError(f"Invalid callout token '{token}'. Use 'num:x:y' or 'x:y'.")
    return items


def main() -> None:
    parser = argparse.ArgumentParser(description="Annotate a screenshot with numbered callout badges and arrows.")
    parser.add_argument("--input", required=True, help="Path to raw screenshot PNG/JPG.")
    parser.add_argument("--output", required=True, help="Path to save annotated PNG.")
    parser.add_argument(
        "--callouts",
        default="",
        help="Comma-separated callouts as 'num:x:y' (e.g., '1:420:210,2:680:350').",
    )
    parser.add_argument("--color", default=DEFAULT_BADGE_FILL, help="Badge/arrow hex color (default #EA580C).")
    parser.add_argument("--radius", type=int, default=None, help="Optional fixed badge radius in px.")
    args = parser.parse_args()

    out = annotate_screenshot(
        input_path=args.input,
        output_path=args.output,
        callouts=_parse_cli_callouts(args.callouts) if args.callouts else [],
        default_radius=args.radius,
        badge_color=args.color,
    )
    print(f"Annotated screenshot saved to: {out}")


if __name__ == "__main__":
    main()
