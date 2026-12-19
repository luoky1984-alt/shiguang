# -*- coding: utf-8 -*-
"""Signature fonts and extraction of a real handwritten signature from a paper photo."""

from __future__ import annotations

import os

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from backend.config import BASE_DIR

FONTS_DIR = os.path.join(BASE_DIR, "backend", "fonts")

# id, 中文名, 文件, 说明
SIGNATURE_FONTS = [
    # 2026-12-19 ui5：保留连笔签名感字体，并新增两款 OFL 手写体（悠哉、一粟花洒）。
    # 中文手写体不会像英文花体那样把相邻字连成一体，界面也不宣称连字。
    {"id": "zhimangxing", "name": "志莽行书", "file": "ZhiMangXing-Regular.ttf", "desc": "连笔行书 · 笔画牵丝相连 · 推荐签名", "family": "SigZhiMangXing", "recommended": True},
    {"id": "liujianmaocao", "name": "刘建毛草", "file": "LiuJianMaoCao-Regular.ttf", "desc": "毛草连笔 · 回环勾连 · 连笔感最强", "family": "SigLiuJianMaoCao", "recommended": True},
    {"id": "yozai", "name": "悠哉手写", "file": "Yozai-Regular.ttf", "desc": "自然手写 · 笔触轻松", "family": "SigYozai", "recommended": False},
    {"id": "yisuhuasha", "name": "一粟花洒", "file": "YisuHuasha-Regular.otf", "desc": "手绘感 · 活泼签名", "family": "SigYisuHuasha", "recommended": False},
    # 已从可选列表移除：龙藏手写、马善政楷书、站酷快乐体。字体文件仍保留供旧任务。
]
LEGACY_SIGNATURE_FONTS = [
    {"id": "longcang", "name": "龙藏手写", "file": "LongCang-Regular.ttf", "desc": "随性手写", "family": "SigLongCang", "recommended": False},
    {"id": "mashanzheng", "name": "马善政楷书", "file": "MaShanZheng-Regular.ttf", "desc": "毛笔楷书", "family": "SigMaShanZheng", "recommended": False},
]
DEFAULT_SIGNATURE_FONT = "zhimangxing"


def available_signature_fonts() -> list[dict]:
    out = []
    for f in SIGNATURE_FONTS:
        path = os.path.join(FONTS_DIR, f["file"])
        if os.path.isfile(path):
            out.append(dict(f, path=path))
    return out


def signature_font_path(font_id: str) -> str | None:
    font_id = (font_id or "").strip() or DEFAULT_SIGNATURE_FONT
    for f in SIGNATURE_FONTS + LEGACY_SIGNATURE_FONTS:
        if f["id"] == font_id:
            path = os.path.join(FONTS_DIR, f["file"])
            return path if os.path.isfile(path) else None
    return None


def signature_font_name(font_id: str) -> str:
    for f in SIGNATURE_FONTS + LEGACY_SIGNATURE_FONTS:
        if f["id"] == (font_id or DEFAULT_SIGNATURE_FONT):
            return f["name"]
    return font_id or ""


class SignatureExtractError(ValueError):
    pass


def _morph_background(g: np.ndarray) -> np.ndarray:
    """Estimate the paper background: grayscale closing removes thin dark strokes.

    The closing runs on a downscaled copy (large MaxFilter/MinFilter kernels are
    very slow at full resolution) and is scaled back up.
    """
    h, w = g.shape
    k_full = max(9, int(round(min(h, w) * 0.035)) | 1)
    target = 420.0
    scale = min(1.0, target / max(h, w))
    im = Image.fromarray(g.astype(np.uint8))
    if scale < 1.0:
        im = im.resize((max(8, int(round(w * scale))), max(8, int(round(h * scale)))), Image.Resampling.BOX)
    k = max(5, int(round(k_full * scale)) | 1)
    closed = im.filter(ImageFilter.MaxFilter(k)).filter(ImageFilter.MinFilter(k))
    closed = closed.filter(ImageFilter.GaussianBlur(radius=max(1.0, k / 3.0)))
    if closed.size != (w, h):
        closed = closed.resize((w, h), Image.Resampling.BICUBIC)
    return np.asarray(closed).astype(np.float32)


