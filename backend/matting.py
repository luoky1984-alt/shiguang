# -*- coding: utf-8 -*-
"""Local (rembg) and optional external matting for 框外人物 cutouts.

Default: keep photos on this machine and run rembg (bria-rmbg).
External engine is used only when the caller explicitly sets engine=external
AND a usable external provider is configured.
"""

from __future__ import annotations

import base64
import io
import json
import os
import subprocess
import tempfile
import urllib.error
import urllib.request
from typing import Any

from PIL import Image

from backend.providers import (
    ProviderError,
    get_default_provider_internal,
    get_provider_internal,
    list_providers,
    mask_api_key,
)

REMBG_PYTHON = os.environ.get(
    "LIGHTWALL_REMBG_PYTHON",
    "/workspace/rembg-venv/bin/python",
)
DEFAULT_LOCAL_MODEL = os.environ.get("LIGHTWALL_REMBG_MODEL", "bria-rmbg")
# Prefer person-oriented models when bria is unavailable.
FALLBACK_MODELS = ("bria-rmbg", "u2net_human_seg", "u2net", "isnet-general-use")


class MattingError(ValueError):
    pass


def _rembg_available() -> bool:
    return os.path.isfile(REMBG_PYTHON) and os.access(REMBG_PYTHON, os.X_OK)


def local_matting_status() -> dict[str, Any]:
    ok = _rembg_available()
    return {
        "available": ok,
        "engine": "rembg",
        "python": REMBG_PYTHON if ok else "",
        "default_model": DEFAULT_LOCAL_MODEL,
        "message": "本机 rembg 可用，客户照片默认不出本机" if ok else "本机 rembg 未安装或不可用",
    }


def external_matting_status() -> dict[str, Any]:
    """Find providers that can assist matting. Never returns raw API keys."""
    candidates = []
    for p in list_providers():
        protocol = p.get("protocol") or ""
        # local_preview is the Pillow compose engine — not an external matte service
        if protocol == "local_preview":
            continue
        candidates.append(
            {
                "id": p["id"],
                "name": p["name"],
                "protocol": protocol,
                "model": p.get("model") or "",
                "has_api_key": bool(p.get("has_api_key")),
                "api_key_masked": p.get("api_key_masked") or "",
                "is_enabled": bool(p.get("is_enabled")),
                "is_default": bool(p.get("is_default")),
                "base_url_set": bool((p.get("base_url") or "").strip()),
            }
        )
    ready = [
        c for c in candidates
        if c["is_enabled"] and c["base_url_set"] and (c["has_api_key"] or c["protocol"] == "custom_http")
    ]
    return {
        "configured": bool(ready),
        "ready_count": len(ready),
        "providers": candidates,
        "message": (
            "已配置外部辅助抠图接口，仅在主动选择「外部辅助」时才会上传本张框外照片"
            if ready
            else "尚未配置可用的外部抠图接口；将继续使用本机内置抠图，不会外发照片"
        ),
    }


def matting_status() -> dict[str, Any]:
    local = local_matting_status()
    external = external_matting_status()
    return {
        "ok": True,
        "default_engine": "local",
        "local": local,
        "external": external,
        "privacy": "客户照片默认只在本机处理；外部辅助需主动选择且已配置接口",
    }


