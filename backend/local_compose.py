# -*- coding: utf-8 -*-
"""Local studio-grade light-wall compositor.

Uses the SELECTED wall style asset for structure/material/light.
final-v12 ratios control composition only (frame placement, outside figure,
signature placement). Wall color is re-harmonized from the primary photo
background (V4.2), never forced to style-16 warm brown.
"""

from __future__ import annotations

import io
import os
import subprocess
import tempfile

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from backend.composition_rules import (
    FRAME,
    FRAME_BEVEL,
    FRAME_COLOR,
    FRAME_MAT,
    HANDWRITING_FONT_CANDIDATES,
    OUTSIDE_FIGURE,
    REMBG_MODEL,
    REMBG_PYTHON,
    SIGNATURE,
)


def _load_handwriting_font(size: int, font_path: str = ""):
    candidates = ([font_path] if font_path else []) + list(HANDWRITING_FONT_CANDIDATES)
    for path in candidates:
        if os.path.isfile(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def remove_background(photo: Image.Image) -> Image.Image:
    """Cut out subject with rembg bria-rmbg (preserves white dress edges)."""
    rgb = photo.convert("RGB")
    if not os.path.isfile(REMBG_PYTHON):
        return rgb.convert("RGBA")

    with tempfile.TemporaryDirectory(prefix="lw-rembg-") as td:
        src = os.path.join(td, "src.png")
        dst = os.path.join(td, "out.png")
        helper = os.path.join(td, "cut.py")
        rgb.save(src, format="PNG")
        helper_src = chr(10).join(
            [
                "from rembg import remove, new_session",
                "from PIL import Image",
                "session = new_session(%r)" % REMBG_MODEL,
                "im = Image.open(%r).convert('RGB')" % src,
                "out = remove(im, session=session)",
                "out.save(%r)" % dst,
                "",
            ]
        )
        with open(helper, "w", encoding="utf-8") as fh:
            fh.write(helper_src)
        try:
            subprocess.run(
                [REMBG_PYTHON, helper],
                check=True,
                capture_output=True,
                timeout=180,
            )
            cut = Image.open(dst).convert("RGBA")
            cut.load()
            return cut
        except Exception:
            return rgb.convert("RGBA")


def _content_bbox(rgba: Image.Image, alpha_thr: int = 24):
    alpha = rgba.split()[-1]
    bbox = alpha.point(lambda v: 255 if v >= alpha_thr else 0).getbbox()
    if not bbox:
        return (0, 0, rgba.width, rgba.height)
    return bbox


def _looks_half_body(rgba: Image.Image) -> bool:
    x0, y0, x1, y1 = _content_bbox(rgba)
    if y1 - y0 < 10 or x1 - x0 < 10:
        return False
    h = y1 - y0
    band = rgba.crop((x0, max(y0, y1 - max(6, h // 40)), x1, y1))
    ba = band.split()[-1]
    opaque = sum(1 for v in ba.getdata() if v > 40)
    ratio = opaque / max(1, ba.width * ba.height)
    if ratio < 0.45:
        return False
    if _has_visible_feet(rgba):
        return False
    return True


def _has_visible_feet(rgba: Image.Image) -> bool:
    x0, y0, x1, y1 = _content_bbox(rgba)
    h = max(1, y1 - y0)
    w = max(1, x1 - x0)
    foot = rgba.crop((x0, y1 - max(8, h // 12), x1, y1))
    mid = rgba.crop((x0, y0 + int(h * 0.55), x1, y0 + int(h * 0.75)))
    fa = list(foot.split()[-1].getdata())
    frgb = list(foot.convert("RGB").getdata())
    ma = list(mid.split()[-1].getdata())
    mrgb = list(mid.convert("RGB").getdata())
    f_pix = [c for c, a in zip(frgb, fa) if a > 40]
    m_pix = [c for c, a in zip(mrgb, ma) if a > 40]
    if len(f_pix) < 20 or len(m_pix) < 20:
        return False
    f_luma = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in f_pix) / len(f_pix)
    m_luma = sum(0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in m_pix) / len(m_pix)
    rows = []
    arr_a = foot.split()[-1]
    for yy in range(arr_a.height):
        row = [arr_a.getpixel((xx, yy)) > 40 for xx in range(arr_a.width)]
        if any(row):
            left = row.index(True)
            right = len(row) - 1 - row[::-1].index(True)
            rows.append(right - left + 1)
    if not rows:
        return False
    foot_w = sum(rows) / len(rows)
    mid_w = w * 0.85
    darker = f_luma < m_luma - 18
    narrower = foot_w < mid_w * 0.62
    return darker or narrower


def _harden_alpha(rgba: Image.Image, thr: int = 32) -> Image.Image:
    r, g, b, a = rgba.split()
    solid = a.point(lambda v: 255 if v >= thr else 0)
    final_a = Image.composite(Image.new("L", solid.size, 255), Image.new("L", solid.size, 0), solid)
    # tiny AA rim
    rim = final_a.filter(ImageFilter.GaussianBlur(radius=0.6))
    final_a = Image.composite(final_a, rim, final_a)
    return Image.merge("RGBA", (r, g, b, final_a))


def _sample_region_color(rgba: Image.Image, box) -> tuple[int, int, int]:
    crop = rgba.crop(box)
    rgb = crop.convert("RGB")
    alpha = crop.split()[-1]
    cols = [c for c, a in zip(rgb.getdata(), alpha.getdata()) if a > 40]
    if not cols:
        return (220, 210, 200)
    n = len(cols)
    return (sum(c[0] for c in cols) // n, sum(c[1] for c in cols) // n, sum(c[2] for c in cols) // n)


def _opaque_row_from_band(band_rgba: Image.Image, row_idx: int, target_w: int) -> Image.Image:
    """Take one photographic row from the hem band, force opaque, scale width."""
    row_idx = max(0, min(band_rgba.height - 1, row_idx))
    row = band_rgba.crop((0, row_idx, band_rgba.width, row_idx + 1))
    # keep only opaque span
    a = row.split()[-1]
    bbox = a.point(lambda v: 255 if v >= 40 else 0).getbbox()
    if bbox:
        row = row.crop((bbox[0], 0, bbox[2], 1))
    row = row.resize((max(2, target_w), 1), Image.Resampling.BILINEAR)
    r, g, b, _ = row.split()
    a2 = Image.new("L", row.size, 255)
    return Image.merge("RGBA", (r, g, b, a2))


def extend_to_full_body(rgba: Image.Image) -> Image.Image:
    """Return a clean, solid-opaque cutout cropped to subject bounds.

    Local Pillow mode does not synthesize fake cartoon skirts/legs/shoes for half-body photos;
    users should upload a full-body auxiliary photo (or enable an external AI image model).
    """
    rgba = _harden_alpha(rgba)
    x0, y0, x1, y1 = _content_bbox(rgba)
    subject = rgba.crop((x0, y0, x1, y1))
    return _harden_alpha(subject)


def prepare_outside_figure(photo: Image.Image) -> Image.Image:
    cut = remove_background(photo)
    full = extend_to_full_body(cut)
    return _harden_alpha(full)


def _draw_outside_shadows(canvas, person_box, person_alpha):
    width, height = canvas.size
    left, top, right, bottom = person_box
    pw, ph = right - left, bottom - top
    foot_cx = left + pw * 0.48
    foot_y = bottom - max(2, int(ph * 0.01))

    ground = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(ground)
    gd.ellipse(
        [foot_cx - pw * 0.55, foot_y - ph * 0.02, foot_cx + pw * 0.25, foot_y + ph * 0.045],
        fill=(25, 18, 12, 90),
    )
    canvas = Image.alpha_composite(
        canvas, ground.filter(ImageFilter.GaussianBlur(radius=max(8, int(pw * 0.18))))
    )

    contact = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    cd = ImageDraw.Draw(contact)
    cd.ellipse(
        [foot_cx - pw * 0.22, foot_y - 2, foot_cx + pw * 0.18, foot_y + max(4, int(ph * 0.012))],
        fill=(20, 14, 10, 120),
    )
    canvas = Image.alpha_composite(canvas, contact.filter(ImageFilter.GaussianBlur(radius=2)))

    shifted = Image.new("L", (width, height), 0)
    shadow_alpha = person_alpha.point(lambda v: int(v * 0.35) if v > 20 else 0)
    shifted.paste(shadow_alpha, (left - max(10, int(pw * 0.12)), top + max(4, int(ph * 0.02))))
    shifted = shifted.filter(ImageFilter.GaussianBlur(radius=max(10, int(pw * 0.22))))
    wall_layer = Image.new("RGBA", (width, height), (20, 14, 10, 0))
    wall_layer.putalpha(shifted)
    return Image.alpha_composite(canvas, wall_layer)



def analyze_photo_frame_style(photo: Image.Image) -> dict:
    """Heuristic frame matching for the primary photo.

    Reliable path today: floral / soft / young-minimal.
    Other looks fall back to a simple neutral thin gallery frame.
    This is NOT a full scene classifier.
    """
    small = photo.convert("RGB").resize((64, 64), Image.Resampling.BILINEAR)
    px = list(small.getdata())
    # border/background ring
    border = [px[i] for i in range(len(px)) if (i < 128 or i >= len(px) - 128 or i % 64 < 4 or i % 64 >= 60)]
    center = [px[i] for i in range(len(px)) if 16 <= (i // 64) < 48 and 16 <= (i % 64) < 48]

    def stats(cells):
        n = max(1, len(cells))
        r = sum(c[0] for c in cells) / n
        g = sum(c[1] for c in cells) / n
        b = sum(c[2] for c in cells) / n
        luma = 0.2126 * r + 0.7152 * g + 0.0722 * b
        sat = sum(max(c) - min(c) for c in cells) / n
        return r, g, b, luma, sat

    br, bg, bb, bluma, bsat = stats(border)
    cr, cg, cb, cluma, csat = stats(center)

    warm = (br + bg) / 2 - bb
    yellow_hits = sum(1 for c in border if c[0] > 140 and c[1] > 120 and c[2] < c[1] - 15 and (c[0] + c[1]) / 2 > c[2] + 25)
    yellow_ratio = yellow_hits / max(1, len(border))
    soft_pastel = bluma > 145 and bsat < 70 and warm > 8
    floral_like = yellow_ratio > 0.12 or (warm > 25 and bluma > 130 and bsat > 28)
    bright_young = bluma > 150 and cluma > 120 and bsat < 90

    # Subject scale: approximate by center-vs-border contrast mass
    contrast = abs(cluma - bluma) + abs(csat - bsat)
    subject_fill = min(1.0, 0.35 + contrast / 120.0)  # larger subject -> higher

    if floral_like or soft_pastel or (bright_young and warm > 10):
        # Soft artistic but simple: warm ivory / light oak champagne
        profile = "floral_soft_young"
        confidence = "medium" if floral_like or soft_pastel else "low-medium"
        # border thickness ratio vs frame width — thinner when subject fills more
        border_ratio = 0.012 + (0.010 * (1.0 - subject_fill))
        mat_ratio = 0.018 + (0.010 * (1.0 - subject_fill))
        style = {
            "profile": profile,
            "confidence": confidence,
            "label": "花艺/柔和/年轻简约",
            "frame": (214, 198, 176),      # soft champagne wood
            "mat": (236, 228, 216),        # ivory mat
            "bevel": (190, 172, 150),
            "shadow_alpha": 70,
            "border_ratio": border_ratio,
            "mat_ratio": mat_ratio,
            "notes": "matched soft champagne/ivory simple frame for floral-young look",
        }
        return style

    # Fallback: simple thin neutral gallery frame (not heavy matte-black)
    border_ratio = 0.013 + (0.008 * (1.0 - subject_fill))
    mat_ratio = 0.020 + (0.008 * (1.0 - subject_fill))
    if bluma < 90:
        frame, mat, bevel = (48, 44, 40), (62, 58, 54), (72, 68, 64)
        label = "简洁中性深框（未识别为花艺类）"
    else:
        frame, mat, bevel = (96, 90, 84), (120, 114, 106), (140, 132, 122)
        label = "简洁中性浅灰框（未识别为花艺类）"
    return {
        "profile": "simple_neutral",
        "confidence": "low",
        "label": label,
        "frame": frame,
        "mat": mat,
        "bevel": bevel,
        "shadow_alpha": 90,
        "border_ratio": border_ratio,
        "mat_ratio": mat_ratio,
        "notes": "full auto style taxonomy not available; floral/soft/young has dedicated match, else neutral thin frame",
    }


def _detect_custom_frame_opening(frame_rgba: Image.Image) -> tuple[int, int, int, int]:
    """Detect transparent or near-white inner window of a custom uploaded frame image."""
    w, h = frame_rgba.size
    a = frame_rgba.split()[-1]
    # Check if center region is transparent
    cx, cy = w // 2, h // 2
    center_alpha = a.getpixel((cx, cy))
    if center_alpha < 120:
        # Find bounding box of transparent interior (invert alpha)
        inv = a.point(lambda v: 255 if v < 120 else 0)
        # Focus inside 4% margin to avoid outer transparent padding
        mx, my = max(2, int(w * 0.04)), max(2, int(h * 0.04))
        inner = inv.crop((mx, my, w - mx, h - my)).getbbox()
        if inner:
            x0, y0, x1, y1 = inner[0] + mx, inner[1] + my, inner[2] + mx, inner[3] + my
            if (x1 - x0) > w * 0.35 and (y1 - y0) > h * 0.35:
                return (x0, y0, x1, y1)
    else:
        # Check if center is near-white (e.g. JPG frame mockup on white interior)
        rgb = frame_rgba.convert("RGB")
        cr, cg, cb = rgb.getpixel((cx, cy))
        if cr > 235 and cg > 235 and cb > 235:
            gray = rgb.convert("L")
            inv = gray.point(lambda v: 255 if v > 235 else 0)
            mx, my = max(2, int(w * 0.05)), max(2, int(h * 0.05))
            inner = inv.crop((mx, my, w - mx, h - my)).getbbox()
            if inner:
                x0, y0, x1, y1 = inner[0] + mx, inner[1] + my, inner[2] + mx, inner[3] + my
                if (x1 - x0) > w * 0.35 and (y1 - y0) > h * 0.35:
                    return (x0, y0, x1, y1)
    # Fallback proportional opening
    pad_x = max(8, int(w * 0.10))
    pad_y = max(8, int(h * 0.10))
    return (pad_x, pad_y, w - pad_x, h - pad_y)


def _resolve_runtime_frame_style(photo: Image.Image, frame_style=None, frame_config=None) -> dict:
    """Merge auto photo-style matching with preset and user frame_config overrides."""
    from backend.frame_assets import (
        BUILTIN_FRAME_MAP,
        derive_mat_color,
        hex_to_rgb,
        normalize_frame_config,
    )

    auto_style = dict(frame_style or analyze_photo_frame_style(photo))
    auto_style.setdefault("texture", "matte")
    cfg = normalize_frame_config(frame_config)
    pid = cfg.get("preset_id") or "auto"

    if cfg.get("custom_frame_path") and os.path.isfile(cfg["custom_frame_path"]):
        auto_style["custom_frame_path"] = cfg["custom_frame_path"]
        if cfg.get("border_ratio") is not None:
            auto_style["border_ratio"] = float(cfg["border_ratio"])
        return auto_style

    if pid != "auto" and pid in BUILTIN_FRAME_MAP:
        preset = BUILTIN_FRAME_MAP[pid]
        frgb = hex_to_rgb(preset["color"])
        mrgb = hex_to_rgb(preset.get("mat_color") or "")
        auto_style["frame"] = frgb
        auto_style["mat"] = mrgb
        auto_style["bevel"] = tuple(max(0, c - 22) for c in frgb)
        auto_style["texture"] = preset.get("texture", "matte")
        auto_style["border_ratio"] = float(preset.get("border_ratio", 0.020))
        auto_style["mat_ratio"] = max(0.016, min(0.032, float(preset.get("border_ratio", 0.020)) * 0.95))
        auto_style["user_edited"] = True

    if cfg.get("color"):
        frgb = hex_to_rgb(cfg["color"], fallback=tuple(auto_style["frame"]))
        auto_style["frame"] = frgb
        auto_style["bevel"] = tuple(max(0, c - 22) for c in frgb)
        # Keep preset mat if color matches preset; otherwise harmonize mat color
        if pid == "auto" or (pid in BUILTIN_FRAME_MAP and cfg["color"].upper() != BUILTIN_FRAME_MAP[pid]["color"].upper()):
            auto_style["mat"] = derive_mat_color(frgb)
        auto_style["user_edited"] = True

    if cfg.get("texture"):
        auto_style["texture"] = cfg["texture"]
        auto_style["user_edited"] = True

    if cfg.get("border_ratio") is not None:
        br = float(cfg["border_ratio"])
        auto_style["border_ratio"] = br
        auto_style["mat_ratio"] = max(0.014, min(0.030, 0.028 - (br - 0.018) * 0.25))
        auto_style["user_edited"] = True

    return auto_style


def mount_gallery_frame(canvas, photo, fx, fy, fw, fh, frame_style=None, frame_config=None):
    """Mount photo with procedural textured frame (or custom uploaded frame)."""
    from backend.frame_assets import render_material_strip

    width, height = canvas.size
    fx, fy, fw, fh = int(fx), int(fy), max(40, int(fw)), max(40, int(fh))
    style = _resolve_runtime_frame_style(photo, frame_style=frame_style, frame_config=frame_config)

    shadow_alpha = int(style.get("shadow_alpha", 86))
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(shadow)
    off_x = max(6, int(fw * 0.018))
    off_y = max(8, int(fh * 0.016))
    sdraw.rectangle([fx + off_x, fy + off_y, fx + fw + off_x, fy + fh + off_y], fill=(20, 16, 12, shadow_alpha))
    canvas = Image.alpha_composite(
        canvas, shadow.filter(ImageFilter.GaussianBlur(radius=max(8, int(fw * 0.016))))
    )

    custom_path = style.get("custom_frame_path")
    if custom_path and os.path.isfile(custom_path):
        with Image.open(custom_path) as cf_src:
            cf = cf_src.convert("RGBA").resize((fw, fh), Image.Resampling.LANCZOS)
        ox0, oy0, ox1, oy1 = _detect_custom_frame_opening(cf)
        # If custom frame has opaque white center, punch out opening so photo shows cleanly
        center_a = cf.split()[-1].getpixel((fw // 2, fh // 2))
        mat_pad = max(4, int(min(ox1 - ox0, oy1 - oy0) * 0.03))
        frame_box = Image.new("RGBA", (fw, fh), (244, 240, 234, 255))
        inner_w = max(20, (ox1 - ox0) - 2 * mat_pad)
        inner_h = max(20, (oy1 - oy0) - 2 * mat_pad)
        fitted = ImageOps.contain(photo.convert("RGB"), (inner_w, inner_h), method=Image.Resampling.LANCZOS)
        px0 = ox0 + mat_pad + (inner_w - fitted.width) // 2
        py0 = oy0 + mat_pad + (inner_h - fitted.height) // 2
        frame_box.paste(fitted.convert("RGBA"), (px0, py0))
        if center_a >= 120:
            # Make inner rectangle transparent on cf so photo underneath shows
            cf_a = cf.split()[-1]
            ImageDraw.Draw(cf_a).rectangle([ox0, oy0, ox1, oy1], fill=0)
            cf.putalpha(cf_a)
        frame_box = Image.alpha_composite(frame_box, cf)
        canvas.alpha_composite(frame_box, (fx, fy))
        return canvas

    frame_color = tuple(style["frame"])
    mat_color = tuple(style["mat"])
    bevel_color = tuple(style["bevel"])
    texture = str(style.get("texture") or "matte")
    border_ratio = float(style.get("border_ratio", 0.018))
    mat_ratio = float(style.get("mat_ratio", 0.022))

    frame_border = max(4, int(round(fw * border_ratio)))
    mat_pad = max(6, int(round(fw * mat_ratio)))
    if not style.get("user_edited"):
        frame_border = min(frame_border, max(4, int(fw * 0.028)))
        mat_pad = min(mat_pad, max(6, int(fw * 0.036)))
    else:
        frame_border = min(frame_border, max(8, int(fw * 0.075)))
        mat_pad = min(mat_pad, max(6, int(fw * 0.040)))

    # 3D side bevel on right/bottom edge
    draw = ImageDraw.Draw(canvas)
    bevel = max(2, int(fw * 0.006))
    draw.rectangle([fx + fw, fy + bevel, fx + fw + bevel, fy + fh + bevel], fill=bevel_color + (255,))
    draw.rectangle([fx + bevel, fy + fh, fx + fw + bevel, fy + fh + bevel], fill=bevel_color + (255,))

    # Build textured 4-bar mitered frame
    frame_layer = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    top_strip = render_material_strip(fw, frame_border, frame_color, texture, horizontal=True, seed=11).convert("RGBA")
    bot_strip = render_material_strip(fw, frame_border, frame_color, texture, horizontal=True, seed=23).convert("RGBA")
    left_strip = render_material_strip(frame_border, fh, frame_color, texture, horizontal=False, seed=37).convert("RGBA")
    right_strip = render_material_strip(frame_border, fh, frame_color, texture, horizontal=False, seed=53).convert("RGBA")

    def _shade(bar: Image.Image, delta: int) -> Image.Image:
        r, g, b, a = bar.split()
        r = r.point(lambda v: max(0, min(255, v + delta)))
        g = g.point(lambda v: max(0, min(255, v + delta)))
        b = b.point(lambda v: max(0, min(255, v + delta)))
        return Image.merge("RGBA", (r, g, b, a))

    frame_layer.paste(_shade(top_strip, 9), (0, 0))
    frame_layer.paste(_shade(bot_strip, -10), (0, fh - frame_border))

    lmask = Image.new("L", (frame_border, fh), 0)
    ImageDraw.Draw(lmask).polygon(
        [(0, 0), (frame_border, frame_border), (frame_border, fh - frame_border), (0, fh)], fill=255
    )
    frame_layer.paste(_shade(left_strip, 5), (0, 0), lmask)

    rmask = Image.new("L", (frame_border, fh), 0)
    ImageDraw.Draw(rmask).polygon(
        [(frame_border, 0), (0, frame_border), (0, fh - frame_border), (frame_border, fh)], fill=255
    )
    frame_layer.paste(_shade(right_strip, -7), (fw - frame_border, 0), rmask)

    fd = ImageDraw.Draw(frame_layer)
    # Subtle miter seams & studio outer highlight
    seam = tuple(max(0, c - 24) for c in frame_color) + (95,)
    fd.line([(0, 0), (frame_border, frame_border)], fill=seam, width=1)
    fd.line([(fw - 1, 0), (fw - frame_border, frame_border)], fill=seam, width=1)
    fd.line([(0, fh - 1), (frame_border, fh - frame_border)], fill=seam, width=1)
    fd.line([(fw - 1, fh - 1), (fw - frame_border, fh - frame_border)], fill=seam, width=1)

    inset = max(1, frame_border // 4)
    hi = tuple(min(255, c + 18) for c in frame_color) + (150,)
    fd.rectangle([inset, inset, fw - 1 - inset, fh - 1 - inset], outline=hi, width=1)

    ix0, iy0 = frame_border, frame_border
    ix1, iy1 = fw - frame_border, fh - frame_border
    fd.rectangle([ix0, iy0, ix1, iy1], fill=mat_color + (255,))
    # Subtle inner lip shadow from frame onto mat
    fd.rectangle([ix0, iy0, ix1, iy1], outline=(24, 18, 14, 72), width=max(1, min(3, frame_border // 6)))

    inner_w = max(20, (ix1 - ix0) - 2 * mat_pad)
    inner_h = max(20, (iy1 - iy0) - 2 * mat_pad)
    fitted = ImageOps.contain(photo.convert("RGB"), (inner_w, inner_h), method=Image.Resampling.LANCZOS)
    px0 = ix0 + mat_pad + (inner_w - fitted.width) // 2
    py0 = iy0 + mat_pad + (inner_h - fitted.height) // 2
    frame_layer.paste(fitted.convert("RGBA"), (px0, py0))

    canvas.alpha_composite(frame_layer, (fx, fy))
    return canvas


def enhance_wall_dimension(wall_rgb: Image.Image) -> Image.Image:
    """Lift clarity/luminosity; do not force a warm-brown palette."""
    img = ImageEnhance.Brightness(wall_rgb).enhance(1.06)
    img = ImageEnhance.Contrast(img).enhance(1.08)
    img = ImageEnhance.Color(img).enhance(1.02)
    blur = img.filter(ImageFilter.GaussianBlur(radius=1.2))
    highpass = ImageChops.subtract(img, blur)
    img = ImageChops.add(img, ImageEnhance.Brightness(highpass).enhance(0.45), scale=1.0)
    return Image.blend(img, ImageEnhance.Brightness(img).enhance(1.08), 0.16)


def _wall_luma(wall: Image.Image, width: int, height: int) -> float:
    sample = wall.crop((0, int(height * 0.15), int(width * 0.45), int(height * 0.85))).convert("L")
    return sum(sample.getdata()) / max(1, sample.width * sample.height)


def signature_anchor(width, height, copy_right_x=None, copy_bottom_y=None, sig_override=None):
    """Shared placement rule for font signatures and uploaded real signatures."""
    scale = 1.0
    if isinstance(sig_override, dict) and sig_override:
        scale = max(0.45, min(2.4, float(sig_override.get("scale", 1.0))))
        target_h = max(18, int(round(height * SIGNATURE["height"] * scale)))
        max_w = max(40, int(round(width * SIGNATURE["max_width"] * scale)))
        right = int(round(width * max(0.05, min(0.98, float(sig_override.get("right", SIGNATURE["right"]))))))
        top = int(round(height * max(0.02, min(0.92, float(sig_override.get("top", SIGNATURE["top"]))))))
        return target_h, max_w, right, top

    target_h = max(22, int(height * SIGNATURE["height"]))
    max_w = int(width * SIGNATURE["max_width"])
    right = int(width * SIGNATURE["right"]) if copy_right_x is None else int(copy_right_x)
    top = int(height * SIGNATURE["top"])
    if copy_bottom_y is not None:
        top = max(top, int(copy_bottom_y) + int(height * 0.042))
    top = min(top, int(height * 0.78))
    return target_h, max_w, right, top


def _signature_ink(wall_luma):
    if wall_luma < 115:
        return (236, 228, 214, 210), (210, 200, 185, 70)
    return (42, 34, 28, 210), (30, 24, 20, 70)


def draw_handwriting_signature(
    canvas,
    text,
    wall_luma,
    copy_right_x=None,
    copy_bottom_y=None,
    font_path="",
    sig_override=None,
):
    text = (text or "").strip()
    if not text:
        return canvas
    width, height = canvas.size
    target_h, max_w, right, top = signature_anchor(
        width, height, copy_right_x, copy_bottom_y, sig_override=sig_override
    )
    size = target_h
    probe = ImageDraw.Draw(Image.new("RGBA", (8, 8)))
    font = _load_handwriting_font(size, font_path=font_path)
    for _ in range(12):
        font = _load_handwriting_font(size, font_path=font_path)
        bbox = probe.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        if tw <= max_w and th <= int(target_h * 1.25):
            break
        size = max(14, int(size * 0.9))

    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    bbox = ld.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    x = max(4, min(width - tw - 4, right - tw))
    y = max(4, min(height - target_h - 4, top))
    ink, under = _signature_ink(wall_luma)
    ld.text((x + 1, y + 1), text, font=font, fill=under)
    ld.text((x, y), text, font=font, fill=ink)
    return Image.alpha_composite(canvas, layer.filter(ImageFilter.GaussianBlur(radius=0.45)))


def draw_uploaded_signature(
    canvas,
    alpha_img,
    wall_luma,
    copy_right_x=None,
    copy_bottom_y=None,
    sig_override=None,
):
    """Place an extracted real handwritten signature (L alpha, cropped to strokes)."""
    if alpha_img is None:
        return canvas
    width, height = canvas.size
    target_h, max_w, right, top = signature_anchor(
        width, height, copy_right_x, copy_bottom_y, sig_override=sig_override
    )
    box_h = max(1, int(target_h * 1.25))
    sw, sh = alpha_img.size
    scale = min(max_w / max(1, sw), box_h / max(1, sh))
    tw = max(1, int(round(sw * scale)))
    th = max(1, int(round(sh * scale)))
    sig = alpha_img.resize((tw, th), Image.Resampling.LANCZOS)
    ink, under = _signature_ink(wall_luma)
    x = max(4, min(width - tw - 4, right - tw))
    y = top + max(0, (target_h - th) // 2) if th < target_h else top
    y = max(4, min(y, height - th - 1))

    layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (tw, th), under[:3] + (0,))
    shadow.putalpha(sig.point(lambda v: int(v * under[3] / 255.0)))
    layer.alpha_composite(shadow, (max(0, x + 1), max(0, y + 1)))
    body = Image.new("RGBA", (tw, th), ink[:3] + (0,))
    body.putalpha(sig.point(lambda v: int(v * ink[3] / 255.0)))
    layer.alpha_composite(body, (max(0, x), max(0, y)))
    return Image.alpha_composite(canvas, layer.filter(ImageFilter.GaussianBlur(radius=0.45)))


def measure_copy_anchor(copy_item, width, height):
    """Compute copy right/bottom exactly as blend_copy_template does, without drawing."""
    path = copy_item.get("file_path") if copy_item else None
    if not path or not os.path.isfile(path):
        return None, None
    with Image.open(path) as copy_src:
        copy_img = copy_src.convert("RGB")
    copy_resized = ImageOps.fit(copy_img, (width, height), method=Image.Resampling.LANCZOS)
    gray = copy_resized.convert("L")
    alpha = gray.point(lambda v: 0 if v > 225 else min(230, int((230 - v) * 1.15)))
    crop_top = int(height * 0.18)
    a = alpha.crop((0, crop_top, int(width * 0.45), int(height * 0.78)))
    bbox = a.point(lambda v: 255 if v > 20 else 0).getbbox()
    copy_right = bbox[2] if bbox else int(width * SIGNATURE["right"])
    copy_bottom = (crop_top + bbox[3]) if bbox else None
    return copy_right, copy_bottom


def apply_signature_to_image(
    img_bytes,
    copy_item,
    signature_text="",
    signature_font_path="",
    signature_alpha=None,
    layout_overrides=None,
):
    """Overlay the chosen signature on an externally generated image (local only)."""
    if signature_alpha is None and not (signature_text and signature_text.strip()):
        return img_bytes
    with Image.open(io.BytesIO(img_bytes)) as src:
        fmt = (src.format or "JPEG").upper()
        canvas = src.convert("RGBA")
    width, height = canvas.size
    wall_luma = _wall_luma(canvas.convert("RGB"), width, height)
    copy_right, copy_bottom = measure_copy_anchor(copy_item or {}, width, height)
    sig_ov = layout_overrides.get("signature") if isinstance(layout_overrides, dict) else None
    if signature_alpha is not None:
        canvas = draw_uploaded_signature(
            canvas, signature_alpha, wall_luma, copy_right, copy_bottom, sig_override=sig_ov
        )
    else:
        canvas = draw_handwriting_signature(
            canvas,
            signature_text.strip(),
            wall_luma,
            copy_right_x=copy_right,
            copy_bottom_y=copy_bottom,
            font_path=signature_font_path,
            sig_override=sig_ov,
        )
    buf = io.BytesIO()
    if fmt == "PNG":
        canvas.save(buf, format="PNG")
    else:
        canvas.convert("RGB").save(buf, format="JPEG", quality=93, optimize=True)
    return buf.getvalue()


def blend_copy_template(canvas, wall, copy_item, width, height, copy_override=None):
    path = copy_item.get("file_path") if copy_item else None
    if not path or not os.path.isfile(path):
        return canvas, None, None
    with Image.open(path) as copy_src:
        copy_img = copy_src.convert("RGB")
    copy_resized = ImageOps.fit(copy_img, (width, height), method=Image.Resampling.LANCZOS)
    gray = copy_resized.convert("L")
    left_luma = _wall_luma(wall, width, height)
    ink_color = (242, 236, 224) if left_luma < 115 else (34, 30, 27)
    alpha = gray.point(lambda v: 0 if v > 225 else min(230, int((230 - v) * 1.15)))

    dx = 0.0
    dy = 0.0
    scale = 1.0
    if isinstance(copy_override, dict) and copy_override:
        dx = max(-0.45, min(0.65, float(copy_override.get("dx", 0.0))))
        dy = max(-0.45, min(0.45, float(copy_override.get("dy", 0.0))))
        scale = max(0.50, min(1.85, float(copy_override.get("scale", 1.0))))

    if abs(dx) > 1e-4 or abs(dy) > 1e-4 or abs(scale - 1.0) > 1e-3:
        # Transform ink alpha around its content center
        full_bbox = alpha.point(lambda v: 255 if v > 20 else 0).getbbox()
        if full_bbox:
            bx0, by0, bx1, by1 = full_bbox
            crop_a = alpha.crop(full_bbox)
            nw = max(4, int(round((bx1 - bx0) * scale)))
            nh = max(4, int(round((by1 - by0) * scale)))
            scaled_a = crop_a.resize((nw, nh), Image.Resampling.LANCZOS)
            cx = (bx0 + bx1) / 2.0 + dx * width
            cy = (by0 + by1) / 2.0 + dy * height
            nx0 = int(round(cx - nw / 2.0))
            ny0 = int(round(cy - nh / 2.0))
            new_alpha = Image.new("L", (width, height), 0)
            new_alpha.paste(scaled_a, (nx0, ny0))
            alpha = new_alpha

    ink_layer = Image.new("RGBA", (width, height), ink_color + (0,))
    ink_layer.putalpha(alpha)
    canvas = Image.alpha_composite(canvas, ink_layer)

    bbox_full = alpha.point(lambda v: 255 if v > 20 else 0).getbbox()
    if bbox_full:
        copy_right = bbox_full[2]
        copy_bottom = bbox_full[3]
    else:
        copy_right = int(width * SIGNATURE["right"])
        copy_bottom = None
    return canvas, copy_right, copy_bottom


def compose_local_lightwall(
    style,
    copy_item,
    photo_paths,
    width,
    height,
    item_index=0,
    signature_text="",
    signature_font_path="",
    signature_alpha=None,
    frame_config=None,
    layout_overrides=None,
):
    """Compose with the selected wall template; respects frame_config & layout_overrides."""
    wall_path = style["file_path"]
    with Image.open(wall_path) as wall_src:
        wall = wall_src.convert("RGB")
    wall = ImageOps.fit(wall, (width, height), method=Image.Resampling.LANCZOS, centering=(0.5, 0.5))

    photos = []
    for p in photo_paths[:2]:
        if p and os.path.isfile(p):
            with Image.open(p) as im:
                photos.append(im.convert("RGB"))

    if photos:
        small = photos[0].resize((32, 32), Image.Resampling.BILINEAR)
        px = list(small.getdata())
        border_px = [
            px[i]
            for i in range(len(px))
            if (i < 64 or i >= len(px) - 64 or i % 32 < 3 or i % 32 >= 29)
        ]
        avg_r = sum(c[0] for c in border_px) // max(1, len(border_px))
        avg_g = sum(c[1] for c in border_px) // max(1, len(border_px))
        avg_b = sum(c[2] for c in border_px) // max(1, len(border_px))
        tint = Image.new("RGB", (width, height), (avg_r, avg_g, avg_b))
        blend_alpha = min(0.22, 0.12 + item_index * 0.02)
        wall = Image.blend(wall, tint, blend_alpha)
        wall = ImageEnhance.Brightness(wall).enhance(0.96 - item_index * 0.01)
        wall = ImageEnhance.Contrast(wall).enhance(1.08 + item_index * 0.01)
        wall = enhance_wall_dimension(wall)

    canvas = wall.convert("RGBA")
    is_wide = width >= int(height * 1.35)
    wall_luma = _wall_luma(wall, width, height)

    overrides = layout_overrides if isinstance(layout_overrides, dict) else {}
    copy_ov = overrides.get("copy")
    frame_ov = overrides.get("frame")
    sig_ov = overrides.get("signature")

    canvas, copy_right, copy_bottom = blend_copy_template(
        canvas, wall, copy_item or {}, width, height, copy_override=copy_ov
    )

    if photos:
        frame_style = analyze_photo_frame_style(photos[0])
        has_frame_ov = isinstance(frame_ov, dict) and bool(frame_ov)
        shift = 0 if has_frame_ov else (item_index % 3 - 1) * int(width * 0.004)
        if has_frame_ov:
            fw = max(60, int(round(width * max(0.10, min(0.88, float(frame_ov.get("width", FRAME["width"])))))))
            fh = max(60, int(round(height * max(0.15, min(0.92, float(frame_ov.get("height", FRAME["height"])))))))
            fx = int(round(width * max(0.01, min(0.92, float(frame_ov.get("left", FRAME["left"]))))))
            fy = int(round(height * max(0.01, min(0.90, float(frame_ov.get("top", FRAME["top"]))))))
            fx = min(fx, max(0, width - fw - 4))
            fy = min(fy, max(0, height - fh - 4))
        elif is_wide:
            fw = int(width * FRAME["width"])
            fh = int(height * FRAME["height"])
            fx = int(width * FRAME["left"]) + shift
            fy = int(height * FRAME["top"])
        else:
            fh = int(height * 0.72)
            fw = min(int(width * 0.68), int(fh * 0.72))
            fx = (width - fw) // 2 + shift
            fy = int(height * 0.14)

        canvas = mount_gallery_frame(
            canvas, photos[0], fx, fy, fw, fh, frame_style=frame_style, frame_config=frame_config
        )

        if len(photos) >= 2:
            if is_wide:
                figure = prepare_outside_figure(photos[1])
                target_h = int(height * OUTSIDE_FIGURE["height"])
                scale = target_h / max(1, figure.height)
                target_w = max(8, int(figure.width * scale))
                figure = figure.resize((target_w, target_h), Image.Resampling.LANCZOS)
                default_left = int(width * OUTSIDE_FIGURE["left"])
                if has_frame_ov:
                    # Keep outside figure standing naturally beside the frame right edge
                    default_left = max(fx + fw + int(width * 0.015), min(width - target_w - int(width * 0.015), fx + fw + int(width * 0.025)))
                left = min(default_left, width - target_w - int(width * 0.01))
                top = min(int(height * OUTSIDE_FIGURE["top"]), height - target_h - int(height * 0.01))
                person_box = (left, top, left + target_w, top + target_h)
                canvas = _draw_outside_shadows(canvas, person_box, figure.split()[-1])
                canvas.alpha_composite(figure, (left, top))
            elif height >= width:
                figure = prepare_outside_figure(photos[1])
                target_h = int(height * 0.28)
                scale = target_h / max(1, figure.height)
                target_w = max(8, int(figure.width * scale))
                figure = figure.resize((target_w, target_h), Image.Resampling.LANCZOS)
                left = min(width - target_w - int(width * 0.04), fx + fw + int(width * 0.02))
                top = min(height - target_h - int(height * 0.03), fy + int(fh * 0.55))
                person_box = (left, top, left + target_w, top + target_h)
                canvas = _draw_outside_shadows(canvas, person_box, figure.split()[-1])
                canvas.alpha_composite(figure, (left, top))

    if signature_alpha is not None:
        # Uploaded real handwriting takes precedence over the typed name.
        canvas = draw_uploaded_signature(
            canvas,
            signature_alpha,
            wall_luma,
            copy_right_x=copy_right,
            copy_bottom_y=copy_bottom,
            sig_override=sig_ov,
        )
    elif signature_text and signature_text.strip():
        canvas = draw_handwriting_signature(
            canvas,
            signature_text.strip(),
            wall_luma,
            copy_right_x=copy_right,
            copy_bottom_y=copy_bottom,
            font_path=signature_font_path,
            sig_override=sig_ov,
        )

    out = canvas.convert("RGB")
    buf = io.BytesIO()
    out.save(buf, format="JPEG", quality=93, optimize=True)
    return buf.getvalue()