def extract_signature_alpha(path: str) -> Image.Image:
    """Return an 'L' image cropped to the ink strokes (255 = solid ink).

    Removes paper colour, uneven lighting and soft shadows by normalising the
    darkness relative to a locally estimated paper background, keeps stroke
    width and soft anti-aliased edges. Raises SignatureExtractError when no
    usable handwriting is found.
    """
    if not path or not os.path.isfile(path):
        raise SignatureExtractError("签名图片不存在或已被删除，请重新上传本人签名")
    try:
        im = Image.open(path)
        im = ImageOps.exif_transpose(im)
        im.load()
    except Exception as exc:
        raise SignatureExtractError(f"签名图片无法读取：{exc}")

    alpha = None
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        a = np.asarray(rgba.split()[-1]).astype(np.float32) / 255.0
        if (a < 0.5).mean() > 0.3:
            # Already a cut-out with transparent background.
            lum = np.asarray(rgba.convert("L")).astype(np.float32) / 255.0
            # If strokes are light on transparent, invert.
            solid = a > 0.6
            if solid.any() and lum[solid].mean() > 0.6:
                pass
            alpha = a

    if alpha is None:
        rgb = im.convert("RGB")
        if max(rgb.size) > 2000:
            s = 2000.0 / max(rgb.size)
            rgb = rgb.resize((max(1, int(rgb.width * s)), max(1, int(rgb.height * s))), Image.Resampling.LANCZOS)
        g = np.asarray(rgb.convert("L")).astype(np.float32)
        # Dark-paper / inverted photo: if the image is mostly dark, invert so ink becomes dark.
        if np.median(g) < 100:
            g = 255.0 - g
        bg = _morph_background(g)
        dark = np.clip((bg - g) / np.maximum(bg, 1.0), 0.0, 1.0)
        med = float(np.median(dark))
        mad = float(np.median(np.abs(dark - med))) + 1e-6
        lo = max(0.10, med + 6.0 * mad)
        hi_ref = float(np.percentile(dark, 99.7))
        hi = max(lo + 0.12, min(0.55, hi_ref * 0.75))
        alpha = np.clip((dark - lo) / (hi - lo), 0.0, 1.0)
        alpha = alpha * alpha * (3.0 - 2.0 * alpha)  # smoothstep keeps soft edges

    h, w = alpha.shape
    strong = alpha > 0.35
    frac = float(strong.mean())
    if frac < 0.0006 or int(strong.sum()) < 40:
        raise SignatureExtractError("未在签名图片中识别到清晰的手写笔迹，请在白纸上用深色笔书写后重新拍照上传")
    if frac > 0.35:
        raise SignatureExtractError("签名图片中深色区域过多，无法分离笔迹与纸面，请使用白纸、深色笔并保证光线均匀后重新上传")

    ys, xs = np.nonzero(alpha > 0.12)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    if (x1 - x0) < 8 or (y1 - y0) < 8:
        raise SignatureExtractError("签名图片中的笔迹太小，请靠近一些拍摄后重新上传")
    crop = alpha[y0:y1, x0:x1]
    # A near-solid rectangle means a background block leaked through.
    if float((crop > 0.35).mean()) > 0.6:
        raise SignatureExtractError("签名图片无法分离笔迹与背景，请使用白纸、深色笔重新拍摄上传")
    pad = 2
    out = np.zeros((crop.shape[0] + pad * 2, crop.shape[1] + pad * 2), dtype=np.uint8)
    out[pad:-pad, pad:-pad] = (crop * 255.0).round().astype(np.uint8)
    return Image.fromarray(out, mode="L")
