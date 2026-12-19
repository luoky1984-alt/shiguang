import os
# -*- coding: utf-8 -*-
"""Locked composition geometry from final-v12; wall/frame follow template + photo style + user edits."""

from backend.frame_assets import describe_frame_config

FRAME = {"left": 0.552, "top": 0.140, "width": 0.245, "height": 0.720}
OUTSIDE_FIGURE = {"left": 0.820, "top": 0.372, "height": 0.520}
SIGNATURE = {"right": 0.319, "top": 0.613, "height": 0.045, "max_width": 0.12}
# Legacy defaults only; runtime frame colors come from photo-style matching or user frame_config.
FRAME_COLOR = (20, 19, 18)
FRAME_MAT = (30, 28, 26)
FRAME_BEVEL = (42, 39, 36)
HANDWRITING_FONT_CANDIDATES = [
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts", "MaShanZheng-Regular.ttf"),
    "/usr/share/fonts/truetype/sand-box/google/Ma Shan Zheng/MaShanZheng-Regular.ttf",
    "/usr/share/fonts/truetype/sand-box/google/Liu Jian Mao Cao/LiuJianMaoCao-Regular.ttf",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
]
REMBG_PYTHON = "/workspace/rembg-venv/bin/python"
REMBG_MODEL = "bria-rmbg"

OUTSIDE_FULLBODY_SPECIAL_RULES = """【框外全身人物专项规则（重点训练与纠偏）】
A. 全身完整与人体比例：
- 框外人物必须是完整全身站立形态，严禁半身漂浮、严禁截断脚踝或鞋底、严禁违背人体工学异常拉长腿部或裙摆。
- 框外人物高度严格锁定在画布高度的 50%–54%，头顶位于主相框上 1/3 高度附近，双脚自然完整踩实地面（鞋底略低于主相框底沿），站立于主相框右侧外地面。
B. 人物身份与服装高保真：
- 严格锁定第二张原片的人物五官、脸型、年龄、发型、配饰、服饰款式与面料褶皱质感。
- 严禁换脸、严禁擅自改变衣物颜色或款式、严禁把辅助照片再塞进第二个小相框或画中画。
C. 自然体态与视线互动（重点纠偏）：
- 身体微侧向左侧主相框，肩胯放松，重心自然稳落在双脚；允许单手轻触或自然靠近相框外缘。
- 头部微转、下巴俯仰角度与双目虹膜方向必须高度协同：视线精准看向左侧主相框内主角的双眼中点，情绪柔和、专注、自然。
- 严禁眼睛直视镜头、严禁看向空墙或框外空白处、严禁眼球生硬斜瞟。
D. 融图光影与边界真实感：
- 彻底去除第二张原片背景，严禁人物外轮廓出现深色描边、黑线、锯齿或白边贴纸感。
- 必须重建三层真实空间光影：(1) 鞋底贴地 AO 接触暗影；(2) 沿主光源方向偏向左前方的柔和地面投影；(3) 靠墙一侧淡淡的墙面漫反射侧影。
- 人物整体色温、肤色明暗与主受光方向须与当前所选光影墙保持一致，自然融入墙面空间。"""

BAKED_PRODUCTION_PROMPT = (
    "【时光对望 · 系统内置生成规范｜构图效果以 final-v12 为标准】\n"
    "说明：final-v12 只约束构图比例、框外全身人物、互动关系、落款位置大小，以及透亮/光影/立体 3D 穿透感的效果标准。\n"
    "墙面结构、表面材质、配色与光影样式必须跟随用户当次选择的光影墙素材模板（21 款空墙各自不同，例如 01 珊瑚皇冠、02 黑金追光、16 暖棕弧墙）。\n"
    "禁止把所有风格强制画成 16 号暖棕弧墙；墙色按第一张原片背景中间色重新配色（V4.2），略深于背景并保留所选墙型的结构与光影特征。\n\n"
    "构图与比例：\n"
    "1. 主照片必须装入画面主相框内；等比完整入框，禁止裁切指定主角关键部位。\n"
    "2. 第二张照片是相框外的辅助照片，不得再装入第二个小相框。\n"
    "3. 框外人物必须抠掉背景，以全身站立形态出现在相框旁地面上；若原片非全身，外部大模型须在保持原片身份与服饰一致的前提下自然延伸补全下半身后再合成。\n"
    "4. 框外人物大小与站位按标准比例：人物高度约为画布高度的 50%–54%，头顶约在相框上 1/3 高度附近，双脚落在地面（约在相框下沿略下方），位置在主相框右侧外地面。\n"
    "5. 框外人物须与框内主角形成协调互动：头部与眼神看向框内人物双眼中点，身体可略侧向相框，手可轻触框缘；禁止只看镜头或看向别处。\n"
    "6. 落地光影：鞋底保留贴地 AO 接触阴影；地面柔和投影偏向左前方；墙上保留淡淡侧影；人物轮廓外禁止一圈深色描边或白边。\n\n"
    + OUTSIDE_FULLBODY_SPECIAL_RULES
    + "\n\n相框（按主照片风格匹配或严格遵循用户选定画框参数，禁止固定套用参考图哑黑金属框）：\n"
    "7. 相框材质与观感必须匹配上传主照片的风格气质（或用户指定的色系、底纹、框条粗细），保持简洁，符合年轻、简约风格；禁止厚重、华丽、繁饰或抢过照片的框。\n"
    "8. 花艺、柔和、年轻简约类照片：默认使用柔和或带一点艺术感的简洁相框（如柔雾象牙、浅暖白橡木、柔香槟拉丝），不要粗黑厚框。\n"
    "9. 相框框条粗细要与框内人物尺度协调：人物占比较大时框条略细，人物较小时框条可略增；若用户手动调节了框条大小则严格按设定执行。\n"
    "10. 不要因为参考图是细哑黑金属框，就把所有成片的相框材质统一改成哑黑。\n\n"
    "墙面：\n"
    "11. 墙面必须有光影质感、立体层次与 3D 穿透感，整体透亮，保留所选模板的肌理、斜光、框影与地面柔光，避免墙面发平发闷。\n\n"
    "签名：\n"
    "12. 签名方式三选一：不署名、手写字体、上传本人签名。选择不署名，或选择手写字体但未填写姓名时，画面完全不出现任何签名。\n"
    "13. 手写字体：用户可从多款中文手写字体（如毛笔楷书、行书、草书、手写随笔、圆润手写）中选择一款，用所选字体书写签名姓名。\n"
    "14. 上传本人签名：可使用用户在纸上书写、拍照上传的本人真实手写签名笔迹融图；须去除纸张背景、阴影与不均匀光照，只保留笔迹本身，保留原始笔画粗细、边缘过渡与笔迹形状，不得把纸张矩形底色贴到画面上；上传了本人签名时以本人签名为准。\n"
    "15. 签名位置与大小：位于左侧正文两行右下方，右缘与正文右缘对齐，与正文保持明显间距，字号小于正文，笔画连贯，有起笔与收笔；字体签名与本人签名均遵守此规则（若用户手动微调了位置则按微调位置执行）。\n"
    "16. 签名墨色随墙面深浅变化：深墙用浅墨，浅墙用深墨。禁止用呆板印刷体冒充手写；禁止套用样片姓名。\n\n"
    "模式边界：\n"
    "17. 单图模式只生成主相框内照片，不生成框外人物。\n"
    "18. 经典离线双图模板保持原样，不受本规范改写破坏。\n"
    "19. 客户原片默认仅本地合成，不外发。"
)


