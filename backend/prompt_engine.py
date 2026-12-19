import json
import re
import uuid
from backend.db import get_conn, now_iso, _DB_LOCK

SUPPORTED_VARIABLES = [
    {"key": "style_name", "label": "光影墙风格名称", "example": "16-暖棕弧墙"},
    {"key": "wall_spec", "label": "墙体结构与光影说明", "example": "暖棕弧墙 · 经典右侧斜光弧墙"},
    {"key": "copy_text", "label": "相册文案名称", "example": "09 · 家的样子（或：无字模式）"},
    {"key": "aspect_ratio", "label": "画幅比例", "example": "2:1"},
    {"key": "size", "label": "输出分辨率", "example": "2000×1000"},
    {"key": "custom_notes", "label": "补充说明 / 微调要求", "example": "单人正面照，保留柔和暖光"},
]

def _row_to_dict(row) -> dict:
    d = dict(row)
    d["variables"] = json.loads(d.pop("variables_json", "[]") or "[]")
    d["is_enabled"] = bool(d["is_enabled"])
    d["is_default"] = bool(d["is_default"])
    d["is_system"] = bool(d["is_system"])
    return d


def extract_variables(template_body: str) -> list[str]:
    found = re.findall(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", template_body or "")
    seen = []
    for k in found:
        if k not in seen:
            seen.append(k)
    return seen


def render_prompt(template_body: str, context: dict) -> str:
    def repl(match):
        key = match.group(1).strip()
        val = context.get(key)
        if val is None or str(val).strip() == "":
            return "无" if key in ("custom_notes", "signature_text") else ""
        return str(val)

    return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", repl, template_body or "")


def list_templates(enabled_only: bool = False) -> list[dict]:
    conn = get_conn()
    try:
        sql = "SELECT * FROM prompt_templates"
        if enabled_only:
            sql += " WHERE is_enabled = 1"
        sql += " ORDER BY is_default DESC, is_system DESC, created_at ASC"
        rows = conn.execute(sql).fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()


def get_template(template_id: str) -> dict | None:
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM prompt_templates WHERE id = ?", (template_id,)).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def get_default_template() -> dict | None:
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM prompt_templates WHERE is_enabled = 1 ORDER BY is_default DESC, created_at ASC LIMIT 1"
        ).fetchone()
        return _row_to_dict(row) if row else None
    finally:
        conn.close()


def create_template(payload: dict) -> dict:
    name = (payload.get("name") or "").strip()
    body = (payload.get("template_body") or "").strip()
    if not name or not body:
        raise ValueError("模板名称与提示词正文不能为空")
    tid = f"tpl_{uuid.uuid4().hex[:10]}"
    code = (payload.get("code") or f"custom_{uuid.uuid4().hex[:6]}").strip()
    category = (payload.get("category") or "custom").strip()
    description = (payload.get("description") or "").strip()
    is_enabled = 1 if payload.get("is_enabled", True) else 0
    is_default = 1 if payload.get("is_default", False) else 0
    variables = extract_variables(body)
    ts = now_iso()

    with _DB_LOCK:
        conn = get_conn()
        try:
            if is_default:
                conn.execute("UPDATE prompt_templates SET is_default = 0")
            conn.execute(
                """
                INSERT INTO prompt_templates (
                    id, code, name, category, description, template_body,
                    variables_json, is_enabled, is_default, is_system, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                """,
                (
                    tid, code, name, category, description, body,
                    json.dumps(variables, ensure_ascii=False),
                    is_enabled, is_default, ts, ts,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_template(tid)


def update_template(template_id: str, payload: dict) -> dict:
    existing = get_template(template_id)
    if not existing:
        raise KeyError("未找到指定提示词模板")
    name = (payload.get("name", existing["name"]) or "").strip()
    body = (payload.get("template_body", existing["template_body"]) or "").strip()
    if not name or not body:
        raise ValueError("模板名称与提示词正文不能为空")
    category = (payload.get("category", existing["category"]) or "custom").strip()
    description = (payload.get("description", existing["description"]) or "").strip()
    is_enabled = 1 if payload.get("is_enabled", existing["is_enabled"]) else 0
    is_default = 1 if payload.get("is_default", existing["is_default"]) else 0
    variables = extract_variables(body)
    ts = now_iso()

    with _DB_LOCK:
        conn = get_conn()
        try:
            if is_default:
                conn.execute("UPDATE prompt_templates SET is_default = 0")
                is_enabled = 1
            conn.execute(
                """
                UPDATE prompt_templates
                SET name = ?, category = ?, description = ?, template_body = ?,
                    variables_json = ?, is_enabled = ?, is_default = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    name, category, description, body,
                    json.dumps(variables, ensure_ascii=False),
                    is_enabled, is_default, ts, template_id,
                ),
            )
            conn.commit()
        finally:
            conn.close()
    return get_template(template_id)


def delete_template(template_id: str) -> bool:
    existing = get_template(template_id)
    if not existing:
        return False
    if existing["is_system"]:
        raise ValueError("系统预置的 V4.2 规范模板不可删除，可选择停用")
    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.execute("DELETE FROM prompt_templates WHERE id = ?", (template_id,))
            conn.commit()
        finally:
            conn.close()
    return True
