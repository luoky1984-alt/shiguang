# -*- coding: utf-8 -*-
"""Image-edit calls that attach the customer outside-figure photo + prompt."""

from __future__ import annotations

import base64
import json
import socket
import urllib.error
import urllib.request
import uuid

from backend.providers import ProviderError, _extract_by_path, _classify_http_error


def edit_image_with_provider(
    provider: dict,
    prompt: str,
    image_bytes: bytes,
    size: str = "",
) -> bytes:
    """Send one outside-figure photo + prompt to an image-edit API."""
    protocol = provider.get("protocol") or ""
    timeout_sec = int(provider.get("timeout_sec") or 120)
    prompt = (prompt or "").strip()
    if not prompt:
        raise ProviderError("INVALID_INPUT", "改图提示词不能为空", retryable=False)
    if not image_bytes:
        raise ProviderError("INVALID_INPUT", "缺少待改图的框外照片", retryable=False)

    base_url = (provider.get("base_url") or "").strip()
    if protocol == "local_preview" or "/api/mock-image-edit" in base_url:
        from backend.outside_figure import local_mock_edit
        return local_mock_edit(image_bytes, prompt=prompt)

    if not base_url.startswith(("http://", "https://")):
        raise ProviderError("PROVIDER_ERROR", "模型接口 Base URL 无效", retryable=False)

    headers = {"User-Agent": "Shiguang-Lightwall-Auto/4.2"}
    headers.update(provider.get("extra_headers") or {})
    img_b64 = base64.b64encode(image_bytes).decode("ascii")

    if protocol == "openai_compatible":
        if not provider.get("api_key"):
            raise ProviderError("AUTH_ERROR", "未配置 OpenAI 兼容接口 API Key", retryable=False)
        headers["Authorization"] = "Bearer " + provider["api_key"]
        from backend.providers import openai_compatible_root
        edit_url = openai_compatible_root(base_url) + "/images/edits"

        boundary = "----LightwallBoundary" + uuid.uuid4().hex
        model = provider.get("model") or "gpt-image-1"
        crlf = chr(13) + chr(10)

        def field(name, value):
            return (
                "--" + boundary + crlf
                + "Content-Disposition: form-data; name=" + chr(34) + name + chr(34) + crlf
                + crlf
                + value + crlf
            ).encode("utf-8")

        chunks = [
            field("model", model),
            field("prompt", prompt),
            field("n", "1"),
            field("response_format", "b64_json"),
        ]
        if size:
            chunks.append(field("size", size))
        header_img = (
            "--" + boundary + crlf
            + "Content-Disposition: form-data; name=" + chr(34) + "image" + chr(34)
            + "; filename=" + chr(34) + "outside.png" + chr(34) + crlf
            + "Content-Type: image/png" + crlf
            + crlf
        )
        chunks.append(header_img.encode("utf-8"))
        chunks.append(image_bytes)
        chunks.append((crlf + "--" + boundary + "--" + crlf).encode("utf-8"))
        data = b"".join(chunks)
        headers = dict(headers)
        headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
        req = urllib.request.Request(edit_url, data=data, headers=headers, method="POST")
        response_path = provider.get("response_path") or "data.0.b64_json"

    elif protocol == "gemini_image":
        if not provider.get("api_key"):
            raise ProviderError("AUTH_ERROR", "未配置 Gemini / Imagen API Key", retryable=False)
        headers["Content-Type"] = "application/json"
        sep = "&" if "?" in base_url else "?"
        url = base_url if "key=" in base_url else (base_url + sep + "key=" + provider["api_key"])
        if ":predict" in url:
            body = {
                "instances": [{"prompt": prompt, "image": {"bytesBase64Encoded": img_b64}}],
                "parameters": {"sampleCount": 1},
            }
            response_path = provider.get("response_path") or "predictions.0.bytesBase64Encoded"
        else:
            body = {
                "contents": [{
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inline_data": {"mime_type": "image/png", "data": img_b64}},
                    ],
                }],
                "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
            }
            response_path = provider.get("response_path") or "candidates.0.content.parts.0.inlineData.data"
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")

    else:
        if provider.get("api_key"):
            headers.setdefault("Authorization", "Bearer " + provider["api_key"])
        headers["Content-Type"] = "application/json"
        body = {
            "model": provider.get("model") or "",
            "prompt": prompt,
            "image_b64": img_b64,
            "image_base64": img_b64,
            "mode": "edit",
            "response_format": "b64_json",
        }
        if size:
            body["size"] = size
        response_path = provider.get("response_path") or "data.0.b64_json"
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(base_url, data=data, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace") if e.fp else str(e)
        raise _classify_http_error(e.code, err_body)
    except (socket.timeout, TimeoutError):
        raise ProviderError("TIMEOUT", "调用改图接口超时（>%ss）" % timeout_sec, retryable=True)
    except urllib.error.URLError as e:
        raise ProviderError("NETWORK_ERROR", "无法连接改图接口：%s" % e.reason, retryable=True)
    except json.JSONDecodeError as e:
        raise ProviderError("PROVIDER_ERROR", "改图接口返回非 JSON 响应：%s" % e, retryable=False)

    val = _extract_by_path(payload, response_path)
    if not val:
        for alt in (
            "data.0.b64_json",
            "predictions.0.bytesBase64Encoded",
            "candidates.0.content.parts.0.inlineData.data",
            "candidates.0.content.parts.0.inline_data.data",
            "image_b64",
            "b64_json",
        ):
            val = _extract_by_path(payload, alt)
            if val:
                break
    if not val:
        url_val = _extract_by_path(payload, "data.0.url") or payload.get("url")
        if url_val and isinstance(url_val, str) and url_val.startswith(("http://", "https://")):
            try:
                with urllib.request.urlopen(url_val, timeout=timeout_sec) as r:
                    return r.read()
            except Exception as exc:
                raise ProviderError("NETWORK_ERROR", "下载改图结果失败：%s" % exc, retryable=True)
        raise ProviderError(
            "PROVIDER_ERROR",
            "改图响应中未找到图片字段（路径: %s）" % response_path,
            retryable=False,
        )

    if isinstance(val, str) and val.startswith(("http://", "https://")):
        with urllib.request.urlopen(val, timeout=timeout_sec) as r:
            return r.read()
    if isinstance(val, str) and "," in val and val.startswith("data:image"):
        val = val.split(",", 1)[1]
    try:
        return base64.b64decode(val)
    except Exception as exc:
        raise ProviderError("PROVIDER_ERROR", "Base64 图片解码失败：%s" % exc, retryable=False)

