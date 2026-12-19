import os
import json
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from backend.db import get_conn, now_iso, _DB_LOCK
from backend.catalog import get_style, get_copy
from backend.prompt_engine import get_template, get_default_template, render_prompt
from backend.composition_rules import build_runtime_prompt
from backend.frame_assets import normalize_frame_config
from backend.providers import (
    get_provider_internal,
    get_default_provider_internal,
    generate_single_image,
    ProviderError,
)
from backend.storage import save_generated_image
from backend.signature_assets import (
    DEFAULT_SIGNATURE_FONT,
    signature_font_path,
    signature_font_name,
    extract_signature_alpha,
    SignatureExtractError,
)


class TaskManager:
    def __init__(self, max_workers: int = 3):
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="lw-worker")
        self._cancel_flags: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self._provider_sems: dict[str, threading.Semaphore] = {}

    def _get_provider_sem(self, provider_id: str, limit: int) -> threading.Semaphore:
        with self._lock:
            if provider_id not in self._provider_sems:
                self._provider_sems[provider_id] = threading.Semaphore(max(1, limit))
            return self._provider_sems[provider_id]

    def _row_to_task(self, row, include_assets: bool = False) -> dict:
        d = dict(row)
        d["photo_ids"] = json.loads(d.pop("photo_ids_json", "[]") or "[]")
        d["item_progress"] = json.loads(d.pop("item_progress_json", "[]") or "[]")
        d["frame_config"] = json.loads(d.pop("frame_config_json", "{}") or "{}")
        d["layout_overrides"] = json.loads(d.pop("layout_overrides_json", "{}") or "{}")
        if include_assets:
            conn = get_conn()
            try:
                assets = conn.execute(
                    "SELECT * FROM generated_assets WHERE task_id = ? ORDER BY item_index ASC",
                    (d["id"],),
                ).fetchall()
                d["assets"] = [
                    {
                        "id": a["id"],
                        "item_index": a["item_index"],
                        "width": a["width"],
                        "height": a["height"],
                        "file_size": a["file_size"],
                        "image_url": f"/api/assets/{a['id']}/image",
                        "thumb_url": f"/api/assets/{a['id']}/thumb",
                        "download_url": f"/api/assets/{a['id']}/download",
                        "created_at": a["created_at"],
                    }
                    for a in assets
                ]
            finally:
                conn.close()
        return d

    def list_tasks(self, status: str = "", limit: int = 50) -> list[dict]:
        conn = get_conn()
        try:
            if status:
                rows = conn.execute(
                    "SELECT * FROM generation_tasks WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM generation_tasks ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._row_to_task(r, include_assets=True) for r in rows]
        finally:
            conn.close()

    def get_task(self, task_id: str) -> dict | None:
        conn = get_conn()
        try:
            row = conn.execute("SELECT * FROM generation_tasks WHERE id = ?", (task_id,)).fetchone()
            return self._row_to_task(row, include_assets=True) if row else None
        finally:
            conn.close()

    def create_task(self, payload: dict) -> dict:
        photo_ids = payload.get("photo_ids") or []
        if not isinstance(photo_ids, list) or len(photo_ids) == 0:
            raise ValueError("请至少选择 1 张客户照片")
        photo_ids = [str(p) for p in photo_ids[:2]]

        style_code = str(payload.get("style_code") or "16").zfill(2)
        style = get_style(style_code)
        if not style:
            raise ValueError(f"未找到编号为 {style_code} 的光影墙风格")

        copy_code = str(payload.get("copy_code") or "none")
        copy_item = get_copy(copy_code) if copy_code != "none" else None
        copy_name = copy_item["name"] if copy_item else "无字模式"

        aspect_ratio = str(payload.get("aspect_ratio") or "2:1")
        output_width = max(512, min(4096, int(payload.get("output_width") or 2000)))
        output_height = max(512, min(4096, int(payload.get("output_height") or 1000)))
        count = max(1, min(4, int(payload.get("count") or 1)))
        custom_notes = str(payload.get("custom_notes") or "").strip()
        signature_text = str(payload.get("signature_text") or "").strip()[:20]
        signature_mode = str(payload.get("signature_mode") or "").strip().lower()
        signature_font = str(payload.get("signature_font") or "").strip()
        signature_photo_id = str(payload.get("signature_photo_id") or "").strip()
        signature_image_path = ""
        if signature_mode not in ("none", "font", "upload"):
            # Backward compatible: older clients only send signature_text.
            signature_mode = "upload" if signature_photo_id else ("font" if signature_text else "none")
        if signature_mode == "font" and not signature_text:
            signature_mode = "none"
        if signature_mode == "none":
            signature_text = ""
        if signature_mode != "upload":
            signature_photo_id = ""
        if signature_font and not signature_font_path(signature_font):
            raise ValueError(f"未找到所选签名字体：{signature_font}")
        signature_font = signature_font or DEFAULT_SIGNATURE_FONT
        if signature_mode == "upload":
            if not signature_photo_id:
                raise ValueError("已选择「上传本人签名」，请先上传本人手写签名图片")
            conn = get_conn()
            try:
                srow = conn.execute(
                    "SELECT file_path FROM signature_uploads WHERE id = ?", (signature_photo_id,)
                ).fetchone()
            finally:
                conn.close()
            if not srow or not os.path.isfile(srow["file_path"]):
                raise ValueError("上传的本人签名图片不存在或已被删除，请重新上传")
            signature_image_path = srow["file_path"]
            try:
                extract_signature_alpha(signature_image_path)
            except SignatureExtractError as se:
                raise ValueError(str(se))

        provider_id = payload.get("provider_id")
        provider = get_provider_internal(provider_id) if provider_id else get_default_provider_internal()
        if not provider:
            raise ValueError("没有可用的大模型生图接口，请先在后台启用或配置默认接口")
        if not provider["is_enabled"]:
            raise ValueError(f"所选接口「{provider['name']}」当前处于停用状态")

        tpl_id = payload.get("prompt_template_id")
        tpl = get_template(tpl_id) if tpl_id else get_default_template()
        if not tpl:
            raise ValueError("没有可用的提示词模板")

        rendered = render_prompt(
            tpl["template_body"],
            {
                "style_name": f"{style['code']}-{style['name']}",
                "wall_spec": style["spec"],
                "copy_text": f"{copy_item['code']} · {copy_item['name']}" if copy_item else "无字模式（不排文案）",
                "aspect_ratio": aspect_ratio,
                "size": f"{output_width}×{output_height}",
                "custom_notes": custom_notes or "无",
                "signature_text": signature_text or ("本人手写签名（上传图片）" if signature_mode == "upload" else "不署名"),
            },
        )
        frame_config = normalize_frame_config(payload.get("frame_config"))
        # Resolve custom frame path if user selected an uploaded custom frame
        cf_id = frame_config.get("custom_frame_id") or (
            frame_config.get("preset_id") if str(frame_config.get("preset_id", "")).startswith("frm_") else ""
        )
        if cf_id:
            conn = get_conn()
            try:
                frow = conn.execute("SELECT id, name, file_path FROM custom_frames WHERE id = ?", (cf_id,)).fetchone()
            finally:
                conn.close()
            if frow and os.path.isfile(frow["file_path"]):
                frame_config["custom_frame_id"] = frow["id"]
                frame_config["custom_frame_path"] = frow["file_path"]
                frame_config["custom_frame_name"] = frow["name"]

        layout_overrides = payload.get("layout_overrides")
        if not isinstance(layout_overrides, dict):
            layout_overrides = {}

        rendered = build_runtime_prompt(
            rendered,
            signature_text=signature_text,
            signature_mode=signature_mode,
            signature_font_name=signature_font_name(signature_font) if signature_mode == "font" else "",
            frame_config=frame_config,
            layout_overrides=layout_overrides,
        )

        # Verify photos exist
        conn = get_conn()
        try:
            placeholders = ",".join("?" for _ in photo_ids)
            found = conn.execute(
                f"SELECT id FROM uploaded_photos WHERE id IN ({placeholders})", photo_ids
            ).fetchall()
            if len(found) != len(set(photo_ids)):
                raise ValueError("部分已选照片不存在或已被删除")
        finally:
            conn.close()

        task_id = f"task_{uuid.uuid4().hex[:10]}"
        ts = now_iso()
        item_progress = [{"index": i, "progress": 0, "status": "pending"} for i in range(count)]

        with _DB_LOCK:
            conn = get_conn()
            try:
                conn.execute(
                    """
                    INSERT INTO generation_tasks (
                        id, status, progress, provider_id, provider_name,
                        prompt_template_id, prompt_template_name, photo_ids_json,
                        style_code, style_name, copy_code, copy_name,
                        aspect_ratio, output_width, output_height, count,
                        completed_count, custom_notes, signature_text, rendered_prompt,
                        item_progress_json, created_at, updated_at,
                        signature_mode, signature_font, signature_photo_id, signature_image_path,
                        frame_config_json, layout_overrides_json
                    ) VALUES (?, 'pending', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id, provider["id"], provider["name"],
                        tpl["id"], tpl["name"], json.dumps(photo_ids),
                        style["code"], style["name"], copy_code if copy_item else "none", copy_name,
                        aspect_ratio, output_width, output_height, count,
                        custom_notes, signature_text, rendered, json.dumps(item_progress), ts, ts,
                        signature_mode, signature_font, signature_photo_id, signature_image_path,
                        json.dumps(frame_config, ensure_ascii=False),
                        json.dumps(layout_overrides, ensure_ascii=False),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        self._submit(task_id)
        return self.get_task(task_id)

    def _submit(self, task_id: str):
        ev = threading.Event()
        with self._lock:
            self._cancel_flags[task_id] = ev
        self.executor.submit(self._run_task, task_id, ev)

    def cancel_task(self, task_id: str) -> dict:
        task = self.get_task(task_id)
        if not task:
            raise KeyError("未找到指定任务")
        if task["status"] in ("succeeded", "failed", "canceled"):
            return task
        with self._lock:
            ev = self._cancel_flags.get(task_id)
            if ev:
                ev.set()
        self._update_task(task_id, status="canceled", error_code="CANCELED", error_message="用户已手动取消任务", finished_at=now_iso())
        return self.get_task(task_id)

    def retry_task(self, task_id: str) -> dict:
        task = self.get_task(task_id)
        if not task:
            raise KeyError("未找到指定任务")
        if task["status"] in ("pending", "running", "post_processing"):
            raise ValueError("任务仍在执行中，无需重试")
        item_progress = [{"index": i, "progress": 0, "status": "pending"} for i in range(task["count"])]
        self._update_task(
            task_id,
            status="pending",
            progress=0,
            completed_count=0,
            item_progress_json=json.dumps(item_progress),
            error_code="",
            error_message="",
            started_at="",
            finished_at="",
        )
        self._submit(task_id)
        return self.get_task(task_id)

    def cleanup_failed_tasks(self) -> int:
        with _DB_LOCK:
            conn = get_conn()
            try:
                cur = conn.execute("DELETE FROM generation_tasks WHERE status IN ('failed', 'canceled')")
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def _update_task(self, task_id: str, **fields):
        fields["updated_at"] = now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields.keys())
        vals = list(fields.values()) + [task_id]
        with _DB_LOCK:
            conn = get_conn()
            try:
                conn.execute(f"UPDATE generation_tasks SET {cols} WHERE id = ?", vals)
                conn.commit()
            finally:
                conn.close()

    def _run_task(self, task_id: str, cancel_ev: threading.Event):
        t0 = time.monotonic()
        task = self.get_task(task_id)
        if not task or cancel_ev.is_set():
            return

        provider = get_provider_internal(task["provider_id"])
        if not provider:
            self._update_task(
                task_id,
                status="failed",
                error_code="PROVIDER_ERROR",
                error_message="关联的大模型接口已被删除",
                finished_at=now_iso(),
            )
            return

        style = get_style(task["style_code"])
        copy_item = get_copy(task["copy_code"]) if task["copy_code"] != "none" else None

        # Resolve uploaded photo paths
        conn = get_conn()
        try:
            photo_paths = []
            for pid in task["photo_ids"]:
                row = conn.execute("SELECT file_path FROM uploaded_photos WHERE id = ?", (pid,)).fetchone()
                if row:
                    photo_paths.append(row["file_path"])
        finally:
            conn.close()

        sem = self._get_provider_sem(provider["id"], provider.get("concurrency_limit") or 2)
        count = task["count"]
        max_retries = int(provider.get("max_retries") or 0)
        item_progress = [{"index": i, "progress": 0, "status": "pending"} for i in range(count)]

        self._update_task(
            task_id,
            status="running",
            progress=5,
            started_at=now_iso(),
            attempts=task["attempts"] + 1,
            item_progress_json=json.dumps(item_progress),
        )

        generated_records = []
        try:
            with sem:
                for i in range(count):
                    if cancel_ev.is_set():
                        self._update_task(task_id, status="canceled", error_code="CANCELED", error_message="任务已取消", finished_at=now_iso())
                        return

                    item_progress[i] = {"index": i, "progress": 25, "status": "running"}
                    overall = int(((i + 0.25) / count) * 85)
                    self._update_task(task_id, progress=max(8, overall), item_progress_json=json.dumps(item_progress))

                    img_bytes = None
                    last_err = None
                    for attempt in range(max_retries + 1):
                        if cancel_ev.is_set():
                            return
                        try:
                            img_bytes = generate_single_image(
                                provider=provider,
                                rendered_prompt=task["rendered_prompt"],
                                style=style,
                                copy_item=copy_item,
                                photo_paths=photo_paths,
                                width=task["output_width"],
                                height=task["output_height"],
                                item_index=i,
                                signature_text=task.get("signature_text") or "",
                                signature_mode=task.get("signature_mode") or "",
                                signature_font=task.get("signature_font") or "",
                                signature_image_path=task.get("signature_image_path") or "",
                                frame_config=task.get("frame_config") or {},
                                layout_overrides=task.get("layout_overrides") or {},
                            )
                            break
                        except ProviderError as pe:
                            last_err = pe
                            if not pe.retryable or attempt >= max_retries:
                                raise
                            backoff = min(4.0, 0.5 * (2 ** attempt))
                            time.sleep(backoff)
                        except Exception as exc:
                            last_err = ProviderError("PROVIDER_ERROR", f"生成异常：{exc}", retryable=False)
                            raise last_err

                    item_progress[i] = {"index": i, "progress": 85, "status": "post_processing"}
                    overall = int(((i + 0.85) / count) * 90)
                    self._update_task(task_id, progress=overall, item_progress_json=json.dumps(item_progress))

                    saved = save_generated_image(task_id, i + 1, img_bytes, ext=".jpg")
                    generated_records.append((i, saved))

                    item_progress[i] = {"index": i, "progress": 100, "status": "succeeded"}
                    overall = int(((i + 1) / count) * 92)
                    self._update_task(
                        task_id,
                        progress=overall,
                        completed_count=i + 1,
                        item_progress_json=json.dumps(item_progress),
                    )

            # Post-processing: automatic write-back into generated_assets and gallery_items
            self._update_task(task_id, status="post_processing", progress=96)
            ts = now_iso()
            source_photo_id = task["photo_ids"][0] if task["photo_ids"] else ""
            with _DB_LOCK:
                conn = get_conn()
                try:
                    for idx, saved in generated_records:
                        conn.execute(
                            """
                            INSERT INTO generated_assets (
                                id, task_id, item_index, file_path, thumb_path,
                                width, height, file_size, provider_name, style_code,
                                style_name, copy_code, copy_name, aspect_ratio,
                                rendered_prompt, meta_json, created_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                saved["id"], task_id, idx + 1, saved["file_path"], saved["thumb_path"],
                                saved["width"], saved["height"], saved["file_size"],
                                provider["name"], task["style_code"], task["style_name"],
                                task["copy_code"], task["copy_name"], task["aspect_ratio"],
                                task["rendered_prompt"],
                                json.dumps({"provider_protocol": provider["protocol"]}, ensure_ascii=False),
                                ts,
                            ),
                        )
                        gal_id = f"gal_{uuid.uuid4().hex[:10]}"
                        title = f"{task['style_code']}-{task['style_name']} · {task['copy_name']} #{idx + 1}"
                        conn.execute(
                            """
                            INSERT INTO gallery_items (
                                id, asset_id, task_id, title, style_code, style_name,
                                copy_code, copy_name, aspect_ratio, width, height,
                                source_photo_id, is_favorite, status, rendered_prompt,
                                created_at, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'active', ?, ?, ?)
                            """,
                            (
                                gal_id, saved["id"], task_id, title, task["style_code"], task["style_name"],
                                task["copy_code"], task["copy_name"], task["aspect_ratio"],
                                saved["width"], saved["height"], source_photo_id,
                                task["rendered_prompt"], ts, ts,
                            ),
                        )
                    conn.commit()
                finally:
                    conn.close()

            duration_ms = int((time.monotonic() - t0) * 1000)
            self._update_task(
                task_id,
                status="succeeded",
                progress=100,
                duration_ms=duration_ms,
                finished_at=now_iso(),
            )
        except ProviderError as pe:
            duration_ms = int((time.monotonic() - t0) * 1000)
            self._update_task(
                task_id,
                status="failed",
                error_code=pe.error_code,
                error_message=pe.message,
                duration_ms=duration_ms,
                finished_at=now_iso(),
            )
        except Exception as exc:
            duration_ms = int((time.monotonic() - t0) * 1000)
            self._update_task(
                task_id,
                status="failed",
                error_code="PROVIDER_ERROR",
                error_message=f"执行异常：{exc}",
                duration_ms=duration_ms,
                finished_at=now_iso(),
            )
        finally:
            with self._lock:
                self._cancel_flags.pop(task_id, None)


task_manager = TaskManager(max_workers=3)
