# -*- coding: utf-8 -*-
"""Built-in gallery frame presets, procedural material textures, and custom frame uploads."""

from __future__ import annotations

import io
import math
import os
import random
import uuid

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from backend.config import ALLOWED_IMAGE_EXTS, FRAME_CUSTOM_DIR, FRAME_PRESETS_DIR, MAX_UPLOAD_BYTES

FRAME_TEXTURES = [
    {"id": "matte", "name": "哑光纯色", "desc": "细腻柔雾哑光漆面，百搭简约"},
    {"id": "wood", "name": "细腻木纹", "desc": "自然原木纵横纹理，温润亲和"},
    {"id": "brushed", "name": "拉丝金属", "desc": "极细拉丝金属微光，轻奢现代"},
    {"id": "plaster", "name": "艺术肌理", "desc": "微颗粒艺术石膏肌理，画廊质感"},
    {"id": "linen", "name": "宣纸亚麻纹", "desc": "柔和织物亚麻细纹，文艺静谧"},
]
TEXTURE_NAME_MAP = {t["id"]: t["name"] for t in FRAME_TEXTURES}

BUILTIN_FRAMES = [
    {
        "id": "auto",
        "name": "智能匹配",
        "subtitle": "按主片风格自动匹配（花艺默认柔雾象牙/浅香槟）",
        "color": "#D6C6B0",
        "mat_color": "#ECE4D8",
        "texture": "matte",
        "border_ratio": 0.018,
        "is_builtin": True,
    },
    {
        "id": "ivory_floral",
        "name": "柔雾象牙",
        "subtitle": "年轻花艺 · 细腻柔白哑光",
        "color": "#EFEAE0",
        "mat_color": "#FAF7F2",
        "texture": "matte",
        "border_ratio": 0.020,
        "is_builtin": True,
    },
    {
        "id": "champagne_brush",
        "name": "柔香槟金",
        "subtitle": "轻奢艺术 · 细腻拉丝",
        "color": "#D4C0A1",
        "mat_color": "#F2ECE3",
        "texture": "brushed",
        "border_ratio": 0.018,
        "is_builtin": True,
    },
    {
        "id": "warm_oak",
        "name": "浅暖白橡木",
        "subtitle": "自然温润 · 浅色木纹",
        "color": "#C9AE8B",
        "mat_color": "#F3EDE4",
        "texture": "wood",
        "border_ratio": 0.028,
        "is_builtin": True,
    },
    {
        "id": "art_plaster",
        "name": "艺术石膏浅灰",
        "subtitle": "画廊感 · 微颗粒艺术肌理",
        "color": "#CFCBC4",
        "mat_color": "#F2F0EC",
        "texture": "plaster",
        "border_ratio": 0.024,
        "is_builtin": True,
    },
    {
        "id": "matte_black",
        "name": "极简哑黑金属",
        "subtitle": "现代高级 · 细哑光金属",
        "color": "#232120",
        "mat_color": "#343230",
        "texture": "brushed",
        "border_ratio": 0.016,
        "is_builtin": True,
    },
    {
        "id": "antique_bronze",
        "name": "暖古铜拉丝",
        "subtitle": "复古质感 · 暖铜微拉丝",
        "color": "#7D6349",
        "mat_color": "#EAE1D5",
        "texture": "brushed",
        "border_ratio": 0.024,
        "is_builtin": True,
    },
    {
        "id": "walnut_grain",
        "name": "胡桃木细纹",
        "subtitle": "沉稳经典 · 深木纹理",
        "color": "#5C4030",
        "mat_color": "#ECE4DA",
        "texture": "wood",
        "border_ratio": 0.032,
        "is_builtin": True,
    },
]
BUILTIN_FRAME_MAP = {f["id"]: f for f in BUILTIN_FRAMES}


