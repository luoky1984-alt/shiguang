import os
import re
import uuid
from PIL import Image
from backend.config import UPLOADS_DIR, GENERATED_DIR, THUMBS_DIR, SIGNATURES_DIR, ALLOWED_IMAGE_EXTS, MAX_UPLOAD_BYTES


def ensure_dirs():
    for d in [
        UPLOADS_DIR,
        GENERATED_DIR,
        os.path.join(THUMBS_DIR, "styles"),
        os.path.join(THUMBS_DIR, "copies"),
        os.path.join(THUMBS_DIR, "uploads"),
        os.path.join(THUMBS_DIR, "generated"),
    ]:
        os.makedirs(d, exist_ok=True)


def sanitize_filename(name: str) -> str:
    base = os.path.basename(name or "upload.jpg")
    stem, ext = os.path.splitext(base)
    ext = ext.lower()
    if ext not in ALLOWED_IMAGE_EXTS:
        ext = ".jpg"
    clean_stem = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff_-]+", "_", stem).strip("_")[:60] or "photo"
    return f"{clean_stem}{ext}"


def make_thumbnail(src_path: str, thumb_path: str, max_size=(480, 480)) -> str:
    os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
    with Image.open(src_path) as im:
        im = im.convert("RGB")
        im.thumbnail(max_size, Image.Resampling.LANCZOS)
        im.save(thumb_path, format="JPEG", quality=84, optimize=True)
    return thumb_path


def save_uploaded_photo(original_name: str, data: bytes, mime_type: str = "image/jpeg") -> dict:
    ensure_dirs()
    if not data:
        raise ValueError("上传文件内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"单张照片不能超过 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")

    safe_name = sanitize_filename(original_name)
    photo_id = uuid.uuid4().hex[:12]
    _, ext = os.path.splitext(safe_name)
    stored_name = f"{photo_id}{ext}"
    file_path = os.path.join(UPLOADS_DIR, stored_name)

    with open(file_path, "wb") as f:
        f.write(data)

    try:
        with Image.open(file_path) as im:
            width, height = im.size
    except Exception as exc:
        os.remove(file_path)
        raise ValueError(f"无效的图片文件: {exc}")

    thumb_name = f"{photo_id}.jpg"
    thumb_path = os.path.join(THUMBS_DIR, "uploads", thumb_name)
    make_thumbnail(file_path, thumb_path, max_size=(480, 480))

    return {
        "id": photo_id,
        "original_name": original_name or safe_name,
        "stored_name": stored_name,
        "file_path": file_path,
        "thumb_path": thumb_path,
        "mime_type": mime_type or "image/jpeg",
        "file_size": len(data),
        "width": width,
        "height": height,
    }


def save_generated_image(task_id: str, item_index: int, img_bytes: bytes, ext: str = ".jpg") -> dict:
    ensure_dirs()
    asset_id = uuid.uuid4().hex[:12]
    ext = ext if ext.startswith(".") else f".{ext}"
    stored_name = f"{task_id}_{item_index:02d}_{asset_id}{ext}"
    file_path = os.path.join(GENERATED_DIR, stored_name)
    with open(file_path, "wb") as f:
        f.write(img_bytes)

    with Image.open(file_path) as im:
        width, height = im.size

    thumb_path = os.path.join(THUMBS_DIR, "generated", f"{asset_id}.jpg")
    make_thumbnail(file_path, thumb_path, max_size=(640, 640))

    return {
        "id": asset_id,
        "file_path": file_path,
        "thumb_path": thumb_path,
        "width": width,
        "height": height,
        "file_size": len(img_bytes),
    }


def safe_remove(path: str):
    if path and os.path.isfile(path):
        try:
            os.remove(path)
        except OSError:
            pass


def save_signature_upload(original_name: str, data: bytes, mime_type: str = "image/jpeg") -> dict:
    """Store an uploaded handwritten-signature photo separately from customer photos."""
    os.makedirs(SIGNATURES_DIR, exist_ok=True)
    if not data:
        raise ValueError("上传文件内容为空")
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"签名图片不能超过 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB")
    safe_name = sanitize_filename(original_name or "signature.jpg")
    sig_id = "sig_" + uuid.uuid4().hex[:12]
    _, ext = os.path.splitext(safe_name)
    file_path = os.path.join(SIGNATURES_DIR, f"{sig_id}{ext}")
    with open(file_path, "wb") as f:
        f.write(data)
    try:
        with Image.open(file_path) as im:
            width, height = im.size
    except Exception as exc:
        os.remove(file_path)
        raise ValueError(f"无效的图片文件: {exc}")
    return {
        "id": sig_id,
        "original_name": original_name or safe_name,
        "file_path": file_path,
        "mime_type": mime_type or "image/jpeg",
        "file_size": len(data),
        "width": width,
        "height": height,
    }
