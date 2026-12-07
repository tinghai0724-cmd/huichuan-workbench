# -*- coding: utf-8 -*-
"""从现有 MiniMax H3 工作流派生出「画布」专用的两支工作流。
- L2 定帧：16:9 / 0.4MP 文生图（多参考图），SaveImage 前缀 canvas_kf
- L3 视频：16:9 / 0.4MP / 5s 图生视频，SaveVideo 前缀 canvas/v
只改尺寸、时长、输出前缀与提示词占位，不动连线结构，保证在 ComfyUI 里能直接打开跑。
"""
import json
import os
import uuid

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WF = os.path.join(ROOT, "comfy_wf")


def load(name):
    with open(os.path.join(WF, name), "r", encoding="utf-8") as f:
        return json.load(f)


def save(data, name):
    with open(os.path.join(WF, name), "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    return os.path.join(WF, name)


def node(data, nid):
    for n in data["nodes"]:
        if n["id"] == nid:
            return n
    raise KeyError(nid)


def note(data, nid, pos, text, size=(420, 300)):
    data["nodes"].append({
        "id": nid, "type": "MarkdownNote", "title": "画布节点对应关系",
        "pos": list(pos), "size": list(size), "flags": {}, "order": 99, "mode": 0,
        "inputs": [], "outputs": [], "properties": {"text": ""},
        "widgets_values": [text], "color": "#2f5d9e", "bgcolor": "#1b2a3f",
    })


IMG_NOTE = """## 画布 · L2 定帧（测试版）

网页「生成 → 画布」里，L2 定帧节点就是跑这支工作流。

| 网页节点 | 这里的节点 |
| --- | --- |
| 提示词（抽屉里的文本框） | `PrimitiveStringMultiline` #38 |
| 参考图 1–4（L0 产品多视角 / 风格卡） | `LoadImage` #98 + `MiniMaxH3ImageConditioning` #54 / #89 |
| 画幅与像素 | `ResolutionSelector` #32（16:9 / 0.4 MP，multiple 32） |
| 种子 | `KSampler` #63 |
| 产出 | `SaveImage` #91（前缀 `canvas_kf`） |

规格：864 × 480（16:9，0.4 MP），8 步蒸馏采样，CFG 1。改画幅时记得把提示词里的画幅描述一起改。
"""

VID_NOTE = """## 画布 · L3 视频（测试版）

网页「生成 → 画布」里，L3 视频节点就是跑这支工作流，首帧取上游 L2 定帧的产出图。

| 网页节点 | 这里的节点 |
| --- | --- |
| 提示词（抽屉里的文本框） | `MiniMaxH3ImageToVideo` #15 |
| 首帧参考图 | `LoadImage` #39 → `ImageResizeKJv2` #14 |
| 画幅与像素 | `ResolutionSelector` #16 + `ImageResizeKJv2` #14（864 × 480） |
| 时长 | `PrimitiveFloat` #23（5 秒）→ `ComfyMathExpression` #24 换算帧数 |
| 种子 | `RandomNoise` #8 |
| 产出 | `SaveVideo` #22（前缀 `canvas/v`） |

规格：864 × 480（16:9，0.4 MP）、5 秒、4 步 turbo LoRA。尾帧可以接着喂下一段做接力。
"""


def build_image():
    d = load("Minimax-H3-image-尘星.json")
    node(d, 32)["widgets_values"] = ["16:9 (Widescreen)", 0.4, 32]
    n38 = node(d, 38)
    n38["widgets_values"] = ["16:9 横屏产品定帧：产品位于画面中央，干净背景，柔和自然光，浅景深，画面干净通透。"]
    node(d, 91)["widgets_values"] = ["canvas_kf"]
    node(d, 63)["widgets_values"][1] = "randomize"
    note(d, 130, (1400, 120), IMG_NOTE, (430, 520))
    d["id"] = str(uuid.uuid4())
    return save(d, "画布-L2定帧-16x9-0.4MP.json")


def build_video():
    d = load("minimax h3 图生视频.json")
    node(d, 14)["widgets_values"] = [864, 480, "lanczos", "crop", "0, 0, 0", "center", 32, "cpu"]
    node(d, 16)["widgets_values"] = ["16:9 (Widescreen)", 0.4, 32]
    node(d, 23)["widgets_values"] = 5
    node(d, 22)["widgets_values"] = ["canvas/v", "auto", "auto", "auto"]
    node(d, 15)["widgets_values"] = [
        "16:9 横屏产品短片，5 秒，真实棚拍质感：镜头缓慢推近产品，产品保持不动，"
        "背景为干净的深灰渐变空间，冷白轮廓光扫过产品表面，金属高光真实，"
        "结尾停在产品正面三分之四特写；无字幕、无水印、无文字。",
        864, 480, 73,
    ]
    note(d, 131, (900, 120), VID_NOTE, (430, 520))
    d["id"] = str(uuid.uuid4())
    return save(d, "画布-L3视频-16x9-0.4MP-5s.json")


if __name__ == "__main__":
    print(build_image())
    print(build_video())