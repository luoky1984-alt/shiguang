import base64
import io
import json
import re
import os
import socket
import urllib.error
import urllib.request
import uuid
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageOps
from backend.db import get_conn, now_iso, _DB_LOCK
from backend.local_compose import compose_local_lightwall, apply_signature_to_image
from backend.signature_assets import signature_font_path, extract_signature_alpha, SignatureExtractError


class ProviderError(Exception):
    def __init__(self, error_code: str, message: str, retryable: bool = False):
        super().__init__(message)
        self.error_code = error_code
        self.message = message
        self.retryable = retryable


def mask_api_key(key: str) -> str:
    if not key:
        return ""
    k = key.strip()
    if len(k) <= 6:
        return "****"
    prefix = k[:3] if "-" in k[:5] else k[:2]
    return f"{prefix}****{k[-4:]}"


def _row_to_public_dict(row) -> dict:
    d = dict(row)
    raw_key = d.pop("api_key", "") or ""
    d["api_key_masked"] = mask_api_key(raw_key)
    d["has_api_key"] = bool(raw_key.strip())
    try:
        d["extra_headers"] = json.loads(d.pop("extra_headers_json", "{}") or "{}")
    except Exception:
        d["extra_headers"] = {}
    d["is_enabled"] = bool(d["is_enabled"])
    d["is_default"] = bool(d["is_default"])
    return d


def list_providers() -> list[dict]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM providers ORDER BY is_default DESC, is_enabled DESC, created_at ASC"
        ).fetchall()
        return [_row_to_public_dict(r) for r in rows]
    finally:
        conn.close()


def get_provider_public(provider_id: str) -> dict | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
        return _row_to_public_dict(row) if row else None
    finally:
        conn.close()


def get_provider_internal(provider_id: str) -> dict | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        try:
            d["extra_headers"] = json.loads(d.pop("extra_headers_json", "{}") or "{}")
        except Exception:
            d["extra_headers"] = {}
        d["is_enabled"] = bool(d["is_enabled"])
        d["is_default"] = bool(d["is_default"])
        return d
    finally:
        conn.close()


def get_default_provider_internal() -> dict | None:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM providers WHERE is_enabled = 1 ORDER BY is_default DESC, created_at ASC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return get_provider_internal(row["id"])
    finally:
        conn.close()


