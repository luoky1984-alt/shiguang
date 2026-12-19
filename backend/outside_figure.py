# -*- coding: utf-8 -*-
"""Analyze框外 cutouts and enhance via external image-edit providers."""

from __future__ import annotations

import base64
import io
import json
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from backend.local_compose import _has_visible_feet, _looks_half_body, _harden_alpha, _content_bbox
from backend.outside_fullbody_prompt import (
    OUTSIDE_FULLBODY_STANDARD_PROMPT,
    PROMPT_META,
    get_standard_prompt,
    merge_user_notes,
)
from backend.providers import (
    ProviderError,
    get_default_provider_internal,
    get_provider_internal,
)
from backend.image_edit import edit_image_with_provider


class OutsideFigureError(Exception):
    def __init__(self, message: str, error_code: str = "OUTSIDE_FIGURE_ERROR"):
        super().__init__(message)
        self.message = message
        self.error_code = error_code


def analyze_cutout(image_bytes: bytes) -> dict[str, Any]:
    """Judge whether a matted outside figure already meets full-body standing standard."""
    im = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    im = _harden_alpha(im)
    x0, y0, x1, y1 = _content_bbox(im)
    w, h = max(1, x1 - x0), max(1, y1 - y0)
    has_feet = _has_visible_feet(im)
    half = _looks_half_body(im)
    # Aspect heuristic: very short tall ratio often means half-body crop
    aspect = h / float(w)
    likely_truncated = half or (not has_feet) or aspect < 1.35
    reasons = []
    if half:
        reasons.append("下半身疑似被截断（半身/大半身）")
    if not has_feet:
        reasons.append("未检测到完整露出的脚/鞋底落地特征")
    if aspect < 1.35 and not has_feet:
        reasons.append("人物竖向比例偏短，不像完整站立全身")
    needs_llm = bool(likely_truncated)
    return {
        "ok": True,
        "needs_llm": needs_llm,
        "has_visible_feet": bool(has_feet),
        "looks_half_body": bool(half),
        "aspect_ratio": round(aspect, 3),
        "content_box": [x0, y0, x1, y1],
        "image_size": [im.width, im.height],
        "reasons": reasons,
        "message": (
            "框外照片疑似不完整，建议使用大模型按标准提示词补全身、配鞋并调整眼神互动。"
            if needs_llm
            else "本机判断：已接近完整全身站立，可只做本机抠图，无需调用大模型。"
        ),
        "standard_prompt": get_standard_prompt(),
        "prompt_meta": PROMPT_META,
    }


def _decode_image_payload(body: dict) -> bytes:
    if body.get("image_base64"):
        b64 = body["image_base64"]
        if isinstance(b64, str) and "," in b64 and b64.strip().startswith("data:"):
            b64 = b64.split(",", 1)[1]
        return base64.b64decode(b64)
    if body.get("data_url"):
        raw = body["data_url"]
        if "," in raw:
            raw = raw.split(",", 1)[1]
        return base64.b64decode(raw)
    raise OutsideFigureError("缺少框外照片数据（image_base64）", "INVALID_INPUT")