def _describe_layout_overrides(layout_overrides: dict | None) -> str:
    if not isinstance(layout_overrides, dict) or not layout_overrides:
        return "本单构图微调：沿用标准构图比例（未做手动位置微调）"
    notes = []
    fr = layout_overrides.get("frame")
    if isinstance(fr, dict) and fr:
        notes.append(
            f"相框(left={float(fr.get('left', FRAME['left'])):.3f}, top={float(fr.get('top', FRAME['top'])):.3f}, "
            f"width={float(fr.get('width', FRAME['width'])):.3f}, height={float(fr.get('height', FRAME['height'])):.3f})"
        )
    cp = layout_overrides.get("copy")
    if isinstance(cp, dict) and cp:
        notes.append(
            f"艺术字(dx={float(cp.get('dx', 0)):+.3f}, dy={float(cp.get('dy', 0)):+.3f}, scale={float(cp.get('scale', 1.0)):.2f})"
        )
    sg = layout_overrides.get("signature")
    if isinstance(sg, dict) and sg:
        notes.append(
            f"艺术签名(right={float(sg.get('right', SIGNATURE['right'])):.3f}, top={float(sg.get('top', SIGNATURE['top'])):.3f}, "
            f"scale={float(sg.get('scale', 1.0)):.2f})"
        )
    if not notes:
        return "本单构图微调：沿用标准构图比例（未做手动位置微调）"
    return "本单构图微调（用户已在预览画布手动调节，严格按此位置与比例执行）：" + "；".join(notes)


def build_runtime_prompt(
    base_template_body: str,
    signature_text: str = "",
    signature_mode: str = "",
    signature_font_name: str = "",
    frame_config: dict | None = None,
    layout_overrides: dict | None = None,
) -> str:
    mode = (signature_mode or "").strip()
    has_text = bool(signature_text and signature_text.strip())
    if mode == "upload":
        sig_line = (
            "本单签名：上传本人签名（使用用户上传的本人真实手写签名笔迹融图；"
            "由本地在成片上按落款位置规则叠加，外部模型请勿自行绘制任何签名或姓名）"
        )
    elif mode == "none" or not has_text:
        sig_line = "本单签名：不署名（画面中不得出现任何姓名）"
    else:
        font_part = f"，手写字体：{signature_font_name}" if signature_font_name else ""
        sig_line = "本单签名姓名：" + signature_text.strip() + f"（按手写落款规范绘制{font_part}）"

    frame_line = "本单画框配置：" + describe_frame_config(frame_config)
    layout_line = _describe_layout_overrides(layout_overrides)

    parts = [
        base_template_body.rstrip(),
        "",
        "----------------------------------------",
        BAKED_PRODUCTION_PROMPT,
        "",
        sig_line,
        frame_line,
        layout_line,
    ]
    return chr(10).join(parts)

# Confirmed 2026-12-19 standard prompt for LLM outside-figure edit (verbatim).
from backend.outside_fullbody_prompt import (
    OUTSIDE_FULLBODY_STANDARD_PROMPT,
    get_standard_prompt as get_outside_fullbody_standard_prompt,
    merge_user_notes as merge_outside_fullbody_notes,
)

