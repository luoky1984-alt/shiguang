import base64
import email.parser
import email.policy
import json
from PIL import Image
import mimetypes
import os
import re
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Ensure project root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from backend.config import (
    HOST,
    PORT,
    FRONTEND_DIR,
    LEGACY_TEMPLATE_PATH,
    ASPECT_PRESETS,
    MAX_UPLOAD_BYTES,
)
from backend.db import init_db, get_conn, now_iso, _DB_LOCK
from backend.catalog import list_styles, get_style, list_copies, get_copy
from backend.storage import save_uploaded_photo, save_signature_upload, safe_remove, ensure_dirs
from backend.signature_assets import (
    FONTS_DIR,
    available_signature_fonts,
    signature_font_path,
    extract_signature_alpha,
    SignatureExtractError,
)
from backend.matting import (
    matting_status,
    matte_image,
    MattingError,
)
from backend.frame_assets import (
    BUILTIN_FRAMES,
    FRAME_TEXTURES,
    ensure_preset_frame_assets,
    get_builtin_frame_paths,
    save_custom_frame_upload,
)
from backend.prompt_engine import (
    SUPPORTED_VARIABLES,
    list_templates,
    get_template,
    create_template,
    update_template,
    delete_template,
    render_prompt,
)
from backend.providers import (
    list_providers,
    get_provider_public,
    create_provider,
    update_provider,
    delete_provider,
    test_provider_connection,
    list_remote_models,
    get_provider_internal,
)
from backend.outside_fullbody_prompt import (
    get_standard_prompt,
    PROMPT_META,
    merge_user_notes,
)
from backend.outside_figure import (
    analyze_cutout,
    enhance_outside_figure,
    local_mock_edit,
    OutsideFigureError,
)
from backend.task_worker import task_manager


