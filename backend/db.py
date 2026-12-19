import os
import json
import sqlite3
import threading
from datetime import datetime, timezone, timedelta
from backend.config import DATA_DIR, DB_PATH, SOURCE_PKG_DIR

CST = timezone(timedelta(hours=8))
_DB_LOCK = threading.RLock()


def now_iso() -> str:
    return datetime.now(CST).strftime("%Y-%m-%d %H:%M:%S")


def get_conn() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def _read_source_txt(filename: str) -> str:
    p = os.path.join(SOURCE_PKG_DIR, filename)
    if os.path.isfile(p):
        with open(p, "r", encoding="utf-8") as f:
            return f.read().strip()
    return ""


def init_db():
    with _DB_LOCK:
        conn = get_conn()
        try:
            conn.executescript("""
            CREATE TABLE IF NOT EXISTS providers (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                protocol TEXT NOT NULL,
                base_url TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                api_key TEXT NOT NULL DEFAULT '',
                extra_headers_json TEXT NOT NULL DEFAULT '{}',
                response_path TEXT NOT NULL DEFAULT 'data.0.b64_json',
                timeout_sec INTEGER NOT NULL DEFAULT 90,
                max_retries INTEGER NOT NULL DEFAULT 2,
                concurrency_limit INTEGER NOT NULL DEFAULT 2,
                is_enabled INTEGER NOT NULL DEFAULT 1,
                is_default INTEGER NOT NULL DEFAULT 0,
                last_test_status TEXT DEFAULT '',
                last_test_message TEXT DEFAULT '',
                last_tested_at TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS prompt_templates (
                id TEXT PRIMARY KEY,
                code TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'custom',
                description TEXT NOT NULL DEFAULT '',
                template_body TEXT NOT NULL,
                variables_json TEXT NOT NULL DEFAULT '[]',
                is_enabled INTEGER NOT NULL DEFAULT 1,
                is_default INTEGER NOT NULL DEFAULT 0,
                is_system INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS uploaded_photos (
                id TEXT PRIMARY KEY,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                thumb_path TEXT NOT NULL,
                mime_type TEXT NOT NULL DEFAULT 'image/jpeg',
                file_size INTEGER NOT NULL DEFAULT 0,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS generation_tasks (
                id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending',
                progress INTEGER NOT NULL DEFAULT 0,
                provider_id TEXT NOT NULL,
                provider_name TEXT NOT NULL DEFAULT '',
                prompt_template_id TEXT NOT NULL,
                prompt_template_name TEXT NOT NULL DEFAULT '',
                photo_ids_json TEXT NOT NULL DEFAULT '[]',
                style_code TEXT NOT NULL,
                style_name TEXT NOT NULL DEFAULT '',
                copy_code TEXT NOT NULL DEFAULT 'none',
                copy_name TEXT NOT NULL DEFAULT '无字模式',
                aspect_ratio TEXT NOT NULL DEFAULT '2:1',
                output_width INTEGER NOT NULL DEFAULT 2000,
                output_height INTEGER NOT NULL DEFAULT 1000,
                count INTEGER NOT NULL DEFAULT 1,
                completed_count INTEGER NOT NULL DEFAULT 0,
                custom_notes TEXT NOT NULL DEFAULT '',
                rendered_prompt TEXT NOT NULL DEFAULT '',
                item_progress_json TEXT NOT NULL DEFAULT '[]',
                error_code TEXT DEFAULT '',
                error_message TEXT DEFAULT '',
                attempts INTEGER NOT NULL DEFAULT 0,
                duration_ms INTEGER NOT NULL DEFAULT 0,
                started_at TEXT DEFAULT '',
                finished_at TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS generated_assets (
                id TEXT PRIMARY KEY,
                task_id TEXT NOT NULL,
                item_index INTEGER NOT NULL DEFAULT 0,
                file_path TEXT NOT NULL,
                thumb_path TEXT NOT NULL,
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                file_size INTEGER NOT NULL DEFAULT 0,
                provider_name TEXT NOT NULL DEFAULT '',
                style_code TEXT NOT NULL DEFAULT '',
                style_name TEXT NOT NULL DEFAULT '',
                copy_code TEXT NOT NULL DEFAULT 'none',
                copy_name TEXT NOT NULL DEFAULT '',
                aspect_ratio TEXT NOT NULL DEFAULT '',
                rendered_prompt TEXT NOT NULL DEFAULT '',
                meta_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS gallery_items (
                id TEXT PRIMARY KEY,
                asset_id TEXT NOT NULL UNIQUE,
                task_id TEXT NOT NULL,
                title TEXT NOT NULL,
                style_code TEXT NOT NULL DEFAULT '',
                style_name TEXT NOT NULL DEFAULT '',
                copy_code TEXT NOT NULL DEFAULT 'none',
                copy_name TEXT NOT NULL DEFAULT '',
                aspect_ratio TEXT NOT NULL DEFAULT '',
                width INTEGER NOT NULL DEFAULT 0,
                height INTEGER NOT NULL DEFAULT 0,
                source_photo_id TEXT DEFAULT '',
                is_favorite INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'active',
                rendered_prompt TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """)
            # Migration: optional handwritten signature field
            cols = {row[1] for row in conn.execute("PRAGMA table_info(generation_tasks)").fetchall()}
            if "signature_text" not in cols:
                conn.execute("ALTER TABLE generation_tasks ADD COLUMN signature_text TEXT NOT NULL DEFAULT ''")
            # Migration: signature mode / handwriting font / uploaded real signature
            for col in ("signature_mode", "signature_font", "signature_photo_id", "signature_image_path"):
                if col not in cols:
                    conn.execute(f"ALTER TABLE generation_tasks ADD COLUMN {col} TEXT NOT NULL DEFAULT ''")
            # Migration: frame editor config & manual layout overrides
            for col in ("frame_config_json", "layout_overrides_json"):
                if col not in cols:
                    conn.execute(f"ALTER TABLE generation_tasks ADD COLUMN {col} TEXT NOT NULL DEFAULT '{{}}'")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS custom_frames (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    original_name TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    thumb_path TEXT NOT NULL,
                    mime_type TEXT NOT NULL DEFAULT 'image/png',
                    file_size INTEGER NOT NULL DEFAULT 0,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS signature_uploads (
                    id TEXT PRIMARY KEY,
                    original_name TEXT NOT NULL,
                    file_path TEXT NOT NULL,
                    preview_path TEXT NOT NULL DEFAULT '',
                    mime_type TEXT NOT NULL DEFAULT 'image/jpeg',
                    file_size INTEGER NOT NULL DEFAULT 0,
                    width INTEGER NOT NULL DEFAULT 0,
                    height INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()
            _seed_defaults(conn)
        finally:
            conn.close()


def _seed_defaults(conn: sqlite3.Connection):
    ts = now_iso()

    # 1. Seed default local_preview provider + sample external providers (disabled by default)
    existing_providers = conn.execute("SELECT COUNT(*) FROM providers").fetchone()[0]
    if existing_providers == 0:
        default_providers = [
            (
                "prov_local_preview",
                "本地光影墙合成引擎（默认 · 原图不出本机）",
                "local_preview",
                "local://pillow-composite-v1",
                "shiguang-composite-v4.2",
                "",
                "{}",
                "local",
                60,
                1,
                3,
                1,
                1,
                "ok",
                "本地合成引擎就绪（不外传客户原片）",
                ts,
                ts,
                ts,
            ),
            (
                "prov_openai_template",
                "OpenAI 兼容生图接口（待配置密钥）",
                "openai_compatible",
                "https://api.openai.com/v1/images/generations",
                "gpt-image-1",
                "",
                "{}",
                "data.0.b64_json",
                120,
                2,
                2,
                0,
                0,
                "",
                "未配置 API Key",
                "",
                ts,
                ts,
            ),
            (
                "prov_gemini_template",
                "Google Gemini / Imagen 生图接口（待配置密钥）",
                "gemini_image",
                "https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict",
                "imagen-3.0-generate-002",
                "",
                "{}",
                "predictions.0.bytesBase64Encoded",
                120,
                2,
                2,
                0,
                0,
                "",
                "未配置 API Key",
                "",
                ts,
                ts,
            ),
        ]
        conn.executemany(
            """
            INSERT INTO providers (
                id, name, protocol, base_url, model, api_key, extra_headers_json,
                response_path, timeout_sec, max_retries, concurrency_limit,
                is_enabled, is_default, last_test_status, last_test_message,
                last_tested_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            default_providers,
        )

    # 2. Seed 6 system prompt templates from the V4.2 source package + 13 rules
    existing_tpls = conn.execute("SELECT COUNT(*) FROM prompt_templates").fetchone()[0]
    if existing_tpls == 0:
        header_block = (
            "【本次生成参数】\n"
            "- 光影墙风格：{{style_name}}（{{wall_spec}}）\n"
            "- 相册文案：{{copy_text}}\n"
            "- 目标画幅与尺寸：{{aspect_ratio}}（{{size}}）\n"
            "- 艺术签名：{{signature_text}}\n"
            "- 补充说明：{{custom_notes}}\n"
            "----------------------------------------\n"
        )
        rules_13 = _read_source_txt("13-文案、艺术签名与墙面规范.txt")
        rules_excerpt = rules_13[:800] if rules_13 else "保留文案设计结构与艺术签名字体，使字迹与墙面角度、光线和空间感一致。"

        specs = [
            (
                "tpl_04_dual",
                "04_dual_essence",
                "04 · 双图精华提示词（默认）",
                "dual_image",
                "时光对望 V4.2 主力双图生成规范，兼顾竖幅无字主图与横版跨页文案贴合。",
                header_block + _read_source_txt("04-双图精华提示词.txt") + "\n\n【附：文案与墙面规范摘要】\n" + rules_excerpt,
                1,
            ),
            (
                "tpl_08_single",
                "08_single_no_text",
                "08 · 无字单图提示词",
                "single_no_text",
                "适用于 4:5 竖幅无字主图（20×25cm），强调原片完整入框、光影层次与无文字干扰。",
                header_block + _read_source_txt("08-无字单图提示词.txt"),
                0,
            ),
            (
                "tpl_09_album",
                "09_album_spread",
                "09 · 相册跨页提示词",
                "album_spread",
                "适用于 60×30cm 横版跨页相册，右页人物画框、左页延展墙面与原版文案贴合。",
                header_block + _read_source_txt("09-相册跨页提示词.txt"),
                0,
            ),
            (
                "tpl_10_wall",
                "10_wall_structure",
                "10 · 墙体结构与配色提示词",
                "wall_structure",
                "用于控制 21 款空墙结构参考的色调压暗（约 18%）、材质肌理与斜光方向。",
                header_block + _read_source_txt("10-墙体结构与配色提示词.txt"),
                0,
            ),
            (
                "tpl_11_gaze",
                "11_gaze_correction",
                "11 · 视线纠偏提示词",
                "gaze_fix",
                "当框外真人视线偏离画中主角眼睛时，用于定向微调框外人物转脸、下巴与瞳孔方向。",
                header_block + _read_source_txt("11-视线纠偏提示词.txt"),
                0,
            ),
            (
                "tpl_05_qa",
                "05_order_qa",
                "05 · 每单质检提示词",
                "qa_check",
                "交付前逐项核查框外视线、原片身份保留、墙色明暗、文案完整度与空间关系。",
                header_block + _read_source_txt("05-每单质检提示词.txt"),
                0,
            ),
        ]
        vars_json = json.dumps(
            ["style_name", "wall_spec", "copy_text", "aspect_ratio", "size", "signature_text", "custom_notes"],
            ensure_ascii=False,
        )
        for tid, code, name, cat, desc, body, is_def in specs:
            conn.execute(
                """
                INSERT INTO prompt_templates (
                    id, code, name, category, description, template_body,
                    variables_json, is_enabled, is_default, is_system, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 1, ?, ?)
                """,
                (tid, code, name, cat, desc, body, vars_json, is_def, ts, ts),
            )

    # 3. Ensure dedicated outside full-body fine-tuning prompt template exists
    has_fullbody_tpl = conn.execute(
        "SELECT COUNT(*) FROM prompt_templates WHERE id = 'tpl_12_fullbody_tune'"
    ).fetchone()[0]
    if has_fullbody_tpl == 0:
        from backend.composition_rules import OUTSIDE_FULLBODY_SPECIAL_RULES
        fb_header = (
            "【本次生成参数】\n"
            "- 光影墙风格：{{style_name}}（{{wall_spec}}）\n"
            "- 相册文案：{{copy_text}}\n"
            "- 目标画幅与尺寸：{{aspect_ratio}}（{{size}}）\n"
            "- 艺术签名：{{signature_text}}\n"
            "- 补充说明：{{custom_notes}}\n"
            "----------------------------------------\n"
        )
        fb_body = (
            fb_header
            + "【时光对望 · 框外全身照精调与互动纠偏专项模板】\n"
            + "用于双图模式重点优化第二张框外全身辅助人物的站位比例、真实全身完整度、与框内主角的眼神互动及三层落地光影。\n\n"
            + OUTSIDE_FULLBODY_SPECIAL_RULES
            + "\n\n【补充执行要求】\n"
            + "1. 第一张主照片严格保持原片画质与构图完整装入主相框，相框材质、色系、底纹与框条粗细严格遵循用户所选画框设置。\n"
            + "2. 若第二张原片边缘存在轻微杂物或环境反光，抠图融图时彻底净化边缘，确保人物头发丝、衣裙边缘与地面接触自然可信。\n"
            + "3. 整体保持透亮、立体、有 3D 空间穿透感的高级影楼画廊光影质感。"
        )
        vars_json = json.dumps(
            ["style_name", "wall_spec", "copy_text", "aspect_ratio", "size", "signature_text", "custom_notes"],
            ensure_ascii=False,
        )
        conn.execute(
            """
            INSERT INTO prompt_templates (
                id, code, name, category, description, template_body,
                variables_json, is_enabled, is_default, is_system, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, 1, ?, ?)
            """,
            (
                "tpl_12_fullbody_tune",
                "12_outside_fullbody_tune",
                "12 · 框外全身照精调与互动纠偏",
                "fullbody_tune",
                "专项强化框外全身站立比例（50%–54%）、身份服装保真、视线看向框内双眼中点及三层落地光影。",
                fb_body,
                vars_json,
                ts,
                ts,
            ),
        )

    
    # 3b. Always sync confirmed outside-fullbody standard prompt into tpl_12 (system template)
    try:
        from backend.outside_fullbody_prompt import OUTSIDE_FULLBODY_STANDARD_PROMPT, PROMPT_META
        fb_body = OUTSIDE_FULLBODY_STANDARD_PROMPT
        vars_json = json.dumps([], ensure_ascii=False)
        existing = conn.execute(
            "SELECT id FROM prompt_templates WHERE id = 'tpl_12_fullbody_tune'"
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE prompt_templates
                SET name = ?, category = ?, description = ?, template_body = ?,
                    variables_json = ?, is_enabled = 1, is_system = 1, updated_at = ?
                WHERE id = 'tpl_12_fullbody_tune'
                """,
                (
                    "12 · 框外完整照片提示词",
                    "fullbody_tune",
                    PROMPT_META.get("description") or "",
                    fb_body,
                    vars_json,
                    ts,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO prompt_templates (
                    id, code, name, category, description, template_body,
                    variables_json, is_enabled, is_default, is_system, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, 1, ?, ?)
                """,
                (
                    "tpl_12_fullbody_tune",
                    "12_outside_fullbody_tune",
                    "12 · 框外完整照片提示词",
                    "fullbody_tune",
                    PROMPT_META.get("description") or "",
                    fb_body,
                    vars_json,
                    ts,
                    ts,
                ),
            )
    except Exception:
        pass

    conn.commit()
    try:
        from backend.frame_assets import ensure_preset_frame_assets
        ensure_preset_frame_assets()
    except Exception:
        pass