def create_provider(payload: dict) -> dict:
    name = (payload.get("name") or "").strip()
    protocol = (payload.get("protocol") or "openai_compatible").strip()
    if protocol not in {"local_preview", "openai_compatible", "gemini_image", "custom_http"}:
        raise ValueError("不支持的协议类型")
    if not name:
        raise ValueError("接口名称不能为空")

    pid = f"prov_{uuid.uuid4().hex[:10]}"
    base_url = (payload.get("base_url") or "").strip()
    model = (payload.get("model") or "").strip()
    api_key = (payload.get("api_key") or "").strip()
    extra_headers = payload.get("extra_headers") or {}
    if isinstance(extra_headers, str):
        extra_headers = json.loads(extra_headers or "{}")
    response_path = (payload.get("response_path") or "data.0.b64_json").strip()
    timeout_sec = max(5, min(600, int(payload.get("timeout_sec", 90))))
    max_retries = max(0, min(5, int(payload.get("max_retries", 2))))
    concurrency_limit = max(1, min(8, int(payload.get("concurrency_limit", 2))))
    is_enabled = 1 if payload.get("is_enabled", True) else 0
    is_default = 1 if payload.get("is_default", False) else 0
    ts = now_iso()

    with _DB_LOCK:
        conn = get_conn()
        try:
            if is_default:
                conn.execute("UPDATE providers SET is_default = 0")
                is_enabled = 1
            conn.execute(
                """
                INSERT INTO providers (
                    id, name, protocol, base_url, model, api_key, extra_headers_json,
                    response_path, timeout_sec, max_retries, concurrency_limit,
                    is_enabled, is_default, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid, name, protocol, base_url, model, api_key,
                    json.dumps(extra_headers, ensure_ascii=False),
                    response_path, timeout_sec, max_retries, concurrency_limit,
                    is_enabled, is_default, ts, ts,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_provider_public(pid)


def update_provider(provider_id: str, payload: dict) -> dict:
    existing = get_provider_internal(provider_id)
    if not existing:
        raise KeyError("未找到指定模型接口配置")

    name = (payload.get("name", existing["name"]) or "").strip()
    protocol = (payload.get("protocol", existing["protocol"]) or "").strip()
    if protocol not in {"local_preview", "openai_compatible", "gemini_image", "custom_http"}:
        raise ValueError("不支持的协议类型")
    base_url = (payload.get("base_url", existing["base_url"]) or "").strip()
    model = (payload.get("model", existing["model"]) or "").strip()

    # Only overwrite api_key when explicitly provided and non-empty (or clear_api_key=True)
    if payload.get("clear_api_key"):
        api_key = ""
    elif "api_key" in payload and payload["api_key"] is not None and str(payload["api_key"]).strip() != "":
        api_key = str(payload["api_key"]).strip()
    else:
        api_key = existing["api_key"]

    extra_headers = payload.get("extra_headers", existing["extra_headers"])
    if isinstance(extra_headers, str):
        extra_headers = json.loads(extra_headers or "{}")
    response_path = (payload.get("response_path", existing["response_path"]) or "data.0.b64_json").strip()
    timeout_sec = max(5, min(600, int(payload.get("timeout_sec", existing["timeout_sec"]))))
    max_retries = max(0, min(5, int(payload.get("max_retries", existing["max_retries"]))))
    concurrency_limit = max(1, min(8, int(payload.get("concurrency_limit", existing["concurrency_limit"]))))
    is_enabled = 1 if payload.get("is_enabled", existing["is_enabled"]) else 0
    is_default = 1 if payload.get("is_default", existing["is_default"]) else 0
    ts = now_iso()

    with _DB_LOCK:
        conn = get_conn()
        try:
            if is_default:
                conn.execute("UPDATE providers SET is_default = 0")
                is_enabled = 1
            conn.execute(
                """
                UPDATE providers
                SET name = ?, protocol = ?, base_url = ?, model = ?, api_key = ?,
                    extra_headers_json = ?, response_path = ?, timeout_sec = ?,
                    max_retries = ?, concurrency_limit = ?, is_enabled = ?,
                    is_default = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name, protocol, base_url, model, api_key,
                    json.dumps(extra_headers, ensure_ascii=False),
                    response_path, timeout_sec, max_retries, concurrency_limit,
                    is_enabled, is_default, ts, provider_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_provider_public(provider_id)


def delete_provider(provider_id: str) -> bool:
    if provider_id == "prov_local_preview":
        raise ValueError("内置本地光影墙合成引擎不可删除")
    with _DB_LOCK:
        conn = get_conn()
        try:
            cur = conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))
            conn.commit()
            return cur.rowcount > 0
        finally:
            conn.close()


def _record_test_result(provider_id: str, status: str, message: str):
    ts = now_iso()
    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.execute(
                "UPDATE providers SET last_test_status = ?, last_test_message = ?, last_tested_at = ?, updated_at = ? WHERE id = ?",
                (status, message[:300], ts, ts, provider_id),
            )
            conn.commit()
        finally:
            conn.close()


def openai_compatible_root(base_url: str) -> str:
    """Normalize an OpenAI-compatible base URL to the API root that ends in /v1.

    Accepts the bare host (https://ai.centos.hk), the usual root (.../v1), or a full
    endpoint (.../v1/images/generations, .../v1/images/edits, .../v1/chat/completions).
    Without this, a bare host makes the edit call POST to the website itself, which
    answers with an HTML page instead of JSON.
    """
    root = (base_url or "").strip().rstrip("/")
    for suffix in ("/images/generations", "/images/edits", "/chat/completions", "/completions", "/responses", "/models"):
        if root.endswith(suffix):
            root = root[: -len(suffix)]
            break
    if not root.endswith("/v1"):
        root = root + "/v1"
    return root