def hex_to_rgb(hex_color: str, fallback=(214, 198, 176)) -> tuple[int, int, int]:
    s = (hex_color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return fallback
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return fallback


def rgb_to_hex(rgb: tuple[int, int, int]) -> str:
    r, g, b = [max(0, min(255, int(c))) for c in rgb[:3]]
    return f"#{r:02X}{g:02X}{b:02X}"


def derive_mat_color(frame_rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    luma = 0.2126 * frame_rgb[0] + 0.7152 * frame_rgb[1] + 0.0722 * frame_rgb[2]
    if luma < 52:
        # Dark modern metal frame -> dark charcoal mat or warm off-white gallery mat
        return (min(255, frame_rgb[0] + 18), min(255, frame_rgb[1] + 17), min(255, frame_rgb[2] + 16))
    # Soft warm gallery off-white mat harmonized with frame hue
    return (
        min(255, int(242 * 0.85 + frame_rgb[0] * 0.15)),
        min(255, int(238 * 0.85 + frame_rgb[1] * 0.15)),
        min(255, int(231 * 0.85 + frame_rgb[2] * 0.15)),
    )


def _clamp_rgb(r: float, g: float, b: float) -> tuple[int, int, int]:
    return (max(0, min(255, int(r))), max(0, min(255, int(g))), max(0, min(255, int(b))))


def render_material_strip(
    width: int,
    height: int,
    color_rgb: tuple[int, int, int],
    texture: str = "matte",
    horizontal: bool = True,
    seed: int = 17,
) -> Image.Image:
    """Render a realistic procedural texture strip for a frame bar."""
    w = max(2, int(width))
    h = max(2, int(height))
    tex = (texture or "matte").lower()
    r0, g0, b0 = color_rgb

    # Build a compact tile (up to 160px along grain, 64px across) then resize/tile for speed
    tw = min(w, 160) if horizontal else min(w, 64)
    th = min(h, 64) if horizontal else min(h, 160)
    tw = max(4, tw)
    th = max(4, th)

    rng = random.Random(seed)
    img = Image.new("RGB", (tw, th), color_rgb)
    px = img.load()

    if tex == "wood":
        # Flowing wood grain fibers along the bar length
        phase_a = rng.uniform(0, 6.28)
        phase_b = rng.uniform(0, 6.28)
        row_offsets = [rng.uniform(-7, 7) for _ in range(th if horizontal else tw)]
        for y in range(th):
            for x in range(tw):
                u = x if horizontal else y
                v = y if horizontal else x
                wave = (
                    math.sin(v * 0.65 + math.sin(u * 0.045 + phase_a) * 2.2) * 10.5
                    + math.sin(v * 1.45 + u * 0.02 + phase_b) * 5.0
                    + row_offsets[v] * 0.65
                )
                fine = rng.uniform(-2.2, 2.2)
                delta = wave + fine
                # Wood grain darkens slightly warmer
                px[x, y] = _clamp_rgb(r0 + delta, g0 + delta * 0.88, b0 + delta * 0.72)
    elif tex == "brushed":
        # Fine anisotropic brushed metal streaks + subtle longitudinal sheen
        line_bias = [rng.uniform(-11, 11) for _ in range(th if horizontal else tw)]
        span = max(1, (tw if horizontal else th) - 1)
        for y in range(th):
            for x in range(tw):
                u = x if horizontal else y
                v = y if horizontal else x
                sheen = math.sin((u / span) * math.pi) * 12.0 - 4.0
                streak = line_bias[v] * 0.75 + rng.uniform(-3.0, 3.0)
                delta = sheen + streak
                px[x, y] = _clamp_rgb(r0 + delta, g0 + delta, b0 + delta)
    elif tex == "plaster":
        # Micro-mineral plaster texture with organic matte variation
        for y in range(th):
            for x in range(tw):
                cloud = math.sin(x * 0.14 + y * 0.11) * 5.5 + math.cos(x * 0.07 - y * 0.19) * 4.5
                speck = rng.uniform(-9.5, 9.5)
                delta = cloud + speck
                px[x, y] = _clamp_rgb(r0 + delta, g0 + delta * 0.98, b0 + delta * 0.95)
    elif tex == "linen":
        # Subtle woven linen / Xuan paper cross-hatch
        for y in range(th):
            for x in range(tw):
                warp = 5.5 if (x % 3 == 0) else -2.0
                weft = 5.0 if (y % 3 == 0) else -2.0
                jitter = rng.uniform(-3.5, 3.5)
                delta = warp * 0.6 + weft * 0.6 + jitter
                px[x, y] = _clamp_rgb(r0 + delta, g0 + delta * 0.97, b0 + delta * 0.93)
    else:
        # Matte: subtle studio micro-grain + soft light gradient across profile
        span = max(1, (th if horizontal else tw) - 1)
        for y in range(th):
            for x in range(tw):
                across = (y if horizontal else x) / span
                grad = (0.5 - across) * 10.0
                micro = rng.uniform(-1.8, 1.8)
                delta = grad + micro
                px[x, y] = _clamp_rgb(r0 + delta, g0 + delta, b0 + delta)

    if (tw, th) != (w, h):
        img = img.resize((w, h), Image.Resampling.BILINEAR)
    return img


def render_frame_sample_image(preset: dict, width: int = 720, height: int = 540) -> Image.Image:
    """Render a studio gallery preview card for a built-in frame preset."""
    # Warm soft gallery wall backdrop
    bg = Image.new("RGB", (width, height), (235, 229, 220))
    draw_bg = ImageDraw.Draw(bg)
    # Soft diagonal wall light gradient
    for y in range(height):
        t = y / max(1, height - 1)
        r = int(241 - t * 18)
        g = int(236 - t * 19)
        b = int(228 - t * 18)
        draw_bg.line([(0, y), (width, y)], fill=(r, g, b))

    canvas = bg.convert("RGBA")

    # Frame geometry centered on card
    fw = int(width * 0.66)
    fh = int(height * 0.74)
    fx = (width - fw) // 2
    fy = (height - fh) // 2

    frame_rgb = hex_to_rgb(preset.get("color", "#D6C6B0"))
    mat_rgb = hex_to_rgb(preset.get("mat_color") or rgb_to_hex(derive_mat_color(frame_rgb)))
    texture = preset.get("texture", "matte")
    border_ratio = float(preset.get("border_ratio", 0.022))
    # Slightly emphasize border on thumbnail so material texture is clearly visible
    border_px = max(12, min(int(fw * 0.14), int(fw * max(0.038, border_ratio * 2.1))))
    mat_px = max(14, int(fw * 0.055))

    # Drop shadow
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rectangle([fx + 10, fy + 14, fx + fw + 10, fy + fh + 14], fill=(24, 19, 14, 78))
    canvas = Image.alpha_composite(canvas, shadow.filter(ImageFilter.GaussianBlur(radius=12)))

    # 4 mitered bars with texture
    frame_layer = Image.new("RGBA", (fw, fh), (0, 0, 0, 0))
    top_strip = render_material_strip(fw, border_px, frame_rgb, texture, horizontal=True, seed=11).convert("RGBA")
    bot_strip = render_material_strip(fw, border_px, frame_rgb, texture, horizontal=True, seed=23).convert("RGBA")
    left_strip = render_material_strip(border_px, fh, frame_rgb, texture, horizontal=False, seed=37).convert("RGBA")
    right_strip = render_material_strip(border_px, fh, frame_rgb, texture, horizontal=False, seed=53).convert("RGBA")

    # Apply subtle directional lighting to each bar (top/left slightly brighter, bottom/right slightly shaded)
    def shade_bar(bar: Image.Image, delta: int) -> Image.Image:
        r, g, b, a = bar.split()
        r = r.point(lambda v: max(0, min(255, v + delta)))
        g = g.point(lambda v: max(0, min(255, v + delta)))
        b = b.point(lambda v: max(0, min(255, v + delta)))
        return Image.merge("RGBA", (r, g, b, a))

    top_strip = shade_bar(top_strip, 9)
    left_strip = shade_bar(left_strip, 5)
    bot_strip = shade_bar(bot_strip, -10)
    right_strip = shade_bar(right_strip, -7)

    frame_layer.paste(top_strip, (0, 0))
    frame_layer.paste(bot_strip, (0, fh - border_px))

    # Mitered mask for left & right strips so 45-degree corners look authentic
    lmask = Image.new("L", (border_px, fh), 0)
    ImageDraw.Draw(lmask).polygon(
        [(0, 0), (border_px, border_px), (border_px, fh - border_px), (0, fh)], fill=255
    )
    frame_layer.paste(left_strip, (0, 0), lmask)

    rmask = Image.new("L", (border_px, fh), 0)
    ImageDraw.Draw(rmask).polygon(
        [(border_px, 0), (0, border_px), (0, fh - border_px), (border_px, fh)], fill=255
    )
    frame_layer.paste(right_strip, (fw - border_px, 0), rmask)

    # Miter seam lines + outer/inner bevel highlights
    fd = ImageDraw.Draw(frame_layer)
    seam_c = _clamp_rgb(frame_rgb[0] - 24, frame_rgb[1] - 24, frame_rgb[2] - 24) + (110,)
    fd.line([(0, 0), (border_px, border_px)], fill=seam_c, width=1)
    fd.line([(fw - 1, 0), (fw - border_px, border_px)], fill=seam_c, width=1)
    fd.line([(0, fh - 1), (border_px, fh - border_px)], fill=seam_c, width=1)
    fd.line([(fw - 1, fh - 1), (fw - border_px, fh - border_px)], fill=seam_c, width=1)

    hi_c = _clamp_rgb(frame_rgb[0] + 22, frame_rgb[1] + 22, frame_rgb[2] + 22) + (170,)
    fd.rectangle([1, 1, fw - 2, fh - 2], outline=hi_c, width=1)

    # Mat area + delicate inner botanical art placeholder
    ix0, iy0 = border_px, border_px
    ix1, iy1 = fw - border_px, fh - border_px
    fd.rectangle([ix0, iy0, ix1, iy1], fill=mat_rgb + (255,))
    # Inner lip shadow
    fd.rectangle([ix0, iy0, ix1, iy1], outline=(35, 28, 22, 75), width=2)

    px0, py0 = ix0 + mat_px, iy0 + mat_px
    px1, py1 = ix1 - mat_px, iy1 - mat_px
    # Soft floral/gallery art card inside mat
    fd.rectangle([px0, py0, px1, py1], fill=(246, 241, 234, 255), outline=(205, 196, 184, 255), width=1)
    # Minimal abstract warm sun + botanical curve inside placeholder
    cx = (px0 + px1) // 2
    cy = (py0 + py1) // 2
    rad = max(16, min(px1 - px0, py1 - py0) // 4)
    fd.ellipse([cx - rad, cy - rad - 10, cx + rad, cy + rad - 10], fill=(228, 206, 182, 180))
    fd.arc([cx - rad * 2, cy - rad // 2, cx + rad, cy + rad * 2], 190, 320, fill=(158, 138, 118, 190), width=3)
    fd.arc([cx - rad, cy - rad // 3, cx + rad * 2, cy + rad * 2], 210, 340, fill=(182, 160, 136, 170), width=2)

    canvas.alpha_composite(frame_layer, (fx, fy))
    return canvas.convert("RGB")


def ensure_preset_frame_assets() -> None:
    """Generate preset thumbnail & preview images if not already present."""
    os.makedirs(FRAME_PRESETS_DIR, exist_ok=True)
    os.makedirs(FRAME_CUSTOM_DIR, exist_ok=True)
    for preset in BUILTIN_FRAMES:
        fid = preset["id"]
        img_path = os.path.join(FRAME_PRESETS_DIR, f"{fid}.jpg")
        thumb_path = os.path.join(FRAME_PRESETS_DIR, f"{fid}_thumb.jpg")
        if not os.path.isfile(img_path) or not os.path.isfile(thumb_path):
            rendered = render_frame_sample_image(preset, 720, 540)
            rendered.save(img_path, format="JPEG", quality=92, optimize=True)
            thumb = rendered.copy()
            thumb.thumbnail((360, 270), Image.Resampling.LANCZOS)
            thumb.save(thumb_path, format="JPEG", quality=90, optimize=True)


def get_builtin_frame_paths(frame_id: str) -> tuple[str, str] | None:
    if frame_id not in BUILTIN_FRAME_MAP:
        return None
    ensure_preset_frame_assets()
    img_path = os.path.join(FRAME_PRESETS_DIR, f"{frame_id}.jpg")
    thumb_path = os.path.join(FRAME_PRESETS_DIR, f"{frame_id}_thumb.jpg")
    return img_path, thumb_path


def save_custom_frame_upload(original_name: str, data: bytes, mime_type: str = "image/png") -> dict:
    """Save a user-uploaded custom frame image into storage/frames/custom/."""
    if not data:
        raise ValueError("上传的相框图片为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError("相框图片体积超过 25MB 限制")

    ext = os.path.splitext(original_name or "")[1].lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        ext = ".png" if "png" in (mime_type or "").lower() else ".jpg"

    try:
        with Image.open(io.BytesIO(data)) as im:
            im = ImageOps.exif_transpose(im)
            width, height = im.size
            has_alpha = im.mode in ("RGBA", "LA") or ("transparency" in im.info)
            save_im = im.convert("RGBA") if has_alpha else im.convert("RGB")
            if has_alpha:
                ext = ".png"
                mime_type = "image/png"
    except Exception as exc:
        raise ValueError(f"无法解析相框图片，请确认是有效的 PNG/JPG/WEBP：{exc}")

    os.makedirs(FRAME_CUSTOM_DIR, exist_ok=True)
    frame_id = f"frm_{uuid.uuid4().hex[:10]}"
    file_path = os.path.join(FRAME_CUSTOM_DIR, f"{frame_id}{ext}")
    thumb_path = os.path.join(FRAME_CUSTOM_DIR, f"{frame_id}_thumb.jpg")

    if ext == ".png":
        save_im.save(file_path, format="PNG", optimize=True)
    elif ext == ".webp":
        save_im.save(file_path, format="WEBP", quality=92)
    else:
        save_im.convert("RGB").save(file_path, format="JPEG", quality=93, optimize=True)

    # Thumbnail on warm gallery backdrop so transparent frames preview beautifully
    bg = Image.new("RGBA", (360, 270), (236, 230, 222, 255))
    fit = save_im.convert("RGBA")
    fit.thumbnail((320, 236), Image.Resampling.LANCZOS)
    bg.alpha_composite(fit, ((360 - fit.width) // 2, (270 - fit.height) // 2))
    bg.convert("RGB").save(thumb_path, format="JPEG", quality=90, optimize=True)

    display_name = os.path.splitext(os.path.basename(original_name or "自定义相框"))[0][:24] or "自定义相框"
    return {
        "id": frame_id,
        "name": display_name,
        "original_name": os.path.basename(original_name or f"{frame_id}{ext}"),
        "file_path": file_path,
        "thumb_path": thumb_path,
        "mime_type": mime_type or ("image/png" if ext == ".png" else "image/jpeg"),
        "file_size": os.path.getsize(file_path),
        "width": width,
        "height": height,
    }


def normalize_frame_config(raw: dict | None) -> dict:
    """Validate and normalize frame_config payload."""
    if not isinstance(raw, dict):
        return {"preset_id": "auto"}
    preset_id = str(raw.get("preset_id") or "auto").strip()
    out: dict = {"preset_id": preset_id}
    color = str(raw.get("color") or "").strip()
    if color and color.startswith("#") and len(color) in (4, 7):
        out["color"] = color.upper()
    texture = str(raw.get("texture") or "").strip().lower()
    if texture in TEXTURE_NAME_MAP:
        out["texture"] = texture
    if raw.get("border_ratio") is not None and raw.get("border_ratio") != "":
        try:
            br = float(raw["border_ratio"])
            out["border_ratio"] = round(max(0.010, min(0.060, br)), 4)
        except (TypeError, ValueError):
            pass
    if raw.get("custom_frame_id"):
        out["custom_frame_id"] = str(raw["custom_frame_id"]).strip()
    if raw.get("custom_frame_path"):
        out["custom_frame_path"] = str(raw["custom_frame_path"]).strip()
    if raw.get("custom_frame_name"):
        out["custom_frame_name"] = str(raw["custom_frame_name"]).strip()
    return out


def describe_frame_config(frame_config: dict | None) -> str:
    """Human/prompt-readable description of the selected frame settings."""
    cfg = normalize_frame_config(frame_config)
    pid = cfg.get("preset_id", "auto")
    if cfg.get("custom_frame_id") or cfg.get("custom_frame_path"):
        cname = cfg.get("custom_frame_name") or cfg.get("custom_frame_id") or "自定义上传相框"
        br = cfg.get("border_ratio")
        br_txt = f"，框条宽度比例约 {br:.3f}" if br else ""
        return f"用户自定义相框素材（{cname}{br_txt}）"

    preset = BUILTIN_FRAME_MAP.get(pid)
    if pid == "auto" and not cfg.get("color") and not cfg.get("texture") and not cfg.get("border_ratio"):
        return "智能匹配（按主照片风格自动匹配，花艺柔和类默认柔雾象牙/浅香槟简洁细框）"

    pname = preset["name"] if preset else pid
    color = cfg.get("color") or (preset["color"] if preset else "#D6C6B0")
    tex_id = cfg.get("texture") or (preset["texture"] if preset else "matte")
    tex_name = TEXTURE_NAME_MAP.get(tex_id, tex_id)
    br = cfg.get("border_ratio") or (preset["border_ratio"] if preset else 0.018)
    thickness_desc = "偏细精致" if br <= 0.018 else ("标准适中" if br <= 0.030 else "偏厚画廊感")
    return f"画框预设「{pname}」，色系 {color}，底纹材质「{tex_name}」，框条粗细比例 {br:.3f}（{thickness_desc}）"