def _json_bytes(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class LightwallHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format, *args):
        sys.stdout.write(f"[{now_iso()}] {self.address_string()} - {format % args}\n")
        sys.stdout.flush()

    def _send_json(self, data, status: int = 200):
        body = _json_bytes(data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _send_error(self, message: str, status: int = 400, code: str = "BAD_REQUEST"):
        self._send_json({"ok": False, "error_code": code, "message": message}, status=status)

    def _send_file(self, filepath: str, content_type: str = None, download_name: str = None, cache: str = "public, max-age=3600"):
        if not filepath or not os.path.isfile(filepath):
            self._send_error("文件不存在", 404, "NOT_FOUND")
            return
        ctype = content_type or mimetypes.guess_type(filepath)[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
            ctype = f"{ctype}; charset=utf-8"
        size = os.path.getsize(filepath)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", cache)
        if download_name:
            encoded = urllib.parse.quote(download_name)
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded}")
        self.end_headers()
        with open(filepath, "rb") as f:
            while True:
                chunk = f.read(65536)
                if not chunk:
                    break
                self.wfile.write(chunk)

    def _read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0:
            return {}
        if length > MAX_UPLOAD_BYTES + 2 * 1024 * 1024:
            raise ValueError("请求体过大")
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _parse_multipart_upload(self) -> tuple[str, bytes, str]:
        ctype = self.headers.get("Content-Type", "")
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > MAX_UPLOAD_BYTES + 1024 * 1024:
            raise ValueError("上传文件大小不合法")
        body = self.rfile.read(length)
        raw_msg = f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("utf-8") + body
        msg = email.parser.BytesParser(policy=email.policy.default).parsebytes(raw_msg)
        for part in msg.iter_parts():
            disp = part.get_content_disposition()
            if disp == "form-data" and part.get_filename():
                filename = part.get_filename()
                data = part.get_payload(decode=True)
                mime = part.get_content_type() or "image/jpeg"
                return filename, data, mime
        raise ValueError("未在表单中找到图片文件字段")

    def do_OPTIONS(self):
        # Lightweight connectivity probe used by provider connection tests.
        self.send_response(204)
        self.send_header("Allow", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        try:
            # 1. Health check
            if path == "/api/health":
                legacy_size = os.path.getsize(LEGACY_TEMPLATE_PATH) if os.path.isfile(LEGACY_TEMPLATE_PATH) else 0
                conn = get_conn()
                try:
                    counts = {
                        "providers": conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0],
                        "prompt_templates": conn.execute("SELECT COUNT(*) FROM prompt_templates").fetchone()[0],
                        "uploaded_photos": conn.execute("SELECT COUNT(*) FROM uploaded_photos").fetchone()[0],
                        "tasks": conn.execute("SELECT COUNT(*) FROM generation_tasks").fetchone()[0],
                        "gallery_items": conn.execute("SELECT COUNT(*) FROM gallery_items WHERE status='active'").fetchone()[0],
                    }
                finally:
                    conn.close()
                self._send_json({
                    "ok": True,
                    "service": "时光对望照片光影墙自动化生成系统",
                    "version": "4.2-auto",
                    "time": now_iso(),
                    "legacy_template_bytes": legacy_size,
                    "counts": counts,
                })
                return

            # 2. Legacy untouched offline HTML template
            if path == "/legacy/offline-template.html":
                self._send_file(LEGACY_TEMPLATE_PATH, content_type="text/html; charset=utf-8", cache="public, max-age=600")
                return

            # 3. Catalog endpoints
            if path == "/api/catalog/styles":
                items = [{k: v for k, v in s.items() if k not in ("file_path", "thumb_path")} for s in list_styles()]
                self._send_json({"ok": True, "count": len(items), "items": items})
                return

            m = re.match(r"^/api/catalog/styles/([^/]+)/(thumb|image)$", path)
            if m:
                s = get_style(m.group(1))
                if not s:
                    self._send_error("未找到光影墙风格", 404, "NOT_FOUND")
                    return
                self._send_file(s["thumb_path"] if m.group(2) == "thumb" else s["file_path"], content_type="image/jpeg")
                return

            if path == "/api/catalog/copies":
                items = [{k: v for k, v in c.items() if k not in ("file_path", "thumb_path")} for c in list_copies()]
                self._send_json({"ok": True, "count": len(items), "items": items})
                return

            m = re.match(r"^/api/catalog/copies/([^/]+)/(thumb|image)$", path)
            if m:
                c = get_copy(m.group(1))
                if not c:
                    self._send_error("未找到文案原稿", 404, "NOT_FOUND")
                    return
                self._send_file(c["thumb_path"] if m.group(2) == "thumb" else c["file_path"], content_type="image/jpeg")
                return

            if path == "/api/catalog/presets":
                self._send_json({"ok": True, "aspect_presets": ASPECT_PRESETS, "prompt_variables": SUPPORTED_VARIABLES})
                return

            # 3a. Matting status (local rembg + optional external)
            if path == "/api/matting/status":
                self._send_json(matting_status())
                return

            # 3b. Signature fonts & uploaded real signatures
            if path == "/api/signature-fonts":
                items = [
                    {
                        "id": f["id"],
                        "name": f["name"],
                        "desc": f["desc"],
                        "family": f["family"],
                        "file": f["file"],
                        "recommended": bool(f.get("recommended", False)),
                        "url": f"/api/signature-fonts/{f['id']}/file",
                        "preview_url": f"/api/signature-fonts/{f['id']}/preview",
                    }
                    for f in available_signature_fonts()
                ]
                self._send_json({"ok": True, "items": items})
                return

            m = re.match(r"^/api/signature-fonts/([a-z0-9_-]+)/file$", path)
            if m:
                fp = signature_font_path(m.group(1))
                if not fp or not os.path.isfile(fp) or os.path.dirname(os.path.abspath(fp)) != os.path.abspath(FONTS_DIR):
                    self._send_error("未找到签名字体", 404, "NOT_FOUND")
                    return
                ctype = "font/otf" if fp.lower().endswith(".otf") else "font/ttf"
                self._send_file(fp, content_type=ctype, cache="public, max-age=86400")
                return

            m = re.match(r"^/api/signature-fonts/([a-z0-9_-]+)/preview$", path)
            if m:
                from PIL import Image, ImageDraw, ImageFont
                import io as _io
                fp = signature_font_path(m.group(1))
                if not fp or not os.path.isfile(fp) or os.path.dirname(os.path.abspath(fp)) != os.path.abspath(FONTS_DIR):
                    self._send_error("未找到签名字体", 404, "NOT_FOUND")
                    return
                text_q = (qs.get("text") or ["周杰伦"])[0][:20] or "周杰伦"
                try:
                    size = int((qs.get("size") or ["128"])[0])
                except Exception:
                    size = 128
                size = max(48, min(256, size))
                font = ImageFont.truetype(fp, size)
                tmp = Image.new("RGBA", (8, 8), (0, 0, 0, 0))
                d0 = ImageDraw.Draw(tmp)
                bbox = d0.textbbox((0, 0), text_q, font=font)
                tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
                pad = 16
                im = Image.new("RGBA", (max(1, tw + pad * 2), max(1, th + pad * 2)), (0, 0, 0, 0))
                d = ImageDraw.Draw(im)
                d.text((pad - bbox[0], pad - bbox[1]), text_q, font=font, fill=(42, 34, 28, 255))
                buf = _io.BytesIO()
                im.save(buf, format="PNG")
                data = buf.getvalue()
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(data)
                return

            m = re.match(r"^/api/signatures/([^/]+)/(image|preview)$", path)
            if m:
                conn = get_conn()
                try:
                    row = conn.execute(
                        "SELECT file_path, preview_path, mime_type FROM signature_uploads WHERE id = ?", (m.group(1),)
                    ).fetchone()
                finally:
                    conn.close()
                if not row:
                    self._send_error("未找到签名图片", 404, "NOT_FOUND")
                    return
                if m.group(2) == "preview":
                    self._send_file(row["preview_path"], content_type="image/png", cache="no-cache")
                else:
                    self._send_file(row["file_path"], content_type=row["mime_type"])
                return

            # 3c. Built-in & custom frames
            if path == "/api/frames":
                ensure_preset_frame_assets()
                builtin_items = [
                    {
                        **f,
                        "thumb_url": f"/api/frames/{f['id']}/thumb",
                        "image_url": f"/api/frames/{f['id']}/image",
                    }
                    for f in BUILTIN_FRAMES
                ]
                conn = get_conn()
                try:
                    crows = conn.execute("SELECT * FROM custom_frames ORDER BY created_at DESC").fetchall()
                    custom_items = [
                        {
                            "id": r["id"],
                            "name": r["name"],
                            "subtitle": f"自定义上传 · {r['width']}×{r['height']}",
                            "original_name": r["original_name"],
                            "color": "#D6C6B0",
                            "mat_color": "#F3EFE9",
                            "texture": "matte",
                            "border_ratio": 0.024,
                            "is_builtin": False,
                            "width": r["width"],
                            "height": r["height"],
                            "thumb_url": f"/api/frames/{r['id']}/thumb",
                            "image_url": f"/api/frames/{r['id']}/image",
                            "created_at": r["created_at"],
                        }
                        for r in crows
                    ]
                finally:
                    conn.close()
                self._send_json({"ok": True, "items": builtin_items + custom_items, "textures": FRAME_TEXTURES})
                return

            m = re.match(r"^/api/frames/([^/]+)/(thumb|image)$", path)
            if m:
                fid, kind = m.group(1), m.group(2)
                builtin_paths = get_builtin_frame_paths(fid)
                if builtin_paths:
                    img_p, thumb_p = builtin_paths
                    self._send_file(thumb_p if kind == "thumb" else img_p, cache="public, max-age=86400")
                    return
                conn = get_conn()
                try:
                    row = conn.execute(
                        "SELECT file_path, thumb_path, mime_type FROM custom_frames WHERE id = ?", (fid,)
                    ).fetchone()
                finally:
                    conn.close()
                if not row:
                    self._send_error("未找到相框素材", 404, "NOT_FOUND")
                    return
                if kind == "thumb":
                    self._send_file(row["thumb_path"], content_type="image/jpeg", cache="no-cache")
                else:
                    self._send_file(row["file_path"], content_type=row["mime_type"])
                return

            # 4. Photos
            if path == "/api/photos":
                conn = get_conn()
                try:
                    rows = conn.execute("SELECT * FROM uploaded_photos ORDER BY created_at DESC").fetchall()
                    items = [
                        {
                            "id": r["id"],
                            "original_name": r["original_name"],
                            "width": r["width"],
                            "height": r["height"],
                            "file_size": r["file_size"],
                            "mime_type": r["mime_type"],
                            "image_url": f"/api/photos/{r['id']}/image",
                            "thumb_url": f"/api/photos/{r['id']}/thumb",
                            "created_at": r["created_at"],
                        }
                        for r in rows
                    ]
                finally:
                    conn.close()
                self._send_json({"ok": True, "items": items})
                return

            m = re.match(r"^/api/photos/([^/]+)/(thumb|image)$", path)
            if m:
                conn = get_conn()
                try:
                    row = conn.execute("SELECT file_path, thumb_path, mime_type FROM uploaded_photos WHERE id = ?", (m.group(1),)).fetchone()
                finally:
                    conn.close()
                if not row:
                    self._send_error("未找到照片", 404, "NOT_FOUND")
                    return
                fp = row["thumb_path"] if m.group(2) == "thumb" else row["file_path"]
                ct = "image/jpeg" if m.group(2) == "thumb" else row["mime_type"]
                self._send_file(fp, content_type=ct)
                return

            # 5. Prompt templates
            if path == "/api/prompts/outside-fullbody":
                self._send_json({
                    "ok": True,
                    "prompt": get_standard_prompt(),
                    "meta": PROMPT_META,
                })
                return

            if path == "/api/prompt-templates":
                enabled_only = qs.get("enabled_only", ["0"])[0] in ("1", "true")
                self._send_json({"ok": True, "items": list_templates(enabled_only=enabled_only)})
                return

            # 6. Providers (NEVER leaks raw api_key)
            if path == "/api/providers":
                self._send_json({"ok": True, "items": list_providers()})
                return

            m = re.match(r"^/api/providers/([^/]+)$", path)
            if m:
                p = get_provider_public(m.group(1))
                if not p:
                    self._send_error("未找到模型接口配置", 404, "NOT_FOUND")
                    return
                self._send_json({"ok": True, "item": p})
                return

            # 7. Tasks
            if path == "/api/tasks":
                status = qs.get("status", [""])[0]
                limit = int(qs.get("limit", ["50"])[0])
                self._send_json({"ok": True, "items": task_manager.list_tasks(status=status, limit=limit)})
                return

            m = re.match(r"^/api/tasks/([^/]+)$", path)
            if m:
                t = task_manager.get_task(m.group(1))
                if not t:
                    self._send_error("未找到任务", 404, "NOT_FOUND")
                    return
                self._send_json({"ok": True, "item": t})
                return

            # 8. Gallery & generated assets
            if path == "/api/gallery":
                style_code = qs.get("style_code", [""])[0]
                fav_only = qs.get("favorite", ["0"])[0] in ("1", "true")
                q = qs.get("q", [""])[0].strip()
                conn = get_conn()
                try:
                    clauses = ["g.status = 'active'"]
                    params = []
                    if style_code:
                        clauses.append("g.style_code = ?")
                        params.append(style_code)
                    if fav_only:
                        clauses.append("g.is_favorite = 1")
                    if q:
                        clauses.append("(g.title LIKE ? OR g.style_name LIKE ? OR g.copy_name LIKE ?)")
                        params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])
                    where = " AND ".join(clauses)
                    rows = conn.execute(
                        f"""
                        SELECT g.*, a.file_size, a.provider_name
                        FROM gallery_items g
                        JOIN generated_assets a ON g.asset_id = a.id
                        WHERE {where}
                        ORDER BY g.created_at DESC
                        LIMIT 120
                        """,
                        params,
                    ).fetchall()
                    items = [
                        {
                            "id": r["id"],
                            "asset_id": r["asset_id"],
                            "task_id": r["task_id"],
                            "title": r["title"],
                            "style_code": r["style_code"],
                            "style_name": r["style_name"],
                            "copy_code": r["copy_code"],
                            "copy_name": r["copy_name"],
                            "aspect_ratio": r["aspect_ratio"],
                            "width": r["width"],
                            "height": r["height"],
                            "file_size": r["file_size"],
                            "provider_name": r["provider_name"],
                            "source_photo_id": r["source_photo_id"],
                            "source_photo_url": f"/api/photos/{r['source_photo_id']}/image" if r["source_photo_id"] else "",
                            "is_favorite": bool(r["is_favorite"]),
                            "rendered_prompt": r["rendered_prompt"],
                            "image_url": f"/api/assets/{r['asset_id']}/image",
                            "thumb_url": f"/api/assets/{r['asset_id']}/thumb",
                            "download_url": f"/api/assets/{r['asset_id']}/download",
                            "created_at": r["created_at"],
                        }
                        for r in rows
                    ]
                finally:
                    conn.close()
                self._send_json({"ok": True, "count": len(items), "items": items})
                return

            m = re.match(r"^/api/assets/([^/]+)/(thumb|image|download)$", path)
            if m:
                conn = get_conn()
                try:
                    row = conn.execute(
                        "SELECT file_path, thumb_path, style_code, style_name, item_index FROM generated_assets WHERE id = ?",
                        (m.group(1),),
                    ).fetchone()
                finally:
                    conn.close()
                if not row:
                    self._send_error("未找到生成图片", 404, "NOT_FOUND")
                    return
                mode = m.group(2)
                if mode == "thumb":
                    self._send_file(row["thumb_path"], content_type="image/jpeg")
                elif mode == "download":
                    dl_name = f"时光对望_{row['style_code']}_{row['style_name']}_{row['item_index']}.jpg"
                    self._send_file(row["file_path"], content_type="image/jpeg", download_name=dl_name, cache="no-store")
                else:
                    self._send_file(row["file_path"], content_type="image/jpeg")
                return

            # 9. Static frontend files
            rel = path.lstrip("/") or "index.html"
            safe_rel = os.path.normpath(rel).lstrip(os.sep)
            if safe_rel.startswith(".."):
                self._send_error("禁止访问", 403, "FORBIDDEN")
                return
            target = os.path.join(FRONTEND_DIR, safe_rel)
            if os.path.isfile(target):
                self._send_file(target, cache="no-cache")
                return
            if not path.startswith("/api/"):
                self._send_file(os.path.join(FRONTEND_DIR, "index.html"), content_type="text/html; charset=utf-8", cache="no-cache")
                return

            self._send_error("接口不存在", 404, "NOT_FOUND")
        except Exception as exc:
            self._send_error(f"服务端错误：{exc}", 500, "INTERNAL_ERROR")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            # Upload photo
            if path == "/api/photos":
                ctype = self.headers.get("Content-Type", "")
                if "multipart/form-data" in ctype:
                    filename, data, mime = self._parse_multipart_upload()
                else:
                    body = self._read_json_body()
                    filename = body.get("filename") or "upload.jpg"
                    b64 = body.get("data_base64") or ""
                    if "," in b64:
                        b64 = b64.split(",", 1)[1]
                    data = base64.b64decode(b64)
                    mime = body.get("mime_type") or "image/jpeg"

                saved = save_uploaded_photo(filename, data, mime)
                ts = now_iso()
                with _DB_LOCK:
                    conn = get_conn()
                    try:
                        conn.execute(
                            """
                            INSERT INTO uploaded_photos (
                                id, original_name, stored_name, file_path, thumb_path,
                                mime_type, file_size, width, height, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                saved["id"], saved["original_name"], saved["stored_name"],
                                saved["file_path"], saved["thumb_path"], saved["mime_type"],
                                saved["file_size"], saved["width"], saved["height"], ts,
                            ),
                        )
                        conn.commit()
                    finally:
                        conn.close()

                self._send_json(
                    {
                        "ok": True,
                        "item": {
                            "id": saved["id"],
                            "original_name": saved["original_name"],
                            "width": saved["width"],
                            "height": saved["height"],
                            "file_size": saved["file_size"],
                            "mime_type": saved["mime_type"],
                            "image_url": f"/api/photos/{saved['id']}/image",
                            "thumb_url": f"/api/photos/{saved['id']}/thumb",
                            "created_at": ts,
                        },
                    },
                    status=201,
                )
                return

            # Local / optional-external matting for 框外人物
            if path == "/api/matting":
                ctype = self.headers.get("Content-Type", "")
                engine = "local"
                model = None
                provider_id = None
                if "multipart/form-data" in ctype:
                    filename, data, mime = self._parse_multipart_upload()
                else:
                    body = self._read_json_body()
                    filename = body.get("filename") or "person.jpg"
                    b64 = body.get("data_base64") or ""
                    if "," in b64:
                        b64 = b64.split(",", 1)[1]
                    if not b64:
                        self._send_error("缺少图片数据", 400, "VALIDATION_ERROR")
                        return
                    data = base64.b64decode(b64)
                    mime = body.get("mime_type") or "image/jpeg"
                    engine = (body.get("engine") or "local").strip().lower()
                    model = body.get("model")
                    provider_id = body.get("provider_id")
                if engine not in ("local", "builtin", "rembg", "external", "remote", "cloud"):
                    engine = "local"
                try:
                    result = matte_image(data, engine=engine, model=model, provider_id=provider_id)
                except MattingError as me:
                    self._send_error(str(me), 400, "MATTING_ERROR")
                    return
                self._send_json(
                    {
                        "ok": True,
                        "engine": result["engine"],
                        "model": result.get("model"),
                        "provider_id": result.get("provider_id"),
                        "provider_name": result.get("provider_name"),
                        "width": result["width"],
                        "height": result["height"],
                        "mime_type": result["mime_type"],
                        "data_base64": result["data_base64"],
                        "data_url": f"data:image/png;base64,{result['data_base64']}",
                    }
                )
                return

            # Upload handwritten signature (stored separately; never listed as a customer photo)
            if path == "/api/signatures":
                ctype = self.headers.get("Content-Type", "")
                if "multipart/form-data" in ctype:
                    filename, data, mime = self._parse_multipart_upload()
                else:
                    body = self._read_json_body()
                    filename = body.get("filename") or "signature.jpg"
                    b64 = body.get("data_base64") or ""
                    if "," in b64:
                        b64 = b64.split(",", 1)[1]
                    data = base64.b64decode(b64)
                    mime = body.get("mime_type") or "image/jpeg"
                saved = save_signature_upload(filename, data, mime)
                try:
                    alpha = extract_signature_alpha(saved["file_path"])
                except SignatureExtractError as se:
                    safe_remove(saved["file_path"])
                    self._send_error(str(se), 400, "SIGNATURE_NOT_FOUND")
                    return
                preview_path = os.path.join(os.path.dirname(saved["file_path"]), f"{saved['id']}_ink.png")
                # Preview: dark ink strokes on a transparent background
                ink_preview = Image.new("RGBA", alpha.size, (42, 34, 28, 0))
                ink_preview.putalpha(alpha)
                ink_preview.save(preview_path, format="PNG")
                ts = now_iso()
                with _DB_LOCK:
                    conn = get_conn()
                    try:
                        conn.execute(
                            """
                            INSERT INTO signature_uploads (
                                id, original_name, file_path, preview_path, mime_type,
                                file_size, width, height, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                saved["id"], saved["original_name"], saved["file_path"], preview_path,
                                saved["mime_type"], saved["file_size"], saved["width"], saved["height"], ts,
                            ),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                self._send_json(
                    {
                        "ok": True,
                        "item": {
                            "id": saved["id"],
                            "original_name": saved["original_name"],
                            "width": saved["width"],
                            "height": saved["height"],
                            "image_url": f"/api/signatures/{saved['id']}/image",
                            "preview_url": f"/api/signatures/{saved['id']}/preview",
                            "ink_width": alpha.width,
                            "ink_height": alpha.height,
                            "created_at": ts,
                        },
                    },
                    status=201,
                )
                return

            # Upload custom frame image (stored in custom_frames; never mixed into uploaded_photos)
            if path == "/api/frames":
                ctype = self.headers.get("Content-Type", "")
                custom_name = ""
                if "multipart/form-data" in ctype:
                    filename, data, mime = self._parse_multipart_upload()
                else:
                    body = self._read_json_body()
                    filename = body.get("filename") or "custom-frame.png"
                    custom_name = str(body.get("name") or "").strip()
                    b64 = body.get("data_base64") or ""
                    if "," in b64:
                        b64 = b64.split(",", 1)[1]
                    data = base64.b64decode(b64)
                    mime = body.get("mime_type") or "image/png"
                saved = save_custom_frame_upload(filename, data, mime)
                if custom_name:
                    saved["name"] = custom_name[:24]
                ts = now_iso()
                with _DB_LOCK:
                    conn = get_conn()
                    try:
                        conn.execute(
                            """
                            INSERT INTO custom_frames (
                                id, name, original_name, file_path, thumb_path,
                                mime_type, file_size, width, height, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                saved["id"], saved["name"], saved["original_name"], saved["file_path"],
                                saved["thumb_path"], saved["mime_type"], saved["file_size"],
                                saved["width"], saved["height"], ts,
                            ),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                self._send_json(
                    {
                        "ok": True,
                        "item": {
                            "id": saved["id"],
                            "name": saved["name"],
                            "subtitle": f"自定义上传 · {saved['width']}×{saved['height']}",
                            "original_name": saved["original_name"],
                            "color": "#D6C6B0",
                            "mat_color": "#F3EFE9",
                            "texture": "matte",
                            "border_ratio": 0.024,
                            "is_builtin": False,
                            "width": saved["width"],
                            "height": saved["height"],
                            "thumb_url": f"/api/frames/{saved['id']}/thumb",
                            "image_url": f"/api/frames/{saved['id']}/image",
                            "created_at": ts,
                        },
                    },
                    status=201,
                )
                return

            # Prompt templates
            if path == "/api/prompt-templates":
                item = create_template(self._read_json_body())
                self._send_json({"ok": True, "item": item}, status=201)
                return

            if path == "/api/prompt-templates/render":
                body = self._read_json_body()
                template_body = body.get("template_body")
                if not template_body and body.get("template_id"):
                    tpl = get_template(body["template_id"])
                    if not tpl:
                        self._send_error("模板不存在", 404, "NOT_FOUND")
                        return
                    template_body = tpl["template_body"]
                rendered = render_prompt(template_body or "", body.get("variables") or {})
                self._send_json({"ok": True, "rendered": rendered})
                return

            if path == "/api/providers/models":
                body = self._read_json_body()
                base_url = (body.get("base_url") or "").strip()
                api_key = (body.get("api_key") or "").strip()
                provider_id = (body.get("provider_id") or "").strip()
                if provider_id:
                    saved = get_provider_internal(provider_id)
                    if not saved:
                        self._send_error("未找到模型接口配置", 404, "NOT_FOUND")
                        return
                    if not base_url:
                        base_url = (saved.get("base_url") or "").strip()
                    if not api_key:
                        api_key = (saved.get("api_key") or "").strip()
                try:
                    result = list_remote_models(base_url, api_key)
                except ValueError as e:
                    self._send_error(str(e), 400, "MODEL_LIST_FAILED")
                    return
                self._send_json(result)
                return

            # Providers
            if path == "/api/providers":
                item = create_provider(self._read_json_body())
                self._send_json({"ok": True, "item": item}, status=201)
                return

            m = re.match(r"^/api/providers/([^/]+)/test$", path)
            if m:
                result = test_provider_connection(m.group(1))
                self._send_json({"ok": True, "result": result})
                return

            # Tasks
            if path == "/api/tasks":
                item = task_manager.create_task(self._read_json_body())
                self._send_json({"ok": True, "item": item}, status=201)
                return

            m = re.match(r"^/api/tasks/([^/]+)/cancel$", path)
            if m:
                item = task_manager.cancel_task(m.group(1))
                self._send_json({"ok": True, "item": item})
                return

            m = re.match(r"^/api/tasks/([^/]+)/retry$", path)
            if m:
                item = task_manager.retry_task(m.group(1))
                self._send_json({"ok": True, "item": item})
                return

            if path == "/api/tasks/cleanup":
                removed = task_manager.cleanup_failed_tasks()
                self._send_json({"ok": True, "removed": removed})
                return


            # Outside-figure analyze / enhance (LLM)
            if path == "/api/outside-figure/analyze":
                body = self._read_json_body()
                raw = None
                if body.get("image_base64") or body.get("data_url"):
                    b64 = body.get("image_base64") or body.get("data_url") or ""
                    if isinstance(b64, str) and "," in b64 and b64.strip().startswith("data:"):
                        b64 = b64.split(",", 1)[1]
                    raw = base64.b64decode(b64)
                elif body.get("photo_id"):
                    conn = get_conn()
                    try:
                        row = conn.execute(
                            "SELECT file_path FROM photos WHERE id = ?", (body["photo_id"],)
                        ).fetchone()
                    finally:
                        conn.close()
                    if not row:
                        self._send_error("未找到照片", 404, "NOT_FOUND")
                        return
                    with open(row["file_path"], "rb") as fh:
                        raw = fh.read()
                else:
                    self._send_error("请提供 image_base64 或 photo_id", 400, "VALIDATION_ERROR")
                    return
                result = analyze_cutout(raw)
                self._send_json(result)
                return

            if path == "/api/outside-figure/enhance":
                body = self._read_json_body()
                try:
                    result = enhance_outside_figure(body)
                except OutsideFigureError as oe:
                    self._send_error(oe.message, 400, oe.error_code)
                    return
                self._send_json(result)
                return

            if path == "/api/mock-image-edit":
                # Local verification endpoint — no customer photo leaves the machine.
                body = self._read_json_body()
                b64 = body.get("image_b64") or body.get("image_base64") or ""
                if isinstance(b64, str) and "," in b64 and b64.startswith("data:"):
                    b64 = b64.split(",", 1)[1]
                if not b64:
                    self._send_error("缺少 image_b64", 400, "VALIDATION_ERROR")
                    return
                prompt = body.get("prompt") or ""
                out = local_mock_edit(base64.b64decode(b64), prompt=prompt)
                self._send_json({
                    "ok": True,
                    "data": [{"b64_json": base64.b64encode(out).decode("ascii")}],
                    "message": "本机模拟改图（未调用真实大模型）",
                    "prompt_chars": len(prompt),
                })
                return

            self._send_error("接口不存在", 404, "NOT_FOUND")
        except KeyError as ke:
            self._send_error(str(ke).strip("'"), 404, "NOT_FOUND")
        except ValueError as ve:
            self._send_error(str(ve), 400, "VALIDATION_ERROR")
        except Exception as exc:
            self._send_error(f"服务端错误：{exc}", 500, "INTERNAL_ERROR")

    def do_PUT(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            m = re.match(r"^/api/prompt-templates/([^/]+)$", path)
            if m:
                item = update_template(m.group(1), self._read_json_body())
                self._send_json({"ok": True, "item": item})
                return

            m = re.match(r"^/api/providers/([^/]+)$", path)
            if m:
                item = update_provider(m.group(1), self._read_json_body())
                self._send_json({"ok": True, "item": item})
                return

            self._send_error("接口不存在", 404, "NOT_FOUND")
        except KeyError as ke:
            self._send_error(str(ke).strip("'"), 404, "NOT_FOUND")
        except ValueError as ve:
            self._send_error(str(ve), 400, "VALIDATION_ERROR")
        except Exception as exc:
            self._send_error(f"服务端错误：{exc}", 500, "INTERNAL_ERROR")

    def do_PATCH(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            m = re.match(r"^/api/gallery/([^/]+)$", path)
            if m:
                gid = m.group(1)
                body = self._read_json_body()
                with _DB_LOCK:
                    conn = get_conn()
                    try:
                        row = conn.execute("SELECT * FROM gallery_items WHERE id = ?", (gid,)).fetchone()
                        if not row:
                            self._send_error("未找到作品记录", 404, "NOT_FOUND")
                            return
                        is_fav = int(bool(body["is_favorite"])) if "is_favorite" in body else row["is_favorite"]
                        title = str(body["title"]).strip() if "title" in body and body["title"] else row["title"]
                        status = str(body["status"]) if "status" in body else row["status"]
                        conn.execute(
                            "UPDATE gallery_items SET is_favorite = ?, title = ?, status = ?, updated_at = ? WHERE id = ?",
                            (is_fav, title, status, now_iso(), gid),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                self._send_json({"ok": True, "id": gid, "is_favorite": bool(is_fav), "title": title})
                return

            self._send_error("接口不存在", 404, "NOT_FOUND")
        except Exception as exc:
            self._send_error(f"服务端错误：{exc}", 500, "INTERNAL_ERROR")

    def do_DELETE(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            m = re.match(r"^/api/frames/([^/]+)$", path)
            if m:
                fid = m.group(1)
                with _DB_LOCK:
                    conn = get_conn()
                    try:
                        row = conn.execute("SELECT file_path, thumb_path FROM custom_frames WHERE id = ?", (fid,)).fetchone()
                        if not row:
                            self._send_error("未找到自定义相框（内置相框不可删除）", 404, "NOT_FOUND")
                            return
                        conn.execute("DELETE FROM custom_frames WHERE id = ?", (fid,))
                        conn.commit()
                    finally:
                        conn.close()
                safe_remove(row["file_path"])
                safe_remove(row["thumb_path"])
                self._send_json({"ok": True, "deleted": fid})
                return

            m = re.match(r"^/api/photos/([^/]+)$", path)
            if m:
                pid = m.group(1)
                with _DB_LOCK:
                    conn = get_conn()
                    try:
                        row = conn.execute("SELECT file_path, thumb_path FROM uploaded_photos WHERE id = ?", (pid,)).fetchone()
                        if not row:
                            self._send_error("未找到照片", 404, "NOT_FOUND")
                            return
                        conn.execute("DELETE FROM uploaded_photos WHERE id = ?", (pid,))
                        conn.commit()
                    finally:
                        conn.close()
                safe_remove(row["file_path"])
                safe_remove(row["thumb_path"])
                self._send_json({"ok": True, "deleted": pid})
                return

            m = re.match(r"^/api/prompt-templates/([^/]+)$", path)
            if m:
                ok = delete_template(m.group(1))
                if not ok:
                    self._send_error("模板不存在", 404, "NOT_FOUND")
                    return
                self._send_json({"ok": True, "deleted": m.group(1)})
                return

            m = re.match(r"^/api/providers/([^/]+)$", path)
            if m:
                ok = delete_provider(m.group(1))
                if not ok:
                    self._send_error("模型接口不存在", 404, "NOT_FOUND")
                    return
                self._send_json({"ok": True, "deleted": m.group(1)})
                return

            m = re.match(r"^/api/tasks/([^/]+)$", path)
            if m:
                tid = m.group(1)
                with _DB_LOCK:
                    conn = get_conn()
                    try:
                        cur = conn.execute("DELETE FROM generation_tasks WHERE id = ?", (tid,))
                        conn.commit()
                        if cur.rowcount == 0:
                            self._send_error("任务不存在", 404, "NOT_FOUND")
                            return
                    finally:
                        conn.close()
                self._send_json({"ok": True, "deleted": tid})
                return

            m = re.match(r"^/api/gallery/([^/]+)$", path)
            if m:
                gid = m.group(1)
                with _DB_LOCK:
                    conn = get_conn()
                    try:
                        row = conn.execute(
                            """
                            SELECT g.asset_id, a.file_path, a.thumb_path
                            FROM gallery_items g
                            LEFT JOIN generated_assets a ON g.asset_id = a.id
                            WHERE g.id = ?
                            """,
                            (gid,),
                        ).fetchone()
                        if not row:
                            self._send_error("未找到作品记录", 404, "NOT_FOUND")
                            return
                        conn.execute("DELETE FROM gallery_items WHERE id = ?", (gid,))
                        if row["asset_id"]:
                            conn.execute("DELETE FROM generated_assets WHERE id = ?", (row["asset_id"],))
                        conn.commit()
                    finally:
                        conn.close()
                safe_remove(row["file_path"])
                safe_remove(row["thumb_path"])
                self._send_json({"ok": True, "deleted": gid})
                return

            self._send_error("接口不存在", 404, "NOT_FOUND")
        except ValueError as ve:
            self._send_error(str(ve), 400, "VALIDATION_ERROR")
        except Exception as exc:
            self._send_error(f"服务端错误：{exc}", 500, "INTERNAL_ERROR")


def run_server():
    ensure_dirs()
    init_db()
    server = ThreadingHTTPServer((HOST, PORT), LightwallHandler)
    import threading
    threading.Thread(target=lambda: (list_styles(), list_copies()), daemon=True).start()
    print(f"[时光对望自动生成系统] 服务已启动: http://{HOST}:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
