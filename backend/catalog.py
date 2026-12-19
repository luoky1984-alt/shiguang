import os
import re
from PIL import Image
from backend.config import WALL_STYLES_DIR, COPY_TEMPLATES_DIR, THUMBS_DIR
from backend.storage import make_thumbnail, ensure_dirs

# Mapping from 13-文案、艺术签名与墙面规范.txt
COPY_METADATA = [
    {"code": "01", "filename": "时光对望.jpg", "name": "时光对望", "recommended_walls": ["04"]},
    {"code": "02", "filename": "观己.jpg", "name": "观己", "recommended_walls": ["19"]},
    {"code": "03", "filename": "阅己.jpg", "name": "阅己", "recommended_walls": ["10", "12", "21"]},
    {"code": "04", "filename": "仰望我的光-孩子.jpg", "name": "仰望我的光（孩子版）", "recommended_walls": ["20"]},
    {"code": "05", "filename": "镜遇-孩子.jpg", "name": "镜遇（孩子版）", "recommended_walls": ["01"]},
    {"code": "06", "filename": "遇见另一个我.jpg", "name": "遇见另一个我", "recommended_walls": ["03", "08"]},
    {"code": "07", "filename": "回声.jpg", "name": "回声", "recommended_walls": ["17"]},
    {"code": "08", "filename": "恰好十岁.jpg", "name": "恰好十岁", "recommended_walls": ["14"]},
    {"code": "09", "filename": "家的样子.jpg", "name": "家的样子", "recommended_walls": ["16"]},
    {"code": "10", "filename": "镜遇-女性.jpg", "name": "镜遇（女性版）", "recommended_walls": ["11"]},
    {"code": "11", "filename": "自叙.jpg", "name": "自叙", "recommended_walls": ["18"]},
    {"code": "12", "filename": "仰望我的光-女性.jpg", "name": "仰望我的光（女性版）", "recommended_walls": ["05", "06", "15"]},
    {"code": "13", "filename": "与己赴约.jpg", "name": "与己赴约", "recommended_walls": ["07", "13"]},
    {"code": "14", "filename": "第三帧的我.jpg", "name": "第三帧的我", "recommended_walls": ["02"]},
]

# Wall light/structure notes based on V4.2 package
WALL_LIGHT_HINTS = {
    "01": "柔和斜光 · 珊瑚皇冠弧面层次",
    "02": "黑金追光 · 高反差聚光束",
    "03": "青柠蝶影 · AI补全空墙 · 柔和光斑",
    "04": "橄榄晨光 · AI补全空墙 · 晨间斜射光",
    "05": "杏色追光 · 暖调侧追光",
    "06": "石青远山 · 清冷远景层次墙",
    "07": "青瓷弧墙 · AI补全空墙 · 柔和弧面过渡",
    "08": "雾紫半拱 · AI补全空墙 · 半拱几何结构",
    "09": "香槟暖光 · AI补全空墙 · 注意无同名《悦己》文案",
    "10": "玫瑰茶棕 · 温润复古墙纹",
    "11": "岩灰侧光 · 质感微水泥与硬朗侧光",
    "12": "蝶翼投光 · 对称光影投射",
    "13": "青瓷油画 · 油画肌理墙面",
    "14": "蜜桃细砂 · 细腻砂岩暖墙",
    "15": "蔷薇柔光 · 柔焦漫反射光影",
    "16": "暖棕弧墙 · 经典右侧斜光弧墙",
    "17": "暖灰窗影 · 窗棂投影层次",
    "18": "冰蓝折光 · 清透折射光影",
    "19": "杏金拱廊 · 拱廊建筑纵深感",
    "20": "琥珀斜阳 · 黄金时刻斜阳束",
    "21": "暖砂映光 · 暖砂肌理与漫射光",
}

_STYLES_CACHE = None
_COPIES_CACHE = None


def list_styles() -> list[dict]:
    global _STYLES_CACHE
    if _STYLES_CACHE is not None:
        return _STYLES_CACHE

    ensure_dirs()
    styles = []
    if os.path.isdir(WALL_STYLES_DIR):
        for fname in sorted(os.listdir(WALL_STYLES_DIR)):
            if not fname.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            m = re.match(r"^(\d+)-(.+)\.(jpg|jpeg|png)$", fname, re.I)
            code = m.group(1) if m else fname[:2]
            name = m.group(2) if m else os.path.splitext(fname)[0]
            full_path = os.path.join(WALL_STYLES_DIR, fname)
            thumb_path = os.path.join(THUMBS_DIR, "styles", f"{code}.jpg")
            if not os.path.isfile(thumb_path):
                make_thumbnail(full_path, thumb_path, max_size=(480, 240))
            width, height = 4320, 2160
            try:
                with Image.open(full_path) as im:
                    width, height = im.size
            except Exception:
                pass
            rec_copy = next((c["code"] for c in COPY_METADATA if code in c["recommended_walls"]), None)
            styles.append({
                "code": code,
                "name": name,
                "filename": fname,
                "spec": WALL_LIGHT_HINTS.get(code, f"{code}号空墙结构参考"),
                "width": width,
                "height": height,
                "recommended_copy_code": rec_copy,
                "thumb_url": f"/api/catalog/styles/{code}/thumb",
                "image_url": f"/api/catalog/styles/{code}/image",
                "file_path": full_path,
                "thumb_path": thumb_path,
            })
    _STYLES_CACHE = styles
    return styles


def get_style(code: str) -> dict | None:
    for s in list_styles():
        if s["code"] == code:
            return s
    return None


def list_copies() -> list[dict]:
    global _COPIES_CACHE
    if _COPIES_CACHE is not None:
        return _COPIES_CACHE

    ensure_dirs()
    copies = []
    for meta in COPY_METADATA:
        full_path = os.path.join(COPY_TEMPLATES_DIR, meta["filename"])
        if not os.path.isfile(full_path):
            continue
        thumb_path = os.path.join(THUMBS_DIR, "copies", f"{meta['code']}.jpg")
        if not os.path.isfile(thumb_path):
            make_thumbnail(full_path, thumb_path, max_size=(480, 240))
        copies.append({
            "code": meta["code"],
            "name": meta["name"],
            "filename": meta["filename"],
            "recommended_walls": meta["recommended_walls"],
            "thumb_url": f"/api/catalog/copies/{meta['code']}/thumb",
            "image_url": f"/api/catalog/copies/{meta['code']}/image",
            "file_path": full_path,
            "thumb_path": thumb_path,
        })
    _COPIES_CACHE = copies
    return copies


def get_copy(code: str) -> dict | None:
    if not code or code == "none":
        return None
    for c in list_copies():
        if c["code"] == code:
            return c
    return None