def list_remote_models(base_url: str, api_key: str) -> dict:
    """Fetch the gateway model list. Does not send any photo."""
    base_url = (base_url or "").strip()
    api_key = (api_key or "").strip()
    if not base_url.startswith(("http://", "https://")):
        raise ValueError("接口地址必须以 http:// 或 https:// 开头")
    if not api_key:
        raise ValueError("请先填写 API Key，再获取模型列表")
    root = openai_compatible_root(base_url)
    headers = {
        "User-Agent": "Shiguang-Lightwall-Auto/4.2",
        "Authorization": "Bearer " + api_key,
        "Accept": "application/json",
    }
    req = urllib.request.Request(root + "/models", method="GET", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace") if e.fp else ""
        if e.code in (401, 403):
            raise ValueError(f"密钥或权限无效（HTTP {e.code}），请检查 API Key")
        raise ValueError(f"获取模型列表失败（HTTP {e.code}）：{body.strip()[:160]}")
    except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
        raise ValueError(f"无法连接接口地址：{e}")
    try:
        payload = json.loads(raw) if raw else {}
    except Exception:
        raise ValueError("模型列表不是有效数据，请检查接口地址是否正确")
    ids = []
    data = payload.get("data") if isinstance(payload, dict) else payload
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("id"):
                ids.append(str(item["id"]))
            elif isinstance(item, str) and item.strip():
                ids.append(item.strip())
    # Keep gateway order, drop duplicates.
    seen = set()
    models = []
    for mid in ids:
        if mid not in seen:
            seen.add(mid)
            models.append(mid)
    if not models:
        raise ValueError("接口已连通，但没有返回可用模型")
    preferred = "gpt-image-2.6-sunburst"
    return {"ok": True, "models": models, "preferred": preferred if preferred in models else "", "root": root}


def _probe_image_edit_model(root: str, model: str, headers: dict) -> str | None:
    """Ask /images/edits whether the model is accepted once an image part is present.

    Sends a multipart request whose image part is a few bytes that are NOT an image,
    so no customer photo leaves the machine and the gateway rejects the file before
    any generation. Returns an error message only when the gateway says the model is
    not an image model; otherwise returns None (inconclusive or fine).
    """
    boundary = "----LightwallProbe" + uuid.uuid4().hex
    crlf = "\r\n"

    def field(name, value):
        return (
            "--" + boundary + crlf
            + 'Content-Disposition: form-data; name="' + name + '"' + crlf
            + crlf + value + crlf
        ).encode("utf-8")

    body = field("model", model) + field("prompt", "connection test")
    body += (
        "--" + boundary + crlf
        + 'Content-Disposition: form-data; name="image"; filename="probe.bin"' + crlf
        + "Content-Type: application/octet-stream" + crlf + crlf
    ).encode("utf-8")
    body += b"not-an-image" + (crlf + "--" + boundary + "--" + crlf).encode("utf-8")
    h = dict(headers)
    h["Content-Type"] = "multipart/form-data; boundary=" + boundary
    req = urllib.request.Request(root.rstrip("/") + "/images/edits", data=body, headers=h, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            resp.read()
        return None
    except urllib.error.HTTPError as e:
        text = e.read().decode("utf-8", errors="replace") if e.fp else ""
        if "requires an image model" in text.lower():
            return (
                f"模型「{model}」在该密钥的模型列表中，但改图接口 /images/edits 在收到图片后判定它不是可用于改图的图像模型"
                f"（HTTP {e.code}：{text.strip()[:160]}）。完善全身会因此失败。"
                f"需要服务商确认该密钥所在分组是否真正开通图片编辑，或换用已开通图片编辑的分组/密钥。本次测试未发送照片。"
            )
        return None
    except Exception:
        return None


def test_provider_connection(provider_id: str) -> dict:
    """Test provider. Does not send customer photos.

    For openai_compatible, go beyond OPTIONS reachability: probe /models or a
    tiny JSON call so a wrong model name is reported as failure, not soft-ok.
    """
    prov = get_provider_internal(provider_id)
    if not prov:
        raise KeyError("未找到指定模型接口配置")

    protocol = prov["protocol"]
    if protocol == "local_preview":
        msg = "本地 Pillow 光影墙合成引擎正常，无需外网即可离线运行"
        _record_test_result(provider_id, "ok", msg)
        return {"ok": True, "status": "ok", "message": msg}

    base_url = (prov["base_url"] or "").strip()
    if not base_url or not base_url.startswith(("http://", "https://")):
        msg = "Base URL 格式无效，必须以 http:// 或 https:// 开头"
        _record_test_result(provider_id, "error", msg)
        return {"ok": False, "status": "error", "error_code": "PROVIDER_ERROR", "message": msg}

    if "/api/mock-image-edit" in base_url:
        headers = {"User-Agent": "Shiguang-Lightwall-Auto/4.2"}
        headers.update(prov.get("extra_headers") or {})
        try:
            req = urllib.request.Request(base_url, method="OPTIONS", headers=headers)
            with urllib.request.urlopen(req, timeout=min(10, int(prov.get("timeout_sec") or 60))) as resp:
                msg = f"连通性正常（HTTP {resp.status}）"
                _record_test_result(provider_id, "ok", msg)
                return {"ok": True, "status": "ok", "message": msg}
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 405, 501, 204):
                msg = f"连通性正常（HTTP {e.code}）"
                _record_test_result(provider_id, "ok", msg)
                return {"ok": True, "status": "ok", "message": msg}
            msg = f"接口返回异常状态（HTTP {e.code}）"
            _record_test_result(provider_id, "error", msg)
            return {"ok": False, "status": "error", "error_code": "PROVIDER_ERROR", "message": msg}
        except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
            msg = f"网络连接失败或超时：{e}"
            _record_test_result(provider_id, "error", msg)
            return {"ok": False, "status": "error", "error_code": "NETWORK_ERROR", "message": msg}

    if protocol in {"openai_compatible", "gemini_image"} and not (prov.get("api_key") or "").strip():
        msg = "尚未配置 API Key，请填写密钥后再测试"
        _record_test_result(provider_id, "error", msg)
        return {"ok": False, "status": "error", "error_code": "AUTH_ERROR", "message": msg}

    headers = {"User-Agent": "Shiguang-Lightwall-Auto/4.2"}
    headers.update(prov.get("extra_headers") or {})
    if protocol == "openai_compatible" and prov.get("api_key"):
        headers["Authorization"] = f"Bearer {prov['api_key']}"

    # openai_compatible: validate model against gateway (no customer photo)
    if protocol == "openai_compatible":
        root = openai_compatible_root(base_url)
        model = (prov.get("model") or "").strip()
        models_url = root + "/models"
        try:
            req = urllib.request.Request(models_url, method="GET", headers=headers)
            with urllib.request.urlopen(req, timeout=min(15, int(prov.get("timeout_sec") or 60))) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw) if raw else {}
            except Exception:
                payload = {}
            ids = []
            data = payload.get("data") if isinstance(payload, dict) else None
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("id"):
                        ids.append(str(item["id"]))
            if model and ids and model not in ids:
                sample = "、".join(ids[:8]) + ("…" if len(ids) > 8 else "")
                msg = (
                    f"模型名「{model}」不在该网关当前可用列表中。"
                    f"请到服务商后台核对后改成可用模型名。"
                    + (f"当前可见示例：{sample}" if sample else "")
                )
                _record_test_result(provider_id, "error", msg)
                return {"ok": False, "status": "error", "error_code": "MODEL_NOT_FOUND", "message": msg}
            if model and ids and model in ids:
                probe = _probe_image_edit_model(root, model, headers)
                if probe is not None:
                    _record_test_result(provider_id, "error", probe)
                    return {"ok": False, "status": "error", "error_code": "MODEL_NOT_IMAGE", "message": probe}
                msg = f"连通性正常，模型「{model}」在列表中，改图接口未拒绝该模型名（未发送照片，未实际生图）"
                _record_test_result(provider_id, "ok", msg)
                return {"ok": True, "status": "ok", "message": msg}
            # /models ok but empty list — fall through to generations probe
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            if e.code in (401, 403):
                msg = f"鉴权失败（HTTP {e.code}），请检查 API Key 或权限"
                _record_test_result(provider_id, "error", msg)
                return {"ok": False, "status": "error", "error_code": "AUTH_ERROR", "message": msg}
            # continue to generations probe for other codes
        except (urllib.error.URLError, socket.timeout, TimeoutError):
            pass

        # Lightweight generations probe (no image / no customer photo)
        gen_url = root + "/images/generations"
        body = json.dumps({
            "model": model or "gpt-image-1",
            "prompt": "connectivity probe",
            "n": 1,
            "size": "256x256",
        }).encode("utf-8")
        h2 = dict(headers)
        h2["Content-Type"] = "application/json"
        try:
            req = urllib.request.Request(gen_url, data=body, headers=h2, method="POST")
            with urllib.request.urlopen(req, timeout=min(20, int(prov.get("timeout_sec") or 60))) as resp:
                msg = f"连通性正常（生图接口 HTTP {resp.status}）"
                _record_test_result(provider_id, "ok", msg)
                return {"ok": True, "status": "ok", "message": msg}
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            low = raw.lower()
            if e.code in (401, 403):
                msg = f"鉴权失败（HTTP {e.code}），请检查 API Key 或权限"
                _record_test_result(provider_id, "error", msg)
                return {"ok": False, "status": "error", "error_code": "AUTH_ERROR", "message": msg}
            if e.code == 404 or "model_not_found" in low or "not configured" in low or "does not exist" in low:
                msg = (
                    f"模型或路径不可用（HTTP {e.code}）。"
                    f"当前模型名「{model or '（空）'}」在网关上未配置或改图/生图路径不对。"
                    f"请到服务商后台核对可用模型名与接口地址，再回来修改。"
                )
                _record_test_result(provider_id, "error", msg)
                return {"ok": False, "status": "error", "error_code": "MODEL_NOT_FOUND", "message": msg}
            if e.code in (400, 422) and ("billing" in low or "quota" in low):
                msg = f"账号额度或计费异常（HTTP {e.code}），请检查服务商账户"
                _record_test_result(provider_id, "error", msg)
                return {"ok": False, "status": "error", "error_code": "PROVIDER_ERROR", "message": msg}
            if e.code in (400, 422):
                # Often means endpoint reached and auth accepted; model may still be wrong
                if "model" in low and ("empty" in low or "not" in low or "invalid" in low):
                    msg = f"模型参数被拒绝（HTTP {e.code}）：请核对模型名。详情摘要：{raw[:180]}"
                    _record_test_result(provider_id, "error", msg)
                    return {"ok": False, "status": "error", "error_code": "MODEL_NOT_FOUND", "message": msg}
                msg = f"网关已响应（HTTP {e.code}），基本连通；若完善全身仍失败，请再核模型名与改图路径 /images/edits"
                _record_test_result(provider_id, "ok", msg)
                return {"ok": True, "status": "ok", "message": msg}
            msg = f"接口返回异常状态（HTTP {e.code}）：{raw[:160]}"
            _record_test_result(provider_id, "error", msg)
            return {"ok": False, "status": "error", "error_code": "PROVIDER_ERROR", "message": msg}
        except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
            msg = f"网络连接失败或超时：{e}"
            _record_test_result(provider_id, "error", msg)
            return {"ok": False, "status": "error", "error_code": "NETWORK_ERROR", "message": msg}

    # Default: OPTIONS reachability (gemini / custom_http)
    req = urllib.request.Request(base_url, method="OPTIONS", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=min(10, int(prov.get("timeout_sec") or 60))) as resp:
            msg = f"连通性正常（HTTP {resp.status}）"
            _record_test_result(provider_id, "ok", msg)
            return {"ok": True, "status": "ok", "message": msg}
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            msg = f"鉴权失败（HTTP {e.code}），请检查 API Key 或权限"
            _record_test_result(provider_id, "error", msg)
            return {"ok": False, "status": "error", "error_code": "AUTH_ERROR", "message": msg}
        if e.code in (400, 404, 405, 501):
            # Soft reachability only — label clearly so users do not treat it as model-ready
            msg = f"域名可达（HTTP {e.code}），但未验证模型名是否可用。完善全身前请确认模型与改图接口"
            _record_test_result(provider_id, "ok", msg)
            return {"ok": True, "status": "ok", "message": msg}
        msg = f"接口返回异常状态（HTTP {e.code}）"
        _record_test_result(provider_id, "error", msg)
        return {"ok": False, "status": "error", "error_code": "PROVIDER_ERROR", "message": msg}
    except (urllib.error.URLError, socket.timeout, TimeoutError) as e:
        msg = f"网络连接失败或超时：{e}"
        _record_test_result(provider_id, "error", msg)
        return {"ok": False, "status": "error", "error_code": "NETWORK_ERROR", "message": msg}