def _run_rembg_subprocess(image_bytes: bytes, model: str) -> bytes:
    if not _rembg_available():
        raise MattingError("本机 rembg 不可用，请检查 /workspace/rembg-venv")
    model = (model or DEFAULT_LOCAL_MODEL).strip() or DEFAULT_LOCAL_MODEL
    script = r"""
import sys
from io import BytesIO
from rembg import remove, new_session
model = sys.argv[1]
data = sys.stdin.buffer.read()
session = new_session(model)
out = remove(data, session=session)
sys.stdout.buffer.write(out)
"""
    try:
        proc = subprocess.run(
            [REMBG_PYTHON, "-c", script, model],
            input=image_bytes,
            capture_output=True,
            timeout=180,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise MattingError("本机抠图超时，请换一张更小的照片或稍后重试") from exc
    except OSError as exc:
        raise MattingError(f"无法启动本机抠图进程：{exc}") from exc
    if proc.returncode != 0:
        err = (proc.stderr or b"").decode("utf-8", errors="replace")[-400:]
        raise MattingError(f"本机抠图失败：{err or '未知错误'}")
    if not proc.stdout:
        raise MattingError("本机抠图未返回结果")
    return proc.stdout


def _trim_rgba(im: Image.Image, alpha_threshold: int = 10) -> Image.Image:
    if im.mode != "RGBA":
        im = im.convert("RGBA")
    alpha = im.getchannel("A")
    bbox = alpha.point(lambda a: 255 if a > alpha_threshold else 0).getbbox()
    if not bbox:
        raise MattingError("抠图结果为空，请换一张人物更清晰的照片或改用手动取人")
    # pad slightly
    l, t, r, b = bbox
    pad = 2
    l = max(0, l - pad)
    t = max(0, t - pad)
    r = min(im.width, r + pad)
    b = min(im.height, b + pad)
    return im.crop((l, t, r, b))


def matte_local(image_bytes: bytes, model: str | None = None) -> dict[str, Any]:
    last_err: Exception | None = None
    models = []
    preferred = (model or DEFAULT_LOCAL_MODEL).strip() or DEFAULT_LOCAL_MODEL
    models.append(preferred)
    for m in FALLBACK_MODELS:
        if m not in models:
            models.append(m)
    out_bytes = None
    used = preferred
    for m in models:
        try:
            out_bytes = _run_rembg_subprocess(image_bytes, m)
            used = m
            break
        except MattingError as e:
            last_err = e
            continue
    if out_bytes is None:
        raise MattingError(str(last_err) if last_err else "本机抠图失败")
    im = Image.open(io.BytesIO(out_bytes))
    im = _trim_rgba(im)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    png = buf.getvalue()
    return {
        "engine": "local",
        "model": used,
        "width": im.width,
        "height": im.height,
        "mime_type": "image/png",
        "png_bytes": png,
        "data_base64": base64.b64encode(png).decode("ascii"),
    }


def _http_json(url: str, payload: dict, headers: dict, timeout: int) -> dict:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        if k and v is not None:
            req.add_header(str(k), str(v))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
            return json.loads(body.decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        raise MattingError(f"外部抠图接口 HTTP {e.code}：{detail}") from e
    except Exception as e:
        raise MattingError(f"外部抠图请求失败：{e}") from e


def matte_external(image_bytes: bytes, provider_id: str | None = None) -> dict[str, Any]:
    """Send one cutout photo to a configured external provider. Explicit opt-in only."""
    status = external_matting_status()
    if not status["configured"]:
        raise MattingError("尚未配置外部抠图接口，未外发照片。请先在后台配置，或改用本机内置抠图。")

    prov = None
    if provider_id:
        prov = get_provider_internal(provider_id)
        if not prov:
            raise MattingError("指定的外部接口不存在")
    else:
        # Prefer an enabled non-local provider with base_url
        for c in status["providers"]:
            if c["base_url_set"] and (c["has_api_key"] or c["protocol"] == "custom_http"):
                prov = get_provider_internal(c["id"])
                break
        if not prov:
            prov = get_default_provider_internal()
            if prov and prov.get("protocol") == "local_preview":
                prov = None
    if not prov or prov.get("protocol") == "local_preview":
        raise MattingError("没有可用的外部抠图接口，未外发照片")

    base_url = (prov.get("base_url") or "").rstrip("/")
    if not base_url:
        raise MattingError("外部接口未填写地址，未外发照片")

    b64 = base64.b64encode(image_bytes).decode("ascii")
    # Generic OpenAI-compatible / custom JSON body for image-to-image style rembg proxies.
    # Many gateways accept {image: dataURL} or {image_base64}.
    payload = {
        "model": prov.get("model") or "matting",
        "image": f"data:image/png;base64,{b64}",
        "image_base64": b64,
        "task": "remove_background",
    }
    headers = dict(prov.get("extra_headers") or {})
    api_key = (prov.get("api_key") or "").strip()
    if api_key and "Authorization" not in headers and "authorization" not in headers:
        headers["Authorization"] = f"Bearer {api_key}"

    timeout = int(prov.get("timeout_sec") or 90)
    # Try common endpoint suffixes
    paths = ["", "/v1/images/edits", "/remove-bg", "/api/removebg", "/matting"]
    last_err = None
    result = None
    used_url = base_url
    for suffix in paths:
        url = base_url if not suffix else (base_url + suffix if not base_url.endswith(suffix) else base_url)
        try:
            result = _http_json(url, payload, headers, timeout)
            used_url = url
            break
        except MattingError as e:
            last_err = e
            continue
    if result is None:
        raise MattingError(str(last_err) if last_err else "外部抠图失败")

    # Extract image from common response shapes
    raw_b64 = None
    if isinstance(result, dict):
        for key in ("data_base64", "image_base64", "b64_json", "png_base64"):
            if result.get(key):
                raw_b64 = result[key]
                break
        if not raw_b64 and isinstance(result.get("data"), list) and result["data"]:
            raw_b64 = result["data"][0].get("b64_json") or result["data"][0].get("image_base64")
        if not raw_b64 and isinstance(result.get("data"), dict):
            raw_b64 = result["data"].get("b64_json") or result["data"].get("image_base64")
        if not raw_b64 and isinstance(result.get("image"), str):
            img = result["image"]
            if img.startswith("data:") and "," in img:
                raw_b64 = img.split(",", 1)[1]
            elif len(img) > 200:
                raw_b64 = img
    if not raw_b64:
        raise MattingError("外部接口已响应，但未返回可解析的抠图结果；未把结果当作成功")

    try:
        out_bytes = base64.b64decode(raw_b64)
    except Exception as e:
        raise MattingError("外部接口返回的图片数据无法解码") from e
    im = Image.open(io.BytesIO(out_bytes))
    im = _trim_rgba(im.convert("RGBA"))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    png = buf.getvalue()
    return {
        "engine": "external",
        "provider_id": prov["id"],
        "provider_name": prov.get("name") or "",
        "api_key_masked": mask_api_key(api_key),
        "endpoint": used_url,
        "width": im.width,
        "height": im.height,
        "mime_type": "image/png",
        "png_bytes": png,
        "data_base64": base64.b64encode(png).decode("ascii"),
    }


def matte_image(
    image_bytes: bytes,
    engine: str = "local",
    model: str | None = None,
    provider_id: str | None = None,
) -> dict[str, Any]:
    engine = (engine or "local").strip().lower()
    if engine in ("local", "builtin", "rembg", "内置", "本机"):
        return matte_local(image_bytes, model=model)
    if engine in ("external", "remote", "cloud", "外部", "外接"):
        return matte_external(image_bytes, provider_id=provider_id)
    raise MattingError(f"未知抠图引擎：{engine}（仅支持 local / external）")
