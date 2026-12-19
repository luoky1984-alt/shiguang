import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE_PKG_DIR = "/home/box/shiguang-source/时光对望-共好企业操作包-V4.2"
WALL_STYLES_DIR = os.path.join(SOURCE_PKG_DIR, "07-空墙结构参考")
COPY_TEMPLATES_DIR = os.path.join(SOURCE_PKG_DIR, "12-横版文案原稿")

DATA_DIR = os.path.join(BASE_DIR, "data")
DB_PATH = os.path.join(DATA_DIR, "lightwall.db")

STORAGE_DIR = os.path.join(BASE_DIR, "storage")
UPLOADS_DIR = os.path.join(STORAGE_DIR, "uploads")
GENERATED_DIR = os.path.join(STORAGE_DIR, "generated")
THUMBS_DIR = os.path.join(STORAGE_DIR, "thumbs")
SIGNATURES_DIR = os.path.join(STORAGE_DIR, "signatures")
FRAMES_DIR = os.path.join(STORAGE_DIR, "frames")
FRAME_PRESETS_DIR = os.path.join(FRAMES_DIR, "presets")
FRAME_CUSTOM_DIR = os.path.join(FRAMES_DIR, "custom")

FRONTEND_DIR = os.path.join(BASE_DIR, "frontend")
LEGACY_DIR = os.path.join(BASE_DIR, "legacy")
LEGACY_TEMPLATE_PATH = os.path.join(LEGACY_DIR, "offline-template.html")

HOST = os.environ.get("LIGHTWALL_HOST", "127.0.0.1")
PORT = int(os.environ.get("LIGHTWALL_PORT", "8890"))

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
ALLOWED_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp"}

ASPECT_PRESETS = [
    {"id": "16:9", "label": "16:9 横版宽幅", "width": 1920, "height": 1080, "desc": "适合横屏展示与客厅大墙"},
    {"id": "2:1", "label": "2:1 相册跨页 (60×30cm)", "width": 2000, "height": 1000, "desc": "贴合时光对望原版相册跨页比例"},
    {"id": "4:5", "label": "4:5 竖版主图 (20×25cm)", "width": 1200, "height": 1500, "desc": "贴合时光对望原版无字竖图比例"},
    {"id": "3:2", "label": "3:2 经典画幅", "width": 1800, "height": 1200, "desc": "全画幅相机标准横构图"},
    {"id": "4:3", "label": "4:3 展陈画幅", "width": 1600, "height": 1200, "desc": "展板与画框通用比例"},
    {"id": "1:1", "label": "1:1 方形画幅", "width": 1440, "height": 1440, "desc": "社交媒体与方形摆台"},
    {"id": "2:3", "label": "2:3 竖版人像", "width": 1200, "height": 1800, "desc": "竖幅人像与海报构图"},
]