def _extract_by_path(data, path: str):
    cur = data
    for part in (path or "").split("."):
        if not part:
            continue
        if isinstance(cur, list):
            cur = cur[int(part)]
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _classify_http_error(code: int, body_text: str) -> ProviderError:
    low = (body_text or "").lower()
    if code in (401, 403):
        return ProviderError("AUTH_ERROR", f"鉴权失败 (HTTP {code})，请检查 API Key", retryable=False)
    if code == 429:
        return ProviderError("RATE_LIMIT", "触发大模型限流 (HTTP 429)，系统将自动重试", retryable=True)
    if code in (400, 422) and any(k in low for k in ("safety", "policy", "content_policy", "blocked")):
        return ProviderError("CONTENT_POLICY", "触发内容安全策略拦截，请调整提示词或原片", retryable=False)
    if code >= 500:
        return ProviderError("PROVIDER_ERROR", f"上游服务异常 (HTTP {code})", retryable=True)
    if "requires an image model" in low:
        got = ""
        m = re.search(r'requires an image model,?\s*got\s*\\?"([^"\\]+)', body_text or "")
        if m:
            got = m.group(1)
        shown = f"「{got}」" if got else "当前模型"
        return ProviderError(
            "MODEL_NOT_IMAGE",
            f"请求失败 (HTTP {code}): 网关在收到图片后判定模型{shown}不是可用于改图的图像模型"
            f"（原文：{(body_text or '').strip()[:180]}）。请求已发到改图接口 /images/edits 并带上了图片，"
            f"所以不是软件走错接口或没传图。该名称即使出现在模型列表里、测试连接显示可用，带图改图时仍可能被这样拒绝；"
            f"改成同一列表里的其他同类名称通常也一样。需要服务商确认该密钥所在分组是否真正开通了图片编辑，"
            f"或换用已开通图片编辑的分组/密钥",
            retryable=False,
        )
    if "model_not_found" in low or "model name not specified" in low:
        return ProviderError(
            "MODEL_NOT_FOUND",
            f"请求失败 (HTTP {code}): 网关不认识当前模型名（原文：{(body_text or '').strip()[:180]}）。"
            f"请在大模型设置里把模型名称改成该密钥在服务商后台可用的模型名",
            retryable=False,
        )
    return ProviderError("PROVIDER_ERROR", f"请求失败 (HTTP {code}): {body_text[:180]}", retryable=False)


