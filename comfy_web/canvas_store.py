#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
画布（测试版）数据层
------------------------------------------------
结构按《产品 TVC AI 工作流复用模板（LibTV 画布版）》：
L0 资产 → L1 脚本 → L2 定帧 → L3 视频 → L4 剪辑 → L5 配乐
每层带节点预算与硬性约束；节点、连线、运行状态都落在 data/canvas.json。
"""

import json
import os
import threading
import time

CANVAS_DEFAULT_ASPECT = "16:9 (Widescreen)"

LAYERS = [
    {"id": "L0", "name": "资产", "en": "ASSET", "budget": [8, 12],
     "constraint": "产品图只认多视角，风格图只给光影，两者绝不混用",
     "note": "产品六视图 + 4–6 张风格光影卡 + 空间构图参考"},
    {"id": "L1", "name": "脚本", "en": "SCRIPT", "budget": [1, 3],
     "constraint": "先定时间轴再出图，一镜一帧",
     "note": "分镜时间表与修订说明"},
    {"id": "L2", "name": "定帧", "en": "KEYFRAME", "budget": [10, 20],
     "constraint": "每帧首位参考必须是产品多视角图",
     "note": "镜头数 + 2–4 个修正版"},
    {"id": "L3", "name": "视频", "en": "VIDEO", "budget": [6, 12],
     "constraint": "单段不超过 10 秒，分辨率全片统一",
     "note": "版本数 × 段数"},
    {"id": "L4", "name": "剪辑", "en": "EDIT", "budget": [2, 5],
     "constraint": "时间线按帧对齐，每版一条",
     "note": "每版复制新节点，不覆盖旧版"},
    {"id": "L5", "name": "配乐", "en": "AUDIO", "budget": [1, 3],
     "constraint": "必须连进剪辑节点，否则等于没做",
     "note": "30 秒器乐，裁到成片长度"},
]

# 文档里的 10 镜时间表：镜号 / 时间码 / 景别焦段机位 / 光位与场景 / 画面任务
SHOTS = [
    ("01", "0–1.8s", "全景，28mm 环境广角，房间入口眼平高度",
     "玻璃工作室自然日光，右后暖阳、左前冷补", "建立空间，产品悬浮显形，占画宽 55%", 55),
    ("02", "1.8–3.8s", "微距，100mm，低空斜俯拍",
     "焦糖暖光切出几何阴影，右侧黑旗压暗", "键面质感，字符清晰，前后景轻柔虚化", 82),
    ("03", "3.8–5.4s", "极近特写，90mm 低机位侧面",
     "暖棕到炭黑渐变，上方窄条柔光", "标志性旋钮占画高 35%，纹理与厚度准确", 60),
    ("04", "5.4–7.2s", "微距，100mm，正对右端略俯",
     "冷灰网格工作台，冷白柔光加黑负补", "屏幕与按键控制区，屏幕保持全黑无 UI", 78),
    ("05", "7.2–9.5s", "中景，65mm，侧后方",
     "黑灰雕塑空间，冷白轮廓光加克制暖边", "完整机身厚度与背板，产品与岩石不接触", 62),
    ("06", "9.5–11.3s", "近景，100mm，底部朝向镜头",
     "灰阶精密棚，窄条白柔光", "铭牌与螺丝结构，背板占画宽 85%", 85),
    ("07", "11.3–13s", "中景，弧形空间，轻微鱼眼",
     "上冷灰蓝、下淡琥珀，冷白主光", "背景弧度带空间感，产品本身不畸变", 58),
    ("08", "13–15.5s", "三列分屏，50% + 25% + 25%",
     "统一暖琥珀侧光加白柔补", "正面英雄、旋钮微距、铭牌近景同屏对比", 90),
    ("09", "15.5–18.5s", "高位俯拍 70 度，占画宽 68%",
     "冷白日光条带，右后微弱暖反射", "完整布局与配色，接触区域软阴影", 68),
    ("10", "18.5–22.5s", "英雄镜头，75mm 正面三分之四",
     "回到第一镜同一工作室，落日斜窗影", "产品落台收尾，上方留白，不生成广告字", 55),
]

A_TMPL = (
    "生成单张 16:9 横版高级 TVC 产品广告场景定帧，写实摄影视觉风格，"
    "物理真实全局照明、精细 PBR 材质、柔和高光滚降、真实微观粗糙度、干净电影级商业渲染。"
    "唯一产品身份依据 = <Picture 1>，这是同一件产品的多个视角，不是多件产品。"
    "严格保留外壳配色、部件数量与位置、标志性结构、比例、轮廓、材质、字符标识。"
    "禁止照搬风格图中的其他产品、配色或品牌。不要生成多产品拼图、产品重设计、变形、随机文字、人物、手、水印。"
    "风格图只参考光影、场景与背景材质。风格参考：<Picture 2>、<Picture 3>。"
    "当前镜头：%s；%s；产品位于画面中央偏左，完整产品占画宽 %d%%，%s。"
)

B_TMPL = (
    "根据唯一产品身份参考 <Picture 1>，生成一张 16:9 产品广告微距定帧。只存在一件产品，"
    "必须逐项复述外观特征并保持完全一致，不要新增功能键行、滚轮或其他部件。"
    "%s，%s，%s。主体占画幅 %d%%，焦内清晰、焦外轻柔虚化。"
    "无缝渐变背景，左上大型柔光切出几何阴影，右侧压暗，细白反射刻画倒角。"
    "真实微颗粒哑光材质，背景不出现任何文字、logo、第二件产品、人物、手。"
)

C_TMPL = (
    "对 <Picture 1> 做极小范围局部修正，原图所有建筑、家具、机位、窗框、光照保持像素级相同，不重构场景。"
    "错误物体位于画面横向约 51%%、纵向约 68%% 的位置：桌下多出来的一把小键盘，必须彻底删除，"
    "并补成连续正常的木地板。该区域绝对没有产品或其他电子设备。"
    "同时把正确状态：桌面中央显示器正前方放一件正常尺寸产品放到位，位置约横向 51%%、纵向 59%%，"
    "平躺伏在桌面上，前缘朝向相机。除该区域外不允许任何变化。"
)

D_TMPL = (
    "编辑 <Picture 1>，保持同一空间、原相机位置、白墙、天窗、右侧窗、沙发、书架、木地板的构图与透视完全不变。"
    "只把需要同步的陈设调整为与 <Picture 2> 一致：产品平放姿态、桌面清空。"
    "相机 yaw 偏航 0 度、roll 横滚 0 度，镜头光轴对准产品中心，75mm 等效正常透视，轻微 25 度俯拍。"
    "产品前缘与画面底边严格平行，左右两端距离相机相等、透视尺寸相等，不能一侧近一侧远，不能斜放。"
)

V_TMPL = (
    "制作 5 秒、16:9 的 %s 产品 TVC 分段，C4D Cinema4D + Octane Render 级写实三维广告视觉，"
    "物理正确的全局光照、细腻材质、真实微观粗糙度、柔和高光滚降、自然接触阴影、克制运动模糊。"
    "产品身份最高优先级 = <Picture 1>：逐项复述外观特征，全片只有一件产品，不生成其他品牌。"
    "运动设计（时间只是同一段运镜的节拍，不是分镜切点）：0–1.5s %s；1.5–3.5s %s；3.5–5s %s。"
    "一致性硬约束：空间锁定、家具不移动、产品不离桌、同一件产品。"
    "禁止：切镜、叠化、场景变形、第二件产品、字幕、水印、人物、手。"
)


def _kf_prompt(shot):
    no, tc, lens, light, task, pct = shot
    if no in ("02", "03", "04", "06"):
        return B_TMPL % (lens, light, task, pct)
    return A_TMPL % (lens, light, pct, task)


def default_graph():
    nodes, links = [], []

    def add(nid, layer, kind, title, sub, x, y, w, h, **kw):
        n = {"id": nid, "layer": layer, "kind": kind, "title": title, "sub": sub,
             "x": x, "y": y, "w": w, "h": h, "status": "idle", "prompt": "",
             "img": None, "run": None, "badge": kw.pop("badge", ""),
             "budget_note": kw.pop("budget_note", ""), "template": kw.pop("template", "")}
        n.update(kw)
        nodes.append(n)
        return n

    def link(a, b, kind="data"):
        links.append({"from": a, "to": b, "kind": kind})

    # ---------- L0 资产（8） ----------
    add("a_product", "L0", "asset", "product-sixviews", "六视图 · 纯灰底 · 长边 ≥2048",
        60, 70, 236, 168, badge="唯一身份", template="产品多视角图")
    styles = [
        ("a_style1", "style01-sun", "自然日光"),
        ("a_style2", "style02-warm", "暖金"),
        ("a_style3", "style03-cool", "冷白"),
        ("a_style4", "style04-gray", "灰阶"),
        ("a_style5", "style05-split", "分屏影调"),
    ]
    for i, (nid, name, tone) in enumerate(styles):
        add(nid, "L0", "asset", name, "风格光影卡 · " + tone,
            60, 270 + i * 176, 236, 168, badge="只给光影", template="风格光影卡")
    add("a_space", "L0", "asset", "opening-room", "空间构图参考 · 锁透视",
        355, 70, 236, 168, badge="锁透视", template="空间构图参考")
    add("a_detail", "L0", "asset", "product-back", "局部细节 · 铭牌/旋钮/接口",
        355, 270, 236, 168, badge="细节补图", template="局部细节参考")

    # ---------- L1 脚本（2） ----------
    add("s_timeline", "L1", "script", "分镜时间表 · 10 镜", "0–22.5s · 一快一慢一快",
        655, 90, 236, 168, badge="10 镜", template="分镜脚本")
    add("s_revise", "L1", "script", "修订说明 · V2", "结尾修正 + 机位锁定",
        655, 290, 236, 168, badge="V2", template="修订说明")

    # ---------- L2 定帧（12） ----------
    for i, shot in enumerate(SHOTS):
        no, tc, lens, light, task, pct = shot
        col, row = (0, i) if i < 5 else (1, i - 5)
        add(f"k{no}", "L2", "keyframe", f"{no}｜{tc}｜{light.split('，')[0]}",
            lens.split("，")[0] + " · " + task[:14],
            955 + col * 285, 70 + row * 196, 236, 176,
            badge="定帧", template="模板 A/B", prompt=_kf_prompt(shot))
        link("a_product", f"k{no}")
        link("s_timeline", f"k{no}", "script")
    add("k_c1", "L2", "keyframe", "修正版C｜04 控制区", "只改 5% 画面 · 百分比定点删除",
        955 + 285, 70 + 5 * 196, 236, 176, badge="修正版", template="模板 C", prompt=C_TMPL)
    add("k_d1", "L2", "keyframe", "修正版D｜10 结尾机位", "yaw 0 / roll 0 · 前缘平行",
        955 + 285, 70 + 6 * 196, 236, 176, badge="修正版", template="模板 D", prompt=D_TMPL)
    for sid in ("a_style1", "a_style2", "a_style3", "a_style4", "a_style5"):
        link(sid, "k01")
        link(sid, "k10")
    link("a_space", "k01")
    link("a_space", "k10")
    link("a_detail", "k03")
    link("a_detail", "k06")
    link("s_revise", "k_c1", "script")
    link("s_revise", "k_d1", "script")

    # ---------- L3 视频（6） ----------
    segs = [
        ("v1a", "V1前 0–10s", "01–05 建立与细节", "相机从入口前进，光斑开始移动", "穿过前景接近桌面", "减速停在产品侧前方", ["k01", "k02", "k03", "k04", "k05"]),
        ("v1b", "V1后 10–20s", "06–10 多角度收尾", "从铭牌近景起手", "分屏信息密度拉满", "回到英雄镜头落台", ["k06", "k07", "k08", "k09", "k10"]),
        ("v2a", "V2前 0–10s", "V2 重跑前半段", "机位略低，起手更稳", "穿过前景，速度均匀", "停在控制区侧前方", ["k01", "k02", "k04"]),
        ("v2b", "V2后 10–20s", "V2 结尾修正版", "从俯拍切回正面", "保持 yaw 0、roll 0", "产品落台，上方留白", ["k09", "k10", "k_d1"]),
        ("v3a", "V3前 0–10s", "V3 候选版", "开场光源更冷", "微距段落节奏加快", "停在旋钮特写", ["k03", "k04"]),
        ("v3b", "V3后 10–20s", "V3 候选版", "分屏段落高光压低", "俯拍段落下压半档", "英雄镜头收尾", ["k08", "k09", "k10"]),
    ]
    for i, (nid, title, sub, a, b, c, ups) in enumerate(segs):
        add(nid, "L3", "video", title, sub, 1590, 60 + i * 196, 236, 168,
            badge="≤5s 测试", template="五段骨架",
            prompt=V_TMPL % ("机械键盘", a, b, c))
        for u in ups:
            link(u, nid)
    link("a_product", "v1a")

    # ---------- L4 剪辑（3） ----------
    add("e_v1", "L4", "edit", "剪辑 V1", "16:9 · 20s · 段1 0–10 / 段2 10–20",
        2235, 70, 236, 168, badge="版本 1", template="智能剪辑")
    add("e_v2", "L4", "edit", "剪辑 V2", "替换后半段 · 结尾修正",
        2235, 270, 236, 168, badge="版本 2", template="智能剪辑")
    add("e_final", "L4", "edit", "成片导出 V3", "落版留白 · 20s",
        2235, 470, 236, 168, badge="交付", template="智能剪辑")
    link("v1a", "e_v1")
    link("v1b", "e_v1")
    link("v2a", "e_v2")
    link("v2b", "e_v2")
    link("v3a", "e_final")
    link("v3b", "e_final")

    # ---------- L5 配乐（2） ----------
    add("m_bgm", "L5", "audio", "配乐 · 30s 器乐", "BPM 112 · 小调 + sus2",
        2235, 700, 236, 168, badge="30s", template="配乐结构")
    add("m_sync", "L5", "audio", "音画对齐 · 2.3s", "冲击点对齐第一个剪辑点",
        2235, 900, 236, 168, badge="对齐", template="音画对齐")
    for e in ("e_v1", "e_v2", "e_final"):
        link("m_bgm", e, "audio")
        link("m_sync", e, "audio")

    return {
        "meta": {"name": "键盘 TVC｜10 镜场景复现", "tag": "测试版",
                 "aspect": "16:9 (Widescreen)", "megapixels": 0.4,
                 "note": "L2/L3 走真实 ComfyUI 流程，L4/L5 为时间线占位",
                 "updated": time.time()},
        "layers": LAYERS,
        "nodes": nodes,
        "links": links,
    }


class CanvasStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.data = None
        self.root = None
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.load()

    # ---------- 多画布 ----------
    def _wrap(self, canvas):
        return {"version": 2, "active": canvas["id"], "canvases": [canvas]}

    def load(self):
        if os.path.exists(self.path):
            try:
                with open(self.path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("canvases"):
                    self.root = data
                    self._bind()
                    return
                if isinstance(data, dict) and data.get("nodes"):
                    # 老的单画布文件：包成第一个画布
                    cid = data.get("id") or "c_main"
                    data["id"] = cid
                    data.setdefault("name", (data.get("meta") or {}).get("name") or "主画布")
                    self.root = self._wrap(data)
                    self._bind()
                    self.save()
                    return
            except Exception:                    # noqa: BLE001
                pass
        canvas = default_graph()
        canvas["id"] = "c_main"
        canvas["name"] = canvas["meta"]["name"]
        canvas["imported"] = []
        self.root = self._wrap(canvas)
        self._bind()
        self.save()

    def _bind(self):
        cid = self.root.get("active")
        c = next((x for x in self.root["canvases"] if x.get("id") == cid), None)
        if c is None:
            c = self.root["canvases"][0]
            self.root["active"] = c["id"]
        c.setdefault("layers", LAYERS)
        c.setdefault("imported", [])
        c.setdefault("meta", {"name": c.get("name") or "画布", "tag": "测试版",
                              "aspect": "16:9 (Widescreen)", "megapixels": 0.4,
                              "note": "", "updated": time.time()})
        self.data = c

    def list_canvases(self):
        out = []
        for c in self.root["canvases"]:
            out.append({"id": c["id"], "name": c.get("name") or c["id"],
                        "nodes": len(c.get("nodes") or []),
                        "imported": len(c.get("imported") or []),
                        "active": c["id"] == self.root.get("active")})
        return out

    def active_id(self):
        return self.root.get("active")

    def new_canvas(self, name=None):
        cid = "c%d" % int(time.time() * 1000 % 1e9)
        canvas = {"id": cid, "name": (name or "新画布").strip() or "新画布",
                  "layers": LAYERS, "imported": [],
                  "meta": {"name": name or "新画布", "tag": "自定义", "aspect": CANVAS_DEFAULT_ASPECT,
                           "megapixels": 0.4, "note": "空白画布：加工作流或自己搭节点",
                           "updated": time.time()},
                  "nodes": [], "links": []}
        with self.lock:
            self.root["canvases"].append(canvas)
            self.root["active"] = cid
        self._bind()
        self.save()
        return canvas

    def switch(self, cid):
        if not any(c["id"] == cid for c in self.root["canvases"]):
            return None
        with self.lock:
            self.root["active"] = cid
        self._bind()
        self.save()
        return self.data

    def rename(self, cid, name):
        for c in self.root["canvases"]:
            if c["id"] == cid:
                c["name"] = name
                c.setdefault("meta", {})["name"] = name
                self.save()
                return c
        return None

    def delete(self, cid):
        if len(self.root["canvases"]) <= 1:
            return False
        keep = [c for c in self.root["canvases"] if c["id"] != cid]
        if len(keep) == len(self.root["canvases"]):
            return False
        self.root["canvases"] = keep
        if self.root.get("active") == cid:
            self.root["active"] = keep[0]["id"]
        self._bind()
        self.save()
        return True

    def save(self):
        tmp = self.path + ".tmp"
        with self.lock:
            self.data["meta"]["updated"] = time.time()
            if not self.root:
                return
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.root, f, ensure_ascii=False, indent=1)
            os.replace(tmp, self.path)

    def get(self):
        return self.data

    def node(self, nid):
        return next((n for n in self.data["nodes"] if n["id"] == nid), None)

    def reset(self):
        cid = self.data.get("id")
        name = self.data.get("name")
        canvas = default_graph()
        canvas["id"] = cid
        canvas["name"] = name
        canvas["imported"] = []
        idx = next((i for i, c in enumerate(self.root["canvases"]) if c["id"] == cid), None)
        if idx is None:
            self.root["canvases"].append(canvas)
        else:
            self.root["canvases"][idx] = canvas
        self._bind()
        self.save()
        return self.data

    def patch(self, nid, fields):
        n = self.node(nid)
        if not n:
            return None
        for k, v in (fields or {}).items():
            if k in ("id", "layer", "kind"):
                continue
            n[k] = v
        self.save()
        return n

    def add_nodes(self, nodes, links=None):
        self.data["nodes"].extend(nodes)
        if links:
            self.data["links"].extend(links)
        self.save()
        return nodes

    def remove_node(self, nid):
        self.data["nodes"] = [n for n in self.data["nodes"] if n["id"] != nid]
        self.data["links"] = [l for l in self.data["links"]
                              if l.get("from") != nid and l.get("to") != nid]
        self.save()