def enhance_outside_figure(body: dict) -> dict[str, Any]:
    """Call configured image-edit provider with standard (+ optional user) prompt.

    Requires explicit user opt-in via body.confirm_send_photo=True.
    Customer photo is only sent when a non-local provider is chosen.
    """
    if not body.get("confirm_send_photo"):
        raise OutsideFigureError(
            "未确认外发客片。请勾选确认后，才会把需要处理的框外照片发给大模型。",
            "CONFIRM_REQUIRED",
        )

    image_bytes = _decode_image_payload(body)
    user_notes = (body.get("user_notes") or body.get("prompt_extra") or "").strip()
    # If client sends a full prompt, accept it but ensure standard is recoverable server-side.
    client_prompt = (body.get("prompt") or "").strip()
    if client_prompt:
        # Prefer client-edited prompt (standard + edits), but never lose standard on server.
        final_prompt = client_prompt
        if OUTSIDE_FULLBODY_STANDARD_PROMPT[:20] not in client_prompt and "框外完整照片提示词" not in client_prompt:
            # Client only sent extras — merge onto standard
            final_prompt = merge_user_notes(get_standard_prompt(), client_prompt)
    else:
        final_prompt = merge_user_notes(get_standard_prompt(), user_notes)

    provider_id = (body.get("provider_id") or "").strip()
    if provider_id:
        provider = get_provider_internal(provider_id)
        if not provider:
            raise OutsideFigureError("所选大模型接口不存在，请重新选择。", "PROVIDER_MISSING")
        if not provider.get("is_enabled"):
            raise OutsideFigureError("所选大模型接口已停用，请改选已启用的接口，避免空跑。", "PROVIDER_DISABLED")
    else:
        # Prefer default external edit-capable provider (not local_preview)
        provider = None
        from backend.providers import list_providers
        cands = [
            p for p in list_providers()
            if p.get("protocol") != "local_preview" and p.get("is_enabled") and p.get("has_api_key")
        ]
        # list_providers already sorts is_default DESC; still prefer explicit default
        cands.sort(key=lambda x: (0 if x.get("is_default") else 1, 0 if x.get("protocol") == "custom_http" and "/api/mock-image-edit" in (x.get("base_url") or "") else 0))
        # Prefer real default first; mock only if nothing else
        real = [p for p in cands if "/api/mock-image-edit" not in (p.get("base_url") or "")]
        mock = [p for p in cands if "/api/mock-image-edit" in (p.get("base_url") or "")]
        pick = (real[0] if real else (mock[0] if mock else None))
        if pick:
            provider = get_provider_internal(pick["id"])
        if not provider:
            # Allow local mock enhance for UI verification without keys
            provider = get_provider_internal("prov_local_preview")

    if not provider:
        raise OutsideFigureError("未找到可用的大模型接口，请先在设置中配置并启用。", "PROVIDER_MISSING")

    if provider["protocol"] != "local_preview" and not (provider.get("api_key") or "").strip():
        # Special case: built-in mock endpoint on same host needs no key
        base = (provider.get("base_url") or "")
        if "/api/mock-image-edit" not in base:
            raise OutsideFigureError("所选接口尚未配置 API Key，无法调用大模型。", "AUTH_ERROR")

    try:
        result_bytes = edit_image_with_provider(
            provider,
            prompt=final_prompt,
            image_bytes=image_bytes,
            size=body.get("size") or "",
        )
    except ProviderError as e:
        raise OutsideFigureError(e.message, e.error_code) from e

    # Ensure PNG RGBA-ish output for cutout reuse
    try:
        out = Image.open(io.BytesIO(result_bytes)).convert("RGBA")
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        result_bytes = buf.getvalue()
        data_url = "data:image/png;base64," + base64.b64encode(result_bytes).decode("ascii")
    except Exception as exc:
        raise OutsideFigureError(f"大模型返回的图片无法解析：{exc}", "PROVIDER_ERROR") from exc

    return {
        "ok": True,
        "engine": provider["protocol"],
        "provider_id": provider["id"],
        "provider_name": provider.get("name") or "",
        "prompt_used": final_prompt,
        "standard_prompt": get_standard_prompt(),
        "mime_type": "image/png",
        "data_url": data_url,
        "message": "大模型改图完成，请对比确认后再放入成片。",
    }


def local_mock_edit(image_bytes: bytes, prompt: str = "") -> bytes:
    """Deterministic local stand-in for image edit (no external network).

    Used by /api/mock-image-edit and local_preview enhance path for UI verification.
    Does NOT invent a photoreal full-body — stamps a clear banner so testers know
    it is a mock result, and pads canvas downward to simulate extension.
    """
    im = Image.open(io.BytesIO(image_bytes)).convert("RGBA")
    pad = max(80, im.height // 3)
    canvas = Image.new("RGBA", (im.width, im.height + pad), (0, 0, 0, 0))
    canvas.paste(im, (0, 0), im)
    # soft foot pad hint
    draw = ImageDraw.Draw(canvas)
    foot_y = im.height + pad - 18
    draw.ellipse(
        [im.width * 0.28, foot_y - 10, im.width * 0.72, foot_y + 8],
        fill=(40, 30, 25, 90),
    )
    # banner
    draw.rectangle([0, 0, canvas.width, 28], fill=(180, 90, 40, 210))
    label = "本机模拟改图（未调用真实大模型）"
    try:
        font = ImageFont.load_default()
        draw.text((8, 8), label, fill=(255, 255, 255, 255), font=font)
    except Exception:
        draw.text((8, 8), label, fill=(255, 255, 255, 255))
    # keep prompt fingerprint tiny for tests
    if prompt:
        draw.text((8, 32), f"prompt:{len(prompt)}字", fill=(120, 80, 40, 180))
    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()