def _generate_local_preview(
    style: dict,
    copy_item: dict | None,
    photo_paths: list[str],
    width: int,
    height: int,
    item_index: int,
    signature_text: str = "",
    signature_font_path: str = "",
    signature_alpha=None,
    frame_config: dict | None = None,
    layout_overrides: dict | None = None,
) -> bytes:
    """
    Built-in offline studio-grade light-wall composite engine.
    Dual photos: primary stays in the matched/edited frame; secondary becomes a
    full-body outside figure (never a second frame).
    """
    return compose_local_lightwall(
        style=style,
        copy_item=copy_item,
        photo_paths=photo_paths,
        width=width,
        height=height,
        item_index=item_index,
        signature_text=signature_text or "",
        signature_font_path=signature_font_path or "",
        signature_alpha=signature_alpha,
        frame_config=frame_config,
        layout_overrides=layout_overrides,
    )


def generate_single_image(
    provider: dict,
    rendered_prompt: str,
    style: dict,
    copy_item: dict | None,
    photo_paths: list[str],
    width: int,
    height: int,
    item_index: int,
    signature_text: str = "",
    signature_mode: str = "",
    signature_font: str = "",
    signature_image_path: str = "",
    frame_config: dict | None = None,
    layout_overrides: dict | None = None,
) -> bytes:
    protocol = provider["protocol"]
    mode = (signature_mode or "").strip()
    if not mode:
        mode = "upload" if signature_image_path else ("font" if (signature_text or "").strip() else "none")
    font_path = signature_font_path(signature_font) or ""
    sig_alpha = None
    if mode == "upload":
        try:
            sig_alpha = extract_signature_alpha(signature_image_path)
        except SignatureExtractError as se:
            raise ProviderError("SIGNATURE_ERROR", str(se), retryable=False)
        signature_text = ""
    elif mode == "none":
        signature_text = ""
    timeout_sec = int(provider.get("timeout_sec") or 90)

    if protocol == "local_preview":
        return _generate_local_preview(
            style, copy_item, photo_paths, width, height, item_index, signature_text=signature_text,
            signature_font_path=font_path, signature_alpha=sig_alpha,
            frame_config=frame_config, layout_overrides=layout_overrides,
        )

    base_url = provider.get("base_url") or ""
    if not base_url.startswith(("http://", "https://")):
        raise ProviderError("PROVIDER_ERROR", "模型接口 Base URL 无效", retryable=False)

    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Shiguang-Lightwall-Auto/4.2",
    }
    headers.update(provider.get("extra_headers") or {})

    if protocol == "openai_compatible":
        if not provider.get("api_key"):
            raise ProviderError("AUTH_ERROR", "未配置 OpenAI 兼容接口 API Key", retryable=False)
        headers["Authorization"] = f"Bearer {provider['api_key']}"
        size_str = f"{width}x{height}" if f"{width}x{height}" in {"1024x1024", "1536x1024", "1024x1536", "1792x1024", "1024x1792"} else "1536x1024"
        body = {
            "model": provider.get("model") or "gpt-image-1",
            "prompt": rendered_prompt,
            "n": 1,
            "size": size_str,
            "response_format": "b64_json",
        }
        response_path = provider.get("response_path") or "data.0.b64_json"
    elif protocol == "gemini_image":
        if not provider.get("api_key"):
            raise ProviderError("AUTH_ERROR", "未配置 Gemini / Imagen API Key", retryable=False)
        sep = "&" if "?" in base_url else "?"
        base_url = f"{base_url}{sep}key={provider['api_key']}"
        body = {
            "instances": [{"prompt": rendered_prompt}],
            "parameters": {"sampleCount": 1},
        }
        response_path = provider.get("response_path") or "predictions.0.bytesBase64Encoded"
    else:  # custom_http
        if provider.get("api_key"):
            headers.setdefault("Authorization", f"Bearer {provider['api_key']}")
        body = {
            "model": provider.get("model") or "",
            "prompt": rendered_prompt,
            "width": width,
            "height": height,
            "style_code": style["code"],
            "style_name": style["name"],
            "item_index": item_index,
        }
        response_path = provider.get("response_path") or "data.0.b64_json"

    req = urllib.request.Request(
        base_url,
        data=json.dumps(body).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            payload = json.loads(raw)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace") if e.fp else str(e)
        raise _classify_http_error(e.code, err_body)
    except (socket.timeout, TimeoutError):
        raise ProviderError("TIMEOUT", f"调用生图接口超时（>{timeout_sec}s）", retryable=True)
    except urllib.error.URLError as e:
        raise ProviderError("NETWORK_ERROR", f"无法连接生图接口：{e.reason}", retryable=True)
    except json.JSONDecodeError as e:
        raise ProviderError("PROVIDER_ERROR", f"接口返回非 JSON 响应：{e}", retryable=False)

    val = _extract_by_path(payload, response_path)
    if not val:
        # Fallback try common url field
        url_val = _extract_by_path(payload, "data.0.url") or payload.get("url")
        if url_val and isinstance(url_val, str) and url_val.startswith(("http://", "https://")):
            try:
                with urllib.request.urlopen(url_val, timeout=timeout_sec) as r:
                    result = r.read()
            except Exception as exc:
                raise ProviderError("NETWORK_ERROR", f"下载生成图片失败：{exc}", retryable=True)
        raise ProviderError("PROVIDER_ERROR", f"响应中未找到图片字段（路径: {response_path}）", retryable=False)

    if isinstance(val, str) and val.startswith(("http://", "https://")):
        with urllib.request.urlopen(val, timeout=timeout_sec) as r:
            result = r.read()

    if isinstance(val, str) and "," in val and val.startswith("data:image"):
        val = val.split(",", 1)[1]
    try:
        result = base64.b64decode(val)
    except Exception as exc:
        raise ProviderError("PROVIDER_ERROR", f"Base64 图片解码失败：{exc}", retryable=False)

    # External models cannot reliably reproduce a chosen font or a real uploaded
    # handwriting, so overlay the signature locally on the returned image.
    # The signature image itself is never sent to the external service.
    if sig_alpha is not None or (signature_text and signature_text.strip()):
        try:
            result = apply_signature_to_image(
                result, copy_item, signature_text=signature_text,
                signature_font_path=font_path, signature_alpha=sig_alpha,
                layout_overrides=layout_overrides,
            )
        except Exception as exc:
            raise ProviderError("SIGNATURE_ERROR", f"在外部成片上叠加签名失败：{exc}", retryable=False)
    return result
