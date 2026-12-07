#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ComfyUI 本地 Web UI 服务 v2
------------------------------------------------
新增：
  · 多工作流切换 —— 自动同步 ComfyUI 工作流库，自动探测每个工作流的
    提示词节点 / 参考图节点 / 尺寸节点 / 采样器，前端按能力启用对应控件
  · 批量提交 —— 一次贴 N 条提示词，逐条入队

启动：python server.py --port 8787 --open
"""

import argparse
import base64
import collections
import copy
import csv
import hashlib
import http.client
import io
import json
import math
import mimetypes
import os
import re
import secrets
import shutil
import socket
import sys
import tempfile
import textwrap
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from comfy_gen import Comfy, ComfyError, convert_ui_to_api  # noqa: E402
from canvas_store import CanvasStore  # noqa: E402

def _load_config():
    """读取本机配置：config.local.json（不进仓库）> 环境变量 > 空。

    仓库里不带任何真实凭据，部署到别处只改配置即可。
    """
    path = os.environ.get("CW_CONFIG") or os.path.join(HERE, "config.local.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:                        # noqa: BLE001
        return {}


_CFG = _load_config()

DEFAULTS = {
    "server": (os.environ.get("COMFY_SERVER") or _CFG.get("server")
               or "http://127.0.0.1:8188"),
    "user": os.environ.get("COMFY_USER") or _CFG.get("user") or "",
    "password": os.environ.get("COMFY_PASS") or _CFG.get("password") or "",
    "workflow_dir": (os.environ.get("COMFY_WF_DIR") or _CFG.get("workflow_dir")
                     or os.path.join(ROOT, "comfy_wf")),
    "port": int(os.environ.get("PORT") or _CFG.get("port") or 8787),
    "host": os.environ.get("CW_HOST") or _CFG.get("host") or "0.0.0.0",
    "default_workflow": _CFG.get("default_workflow") or "KOOK-Minimax-H3-image-尘星.json",
    "cors": os.environ.get("CW_CORS") or _CFG.get("cors") or "",
    # 只加载 ComfyUI 里打了书签（收藏）的工作流；设 false 则加载全部
    "only_favorites": (os.environ.get("CW_ONLY_FAVORITES") or "").lower()
                      not in ("0", "false", "no")
                      if (os.environ.get("CW_ONLY_FAVORITES") or "").strip()
                      else bool(_CFG.get("only_favorites", True)),
    # 书签之外仍要加载的工作流（没打星标但常用，比如首尾帧）
    "extra_workflows": [str(x) for x in (_CFG.get("extra_workflows") or []) if str(x).strip()],
    # 视频模式默认备选（按这个顺序排在前面）
    "video_workflows": [str(x) for x in (_CFG.get("video_workflows") or []) if str(x).strip()]
                       or ["minimax h3 图生视频.json", "MINIMax H3 文生视频.json",
                           "minimax H3 首尾帧.json"],
    # 视频时长（秒）：MiniMax H3 这档模型给的可选档位，min/max 用于校验
    "video_duration": (lambda d: {
        "min": float(d.get("min", 5)), "max": float(d.get("max", 15)),
        "step": float(d.get("step", 1)),
        "default": float(d.get("default", 5)),
        "presets": [float(x) for x in (d.get("presets") or [5, 10, 15])],
    })(_CFG.get("video_duration") or {}),
    # 节点替换：某些节点在本机跑不起来（比如 sageattention 版本不够）时换成语义等价、不依赖它的节点
    # 配成 {} 可以关掉
    "node_swaps": ({str(k): str(v) for k, v in _CFG["node_swaps"].items() if v}
                   if isinstance(_CFG.get("node_swaps"), dict)
                   else {"MiniMaxH3MemoryEfficientSageAttentionPatch": "MiniMaxLowVRAMAttention"}),
    # 每次同步都以 ComfyUI 上保存的工作流为准（在 ComfyUI 里改完节点，这边自动跟着更新）
    "sync_from_comfy": bool(_CFG.get("sync_from_comfy", True)),
    # 资产库历史卡片自动清理：只删工作台 records.json 里的记录，
    # 不动收藏夹快照，也绝不删除 ComfyUI 上的原文件。
    # 范围：今天之前的卡片全部清掉，只保留今天生成的和收藏的。
    "library_max_items": int(os.environ.get("CW_LIBRARY_MAX_ITEMS",
                                           _CFG.get("library_max_items", 0)) or 0),
    "library_cleanup_hours": float(os.environ.get("CW_LIBRARY_CLEANUP_HOURS")
                                   or _CFG.get("library_cleanup_hours") or 168),
    "library_cleanup_enabled": (
        (os.environ.get("CW_LIBRARY_CLEANUP") or "").lower() not in ("0", "false", "no")
        if (os.environ.get("CW_LIBRARY_CLEANUP") or "").strip()
        else bool(_CFG.get("library_cleanup_enabled", True)
                  if "library_cleanup_enabled" in _CFG else True)),
}

DATA_DIR = os.path.join(HERE, "data")
RECORDS = os.path.join(DATA_DIR, "records.json")
FAVORITES = os.path.join(DATA_DIR, "favorites.json")
CLEANUP_STATE = os.path.join(DATA_DIR, "library_cleanup.json")
BACKUP_DIR = os.path.join(DATA_DIR, "backups")
THUMB_DIR = os.path.join(DATA_DIR, "thumbs")
UPDATES_FILE = os.path.join(DATA_DIR, "updates.json")
UPDATE_FILES_DIR = os.path.join(DATA_DIR, "updates")
os.makedirs(THUMB_DIR, exist_ok=True)
os.makedirs(BACKUP_DIR, exist_ok=True)
os.makedirs(UPDATE_FILES_DIR, exist_ok=True)
os.makedirs(DATA_DIR, exist_ok=True)
os.makedirs(DEFAULTS["workflow_dir"], exist_ok=True)

RATIOS = ["1:1 (Square)", "3:2 (Photo)", "3:4 (Portrait Standard)",
          "4:3 (Standard)", "9:16 (Portrait Widescreen)", "16:9 (Widescreen)",
          "21:9 (Ultrawide)"]

SAMPLERS = {"KSampler", "KSamplerAdvanced", "SamplerCustom", "SamplerCustomAdvanced"}
TEXT_KEYS = ("text", "value", "prompt", "string", "text_prompt", "positive_prompt")
SIZE_FIRST = ("ResolutionSelector",)
# 承载「视频时长（秒）」的值节点
DURATION_SOURCES = ("PrimitiveFloat", "PrimitiveInt", "PrimitiveNumber", "Float", "INTConstant")

_lock = threading.Lock()
_cleanup_lock = threading.Lock()

# ============================ 首页公告 ============================
NOTICE_FILE = os.path.join(DATA_DIR, "notice.json")
NOTICE_DEFAULT_TEXT = ("1. 视频生成建议在 1080p 的 1MP 像素点加载（耗时预计 16 分钟）\n"
                       "2. 图片和视频尽量不要同时运行")


def load_notice():
    try:
        with open(NOTICE_FILE, "r", encoding="utf-8") as f:
            d = json.load(f) or {}
    except Exception:                            # noqa: BLE001
        d = {}
    txt = d.get("text")
    if not isinstance(txt, str) or not txt.strip():
        txt = NOTICE_DEFAULT_TEXT
    return {"text": txt, "updated": int(d.get("updated") or 0), "by": d.get("by") or ""}


def save_notice(text, by=""):
    d = {"text": (text or "").strip() or NOTICE_DEFAULT_TEXT,
         "updated": int(time.time()), "by": by or ""}
    with open(NOTICE_FILE, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False)
    return d


# ============================ 工作流注册表 ============================
class Registry:
    """同步工作流库 + 转 API 格式 + 探测能力"""

    def __init__(self, client):
        self.client = client
        self.oi = None
        self.names = []
        self.files = {}
        self.base = {}          # name -> api prompt
        self.caps = {}          # name -> caps dict
        self.errors = {}        # name -> error text
        self._lock = threading.Lock()

    # ---------- 同步 ----------
    def favorites(self):
        """ComfyUI 工作流侧栏的书签（星标）：userdata/workflows/.index.json"""
        try:
            enc = urllib.parse.quote("workflows/.index.json", safe="")
            data = self.client.get("/api/userdata/" + enc)
            obj = data if isinstance(data, dict) else json.loads(data or "{}")
            fav = obj.get("favorites") or []
        except Exception:                        # noqa: BLE001
            return None
        names = []
        for f in fav:
            f = str(f)
            if f.startswith("workflows/"):
                f = f[len("workflows/"):]
            if f.lower().endswith(".json"):
                names.append(f)
        return names

    def sync(self):
        """同步工作流；ComfyUI 卡住时用短超时快速失败，别把启动拖死"""
        old = getattr(self.client, "timeout", 180)
        self.client.timeout = min(old, 12)
        try:
            return self._sync_inner()
        finally:
            self.client.timeout = old

    def _sync_inner(self):
        data = self.client.get("/api/userdata?dir=workflows")
        rows = data if isinstance(data, list) else json.loads(data or "[]")
        self.files = {}          # 每次同步都从零开始，避免切书签后残留旧条目
        # 只加载 ComfyUI 里打了书签（收藏）的工作流；没有书签就回落到全部
        if DEFAULTS.get("only_favorites", True):
            fav = self.favorites()
            extra = [n for n in (DEFAULTS.get("extra_workflows") or []) if n in rows and n not in (fav or [])]
            if fav or extra:
                wanted = set(fav or []) | set(extra)
                picked = [n for n in rows if n in wanted]
                if picked:
                    rows = picked
                    note = f"· 只加载书签工作流：{len(picked)} 个（共 {len(fav or [])} 个书签"
                    note += f" + {len(extra)} 个额外流程）" if extra else "）"
                    print(note)
                else:
                    print("· 书签里的工作流在 ComfyUI 上找不到，回落到全部")
            else:
                print("· 没有读到 ComfyUI 的工作流书签，回落到全部")
        wdir = DEFAULTS["workflow_dir"]
        for name in rows:
            path = os.path.join(wdir, name)
            remote = None
            # 默认以 ComfyUI 上的最新存档为准（在 ComfyUI 里改完节点，这边同步就跟着更新）
            if DEFAULTS.get("sync_from_comfy", True):
                try:
                    # ComfyUI 的 userdata 接口要把整个相对路径（含 /）一起编码
                    enc = urllib.parse.quote("workflows/" + name, safe="")
                    blob = self.client.get("/api/userdata/" + enc)
                    remote = (blob if isinstance(blob, bytes)
                              else json.dumps(blob, ensure_ascii=False).encode("utf-8"))
                except Exception as e:             # noqa: BLE001
                    self.errors[name] = f"{type(e).__name__}: {e}"
                    print(f"! 工作流下载失败 {name}: {e}")
            if remote is None:
                need = not os.path.exists(path) or os.path.getsize(path) < 400
                if need:
                    print(f"! {name} 本地没有可用副本，且没从 ComfyUI 拉到")
                    continue
            else:
                old = None
                if os.path.exists(path):
                    try:
                        with open(path, "rb") as f:
                            old = f.read()
                    except Exception:               # noqa: BLE001
                        old = None
                if old != remote:
                    with open(path, "wb") as f:
                        f.write(remote)
                    with self._lock:
                        self.base.pop(name, None)
                        self.caps.pop(name, None)
                        self.errors.pop(name, None)
                    print(f"· 已按 ComfyUI 上的版本更新 {name}（{len(remote)} 字节）")
            self.files[name] = path
        self.names = sorted(self.files, key=lambda s: s)
        if self.names and DEFAULTS.get("default_workflow") not in self.names:
            ok_names = [n for n in self.names if self.caps_of(n).get("ok")] or self.names
            DEFAULTS["default_workflow"] = ok_names[0]
            print(f"· 默认工作流改到书签里的 {ok_names[0]}")
        return self.names

    def ensure_oi(self):
        if self.oi is None:
            self.oi = self.client.object_info()

    # ---------- 转换 ----------
    def base_prompt(self, name):
        with self._lock:
            if name in self.base:
                return copy.deepcopy(self.base[name])
        path = self.files.get(name)
        if not path:
            raise KeyError(f"未知工作流 {name}")
        self.ensure_oi()
        with open(path, "r", encoding="utf-8-sig") as f:
            wf = json.load(f)
        api = convert_ui_to_api(wf, self.oi) if "nodes" in wf else {
            k: v for k, v in wf.items() if isinstance(v, dict) and "class_type" in v
        }
        # 有些工作流是「整张图被旁路着」保存的（所有节点 mode=4），转出来是空的。
        # 这种情况把旁路当作启用再转一遍，否则会误判成「文生图 0 槽」。
        if "nodes" in wf and not _has_output(api):
            wf2 = copy.deepcopy(wf)
            for nd in wf2.get("nodes") or []:
                if nd.get("mode") in (2, 4):
                    nd["mode"] = 0
            try:
                api2 = convert_ui_to_api(wf2, self.oi)
            except Exception as e:                   # noqa: BLE001
                raise ValueError(f"工作流整张被旁路，恢复后仍无法转换：{type(e).__name__}: {e}")
            if _has_output(api2):
                print(f"· {name} 的节点都被旁路了，已按原节点恢复（{len(api2)} 节点）")
            api = api2
        _fix_value_links(api, wf)
        _swap_node_types(api, DEFAULTS.get("node_swaps") or {}, self.oi)
        with self._lock:
            self.base[name] = api
        return copy.deepcopy(api)

    # ---------- 能力探测 ----------
    def caps_of(self, name):
        with self._lock:
            if name in self.caps:
                return self.caps[name]
            if name in self.errors:
                return {"ok": False, "error": self.errors[name]}
        try:
            api = self.base_prompt(name)
            ui_extra = []
            path = self.files.get(name)
            if path:
                with open(path, "r", encoding="utf-8-sig") as f:
                    wf = json.load(f)
                for nd in (wf.get("nodes") or []):
                    for inp in (nd.get("inputs") or []):
                        key = str(inp.get("name") or "")
                        m = re.fullmatch(r"images\.image_(\d+)", key)
                        if m and int(m.group(1)) >= 1 and inp.get("link") is None:
                            ui_extra.append((str(nd.get("id")), key))
            caps = probe(api, ui_extra)
            caps["ok"] = True
        except Exception as e:                       # noqa: BLE001
            caps = {"ok": False, "error": f"{type(e).__name__}: {e}"}
            with self._lock:
                self.errors[name] = caps["error"]
            return caps
        with self._lock:
            self.caps[name] = caps
        return caps

    def warm(self):
        """后台预热：把所有工作流都转一遍、探一遍"""
        def run():
            for n in self.names:
                try:
                    self.caps_of(n)
                except Exception:                    # noqa: BLE001
                    pass
            print(f"· 工作流预热完成（{len(self.caps)} 可用 / {len(self.errors)} 异常）")
        threading.Thread(target=run, daemon=True).start()

    def summary(self):
        out = []
        for n in self.names:
            c = self.caps_of(n)
            out.append({
                "name": n,
                "label": n.replace(".json", ""),
                "ok": c.get("ok", False),
                "error": c.get("error"),
                "kind": c.get("kind", "?"),
                "has_prompt": bool(c.get("prompt")),
                "can_image": bool(c.get("images")),
                "image_slots": c.get("image_capacity") or len(c.get("images") or []),
                "image_titles": c.get("image_titles") or [],
                "video": (c.get("kind") == "视频"),
                "size_mode": c.get("size_mode", "none"),
                "can_seed": bool(c.get("sampler")),
                "can_lora": bool(c.get("loras")),
                "can_duration": bool(c.get("duration")),
                "duration_default": (c.get("duration") or {}).get("value"),
            })
        return out


def _trace_text(nodes, ref, depth=0, seen=None):
    """从某条连线一路向上找「文本控件」节点"""
    if not isinstance(ref, list) or depth > 5:
        return None
    seen = seen or set()
    nid = str(ref[0])
    if nid in seen or nid not in nodes:
        return None
    seen.add(nid)
    node = nodes[nid]
    inputs = node.get("inputs") or {}
    for k, v in inputs.items():
        if isinstance(v, str) and k in TEXT_KEYS and v.strip():
            return (nid, k)
    # 先走条件/文本类输入，再兜底其它
    keys = [k for k in inputs if k in ("conditioning", "positive", "text", "string", "clip", "value")]
    keys += [k for k in inputs if k not in keys]
    for k in keys:
        got = _trace_text(nodes, inputs.get(k), depth + 1, seen)
        if got:
            return got
    return None


def _first_text_node(nodes):
    for nid, n in nodes.items():
        for k, v in (n.get("inputs") or {}).items():
            if isinstance(v, str) and k in TEXT_KEYS and v.strip():
                return (nid, k)
    # 空的也算（文生图模板常见空提示词）
    for nid, n in nodes.items():
        for k in (n.get("inputs") or {}):
            if k in TEXT_KEYS:
                return (nid, k)
    return None


OUTPUT_TYPES = ("SaveImage", "PreviewImage", "SaveVideo", "PreviewVideo",
                "VHS_VideoCombine", "SaveAnimatedWEBP", "SaveAnimatedPNG")


def _has_output(p):
    """有没有真正的输出节点（用来判断这张图是不是被整张旁路了）"""
    return any((n or {}).get("class_type") in OUTPUT_TYPES for n in p.values())


def _fix_value_links(api, wf):
    """把「连线指向纯前端值节点（rgthree Seed / PrimitiveFloat 等）」的输入改回字面量。

    这类节点不会被转进 API prompt，留着连线 ComfyUI 会报 KeyError。
    """
    if "nodes" not in wf:
        return api
    values = {}
    for nd in wf.get("nodes") or []:
        nid = str(nd.get("id"))
        if nid in api:
            continue
        wv = nd.get("widgets_values")
        val = None
        if isinstance(wv, list) and wv:
            val = wv[0]
        elif isinstance(wv, dict):
            for k in ("value", "seed", "number", "int", "float"):
                if k in wv:
                    val = wv[k]
                    break
        if isinstance(val, (int, float, str)) and not isinstance(val, bool):
            values[nid] = val
    for n in api.values():
        ins = n.get("inputs") or {}
        for k, v in list(ins.items()):
            if not (isinstance(v, list) and len(v) == 2):
                continue
            src = str(v[0])
            if src in values:
                ins[k] = values[src]
            elif src not in api:
                del ins[k]
    return api


def _swap_node_types(api, mapping, oi=None):
    """按配置把某类节点换成另一类（例如 Sage Attention Patch -> Low VRAM Attention）。

    mapping: {"原 class_type": "新 class_type"}；新节点必填但 prompt 里没有的参数，用 object_info 的默认值补上。
    """
    if not mapping:
        return api
    changed = []
    for nid, n in api.items():
        old = n.get("class_type")
        if old not in mapping:
            continue
        new = mapping[old]
        if not new or new == old:
            continue
        if oi is not None and new not in oi:
            print(f"· 节点替换跳过：服务端没有 {new}")
            continue
        n["class_type"] = new
        if oi is not None:
            req = ((oi.get(new) or {}).get("input") or {}).get("required") or {}
            for k, spec in req.items():
                if k in (n.get("inputs") or {}):
                    continue
                if isinstance(spec, list) and len(spec) > 1 and isinstance(spec[1], dict) \
                        and "default" in spec[1]:
                    n.setdefault("inputs", {})[k] = spec[1]["default"]
        changed.append((nid, old, new))
    for nid, old, new in changed:
        print(f"· 节点 #{nid} 已替换：{old} → {new}")
    return api


def probe(p, ui_extra=None):
    """从 API 格式 prompt 里探测可操作的节点"""
    nodes = p
    caps = {"nodes": len(nodes), "images": [], "loras": [], "size_mode": "none"}

    # 采样器 + 正向提示词
    sampler = next((nid for nid, n in nodes.items()
                    if n["class_type"] in SAMPLERS), None)
    caps["sampler"] = sampler
    prompt_target = None
    if sampler:
        prompt_target = _trace_text(nodes, nodes[sampler]["inputs"].get("positive"))
        if not prompt_target:
            prompt_target = _trace_text(nodes, nodes[sampler]["inputs"].get("conditioning"))
    if not prompt_target:
        prompt_target = _first_text_node(nodes)
    caps["prompt"] = prompt_target

    # 参考图位（按节点 id 排序，保证「首帧」排在「尾帧」前）
    img_nodes = [(nid, n) for nid, n in nodes.items()
                 if n["class_type"] in ("LoadImage", "LoadImageMask")]
    img_nodes.sort(key=lambda kv: (0, int(kv[0])) if str(kv[0]).isdigit() else (1, str(kv[0])))
    caps["images"] = [(nid, "image") for nid, _ in img_nodes]
    caps["image_titles"] = [((n.get("_meta") or {}).get("title") or n["class_type"])
                            for _, n in img_nodes]
    caps["image_list"] = [(nid, n["class_type"]) for nid, n in img_nodes]

    # MiniMaxH3ImageConditioning 这类节点预留了 images.image_1..image_4，但底图只接了
    # image_0。把这些空着的图像输入也当作可用参考图位，后面用额外的 LoadImage 接进去，
    # 否则多出来的图只会生成孤立节点，不会进入模型。
    # 注意：这些空输入在 API 格式里往往被省略，所以优先使用 UI 工作流里读到的空输入。
    extra_slots = list(ui_extra or [])
    if not extra_slots:
        for nid, n in nodes.items():
            for key, val in (n.get("inputs") or {}).items():
                m = re.fullmatch(r"images\.image_(\d+)", str(key))
                if m and int(m.group(1)) >= 1 and val is None:
                    extra_slots.append((str(nid), key))
    # 只保留 prompt 里真实存在的节点、且该输入为空；去掉重复
    valid_slots = []
    for nid, key in extra_slots:
        node = nodes.get(str(nid))
        if not node:
            continue
        val = (node.get("inputs") or {}).get(key, None)
        if val is None and (str(nid), key) not in valid_slots:
            valid_slots.append((str(nid), key))
    caps["image_extra_slots"] = valid_slots
    caps["image_capacity"] = len(caps["images"]) + len(valid_slots)
    caps["image_titles"] += [f"参考图 {len(caps['images']) + i + 1}"
                             for i in range(len(valid_slots))]

    # 尺寸
    for nid, n in nodes.items():
        if n["class_type"] in SIZE_FIRST:
            caps["size_mode"] = "resolution"
            caps["size_node"] = nid
            break
    if caps["size_mode"] == "none":
        for nid, n in nodes.items():
            ins = n.get("inputs") or {}
            if "width" in ins and "height" in ins and not isinstance(ins["width"], list):
                caps["size_mode"] = "wh"
                caps["size_node"] = nid
                break

    # LoRA / 输出节点 / 视频批处理
    for nid, n in nodes.items():
        if n["class_type"] in ("LoraLoaderModelOnly", "LoraLoader"):
            caps["loras"].append(nid)

    # 时长（秒）：视频流程里通常是 PrimitiveFloat(秒) -> ComfyMathExpression -> length
    consumers = {}
    for nid, n in nodes.items():
        for k, v in (n.get("inputs") or {}).items():
            if isinstance(v, list) and len(v) == 2:
                consumers.setdefault(str(v[0]), []).append((nid, k))
    caps["duration"] = None
    for nid, n in nodes.items():
        if n["class_type"] not in DURATION_SOURCES:
            continue
        hit = None
        for cid, ck in consumers.get(nid, []):
            if ck in ("length", "duration", "seconds", "num_frames", "frames"):
                hit = (cid, ck)
                break
            if nodes[cid]["class_type"] == "ComfyMathExpression":
                for gid, gk in consumers.get(cid, []):
                    if gk in ("length", "duration", "seconds", "num_frames", "frames"):
                        hit = (gid, gk)
                        break
                if not hit:
                    hit = (nid, "value")          # 仍然通过这个值节点生效
                break
        if hit:
            title = ((n.get("_meta") or {}).get("title") or "")
            caps["duration"] = {"node": nid,
                                "value": n["inputs"].get("value"),
                                "target": hit[0], "key": hit[1], "title": title}
            break

    classes = {n["class_type"] for n in nodes.values()}
    if any("Video" in c or c.startswith("VHS_") for c in classes):
        caps["kind"] = "视频"
    elif any(c in ("BiRefNet", "ImageRemoveBackground", "RemoveBackground") or "Matting" in c
             or "Cutout" in c for c in classes):
        caps["kind"] = "抠图"
    elif any("Upscale" in c or "FlashVSR" in c for c in classes):
        caps["kind"] = "放大"
    elif caps["images"]:
        caps["kind"] = "图生图"
    else:
        caps["kind"] = "文生图"
    return caps


def apply_params(prompt, caps, *, text=None, image=None, images=None, aspect=None, megapixels=None,
                 width=None, height=None, seed=None, lora=None, prefix="comfy_ui", duration=None):
    """按能力把参数写进 API prompt"""
    touched = []

    if text is not None and caps.get("prompt"):
        nid, key = caps["prompt"]
        prompt[nid]["inputs"][key] = text
        touched.append("prompt")

    # 参考图：优先用 images 列表（最多填满工作流里所有 LoadImage 位），兼容旧的单图 image
    names = [x for x in (images or []) if x] or ([image] if image else [])
    slots = caps.get("images") or []
    extra_slots = caps.get("image_extra_slots") or []
    bound = 0
    for (nid, key), name in zip(slots, names):
        prompt[nid]["inputs"][key] = name
        bound += 1

    # 图比 LoadImage 位多：优先接到模型节点预留的 images.image_1..4 上；
    # 没有预留输入时，才退化为挂独立「加载图像」节点（需用户自行在 ComfyUI 连线）。
    numeric_ids = [int(k) for k in prompt if str(k).isdigit()]
    next_id = (max(numeric_ids) + 1) if numeric_ids else 1
    extra_names = names[len(slots):len(slots) + len(extra_slots)]
    for idx, ((nid, key), name) in enumerate(zip(extra_slots, extra_names), 1):
        while str(next_id) in prompt:
            next_id += 1
        load_id = str(next_id)
        next_id += 1
        prompt[load_id] = {"class_type": "LoadImage",
                           "inputs": {"image": name, "upload": "image"},
                           "_meta": {"title": f"参考图 {len(slots) + idx}"}}
        prompt[nid]["inputs"][key] = [load_id, 0]
        bound += 1

    # 仍多出来的图：挂成独立节点，确保文件被送进 prompt（是否参与计算取决于连线）。
    remaining = names[len(slots) + len(extra_slots):]
    for i, name in enumerate(remaining, 1):
        while str(next_id) in prompt:
            next_id += 1
        load_id = str(next_id)
        next_id += 1
        prompt[load_id] = {"class_type": "LoadImage",
                           "inputs": {"image": name, "upload": "image"},
                           "_meta": {"title": f"参考图 额外 {i}"}}
        bound += 1
    if names:
        touched.append("image")

    if caps.get("size_mode") == "resolution":
        n = prompt[caps["size_node"]]["inputs"]
        if aspect:
            n["aspect_ratio"] = aspect
        if megapixels:
            n["megapixels"] = float(megapixels)
        n.setdefault("multiple", 32)
        touched.append("size")
    elif caps.get("size_mode") == "wh":
        n = prompt[caps["size_node"]]["inputs"]
        if width and height:
            n["width"], n["height"] = int(width), int(height)
            touched.append("size")
        elif aspect and megapixels:
            w, h = ratio_to_size(aspect, float(megapixels))
            n["width"], n["height"] = w, h
            touched.append("size")

    # 种子：留空 / -1 都按 ComfyUI 的「随机」语义处理（API 里 -1 不合法，必须换成正整数）
    try:
        seed = int(seed) if seed is not None and str(seed).strip() != "" else None
    except (TypeError, ValueError):
        seed = None
    seed_rnd = secrets.randbelow(2 ** 31 - 1)
    eff_seed = seed_rnd if (seed is None or seed < 0) else seed

    if caps.get("sampler"):
        ins = prompt[caps["sampler"]]["inputs"]
        for k in ("seed", "noise_seed"):
            if k in ins and not isinstance(ins[k], list):
                ins[k] = int(eff_seed)
                if "seed" not in touched:
                    touched.append("seed")
                break

    # 其余带 seed/noise_seed 的节点（如 RandomNoise）：指定了种子就统一写同一个，
    # 随机模式则把残留的负数洗成同一颗随机种子
    for nid, n in prompt.items():
        ins = n.get("inputs") or {}
        for k in ("seed", "noise_seed"):
            v = ins.get(k)
            if isinstance(v, list) or not isinstance(v, int) or isinstance(v, bool):
                continue
            if seed is not None and seed >= 0:
                ins[k] = int(seed)
            elif v < 0:
                ins[k] = int(seed_rnd)
            if "seed" not in touched:
                touched.append("seed")

    # 视频时长（秒）：写值节点，ComfyMathExpression 会把它换算成帧数
    if duration is not None and caps.get("duration"):
        d = caps["duration"]
        cfg = DEFAULTS.get("video_duration") or {}
        sec = float(duration)
        sec = max(float(cfg.get("min", 1)), min(float(cfg.get("max", 60)), sec))
        node = prompt.get(d["node"])
        if node is not None:
            node["inputs"]["value"] = sec
            touched.append("duration")

    if lora is not None and caps.get("loras"):
        for nid in caps["loras"]:
            prompt[nid]["inputs"]["strength_model"] = float(lora)
        touched.append("lora")

    for nid, n in prompt.items():
        if n["class_type"] in ("SaveImage", "SaveVideo", "VHS_VideoCombine"):
            if "filename_prefix" in n["inputs"] and not isinstance(n["inputs"]["filename_prefix"], list):
                n["inputs"]["filename_prefix"] = prefix
    return touched


def ratio_to_size(aspect, mp):
    ar = {"1:1 (Square)": 1.0, "4:3 (Standard)": 4 / 3, "3:2 (Photo)": 3 / 2,
          "16:9 (Widescreen)": 16 / 9, "3:4 (Portrait Standard)": 3 / 4,
          "2:3 (Portrait Photo)": 2 / 3, "9:16 (Portrait Widescreen)": 9 / 16,
          "21:9 (Ultrawide)": 21 / 9}
    r = ar.get(aspect, 16 / 9)
    w = (mp * 1e6 * r) ** 0.5
    h = w / r
    step = 32
    # 与前端一致：宽向上取到 32 的整数倍，高取最近的 32 倍数
    w32 = max(step, math.ceil(w / step) * step)
    h32 = max(step, round(h / step) * step)
    return w32, h32


# ============================ 数据存储 ============================
class Store:
    def __init__(self):
        self.items = []
        self.jobs = {}
        self.load()

    def load(self):
        if os.path.exists(RECORDS):
            try:
                with open(RECORDS, "r", encoding="utf-8") as f:
                    self.items = json.load(f)
            except Exception:                    # noqa: BLE001
                self.items = []

    def save(self):
        tmp = RECORDS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.items, f, ensure_ascii=False, indent=2)
        os.replace(tmp, RECORDS)

    def add(self, item):
        with _lock:
            self.items.insert(0, item)
            self.save()

    def update(self, prompt_id, **kw):
        with _lock:
            for it in self.items:
                if it.get("prompt_id") == prompt_id:
                    it.update(kw)
                    break
            self.save()

    def drop(self, prompt_id):
        with _lock:
            self.items = [i for i in self.items if i.get("prompt_id") != prompt_id]
            self.save()


MAX_UPDATE_BYTES = 300 * 1024 * 1024        # 更新附件单个上限 300MB
UPDATE_IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".avif"}
UPDATE_VID_EXT = {".mp4", ".webm", ".mov", ".m4v", ".mkv", ".avi"}
UPDATE_DOC_EXT = {".pdf", ".txt", ".md", ".markdown", ".csv", ".tsv", ".json",
                  ".xlsx", ".xls", ".docx", ".doc", ".pptx", ".ppt", ".zip",
                  ".rar", ".7z", ".log", ".srt", ".yaml", ".yml"}
UPDATE_FILE_EXT = UPDATE_IMG_EXT | UPDATE_VID_EXT | UPDATE_DOC_EXT
UPDATE_TAGS = ("新增", "优化", "修复", "调整", "文档")
PRESETS_FILE = os.path.join(DATA_DIR, "presets.json")
PRESET_MEDIA = ("image", "video", "both")

PRESET_DEFAULTS = [
    {"id": "ps_off_negative", "name": "AI漫剧通用负面提示词", "media": "both",
     "content": "负面提示词：低分辨率，模糊，画质低劣，人体结构畸形，手指残缺多余，五官扭曲，面部漂移换脸，水印，文字，logo，二维码，过曝，噪点，色情擦边，流血，灵异虚影，明星肖像，塑料建模脸。"},
    {"id": "ps_off_white_model", "name": "白模素材参考提示词", "media": "both",
     "content": "Low Poly 三维白模场景视频/图像的画面仅作为机位角度、构图、空间布局，以及环境元素之间相对位置/比例关系的参考——不作为角色身体比例的参考依据。角色按与视频生成风格适配的人体比例重建后，需要在目标场景中重新设定服装、道具与装饰。"},
    {"id": "ps_off_clean", "name": "AI生图降噪去脏", "media": "image",
     "content": "整体画面必须干净，呈现真实自然的光影效果和纹理细节。不要细碎噪点，不要胶片颗粒，不要高频纹理，不要脏污颗粒，不要密集小装饰；无噪点、颗粒、伪影、高频细节、脏纹理、过度锐化、斑驳、混乱细节。"},
    {"id": "ps_off_tone", "name": "影调参考", "media": "both",
     "content": "完全仅参考【参考图】的调色、配色与光影色彩风格，绝对禁止参考【参考图】中的任何人物、场景、构图、物体，只提取其色彩氛围。全片贯穿与【参考图】一致的影调。"},
    {"id": "ps_off_physics", "name": "真实物理运动", "media": "video",
     "content": "人物动作符合重力和惯性，节奏为正常实时速度，不要慢动作；头发、衣摆、布料随动作和风自然摆动；肢体之间、人与物之间不穿模，接触关系真实。"},
    {"id": "ps_off_deep_video", "name": "深度视频参考", "media": "video",
     "content": "以 @视频1 作为深度视频参考，保留主体站位、空间层次、遮挡关系、动作节奏、镜头构图与运镜。角色外观、服装、道具和场景按对应参考图或文字设定重新生成，主体逐一对应，原有环境结构与装饰按目标场景改写。"},
    {"id": "ps_off_outfit", "name": "角色换装", "media": "image",
     "content": "将图1中人物的服装替换为图2中的服装。完整还原图2服装的款式、颜色、材质、图案、logo 位置和细节，不要自行添加或删减元素。图1人物的脸、发型、身材、姿势、表情，以及背景、光线、构图全部保持不变。"},
    {"id": "ps_off_product", "name": "产品/商品精准还原", "media": "image",
     "content": "严格还原【参考图】中产品的外形轮廓、比例、颜色、材质质感、logo 与包装文字，不得变形、不得增减或篡改文字和图案，产品始终清晰完整地出现在画面中。"},
    {"id": "ps_off_bgm", "name": "背景配乐（纯音乐）", "media": "video",
     "content": "纯音乐，无人声、无歌词。结构完整，有前奏、主体和结尾，结尾自然收束，不突然截断。旋律与节奏清晰稳定，乐器层次分明，情绪与画面内容一致，混音干净均衡，没有失真和底噪。"},
    {"id": "ps_off_multi_role", "name": "多角色特征不串", "media": "image",
     "content": "画面中的每个角色都是独立的个体，外貌严格对应提示词中的各自描述：脸型、五官、肤色、年龄感、身高和体型各不相同，不撞脸；发型、发色、服装款式与颜色、图案和配饰各自归属正确的角色，不互相交换或混合。"},
    {"id": "ps_off_skin", "name": "真实皮肤（去 AI 感）", "media": "image",
     "content": "皮肤保留自然毛孔、细纹与轻微不均匀的肤色，光线柔和真实；不要磨皮，不要塑料感、蜡像感，不要大面积油光高光，五官不要过度完美对称，色彩不要过饱和。"},
    {"id": "ps_off_perspective", "name": "空间透视正确", "media": "image",
     "content": "画面透视统一、空间关系合理：所有物体遵循同一套视角和消失点，近大远小比例正确，前景、中景、远景层次清晰；物体之间的相对位置、大小比例和遮挡关系符合真实世界常识；结构完整连贯，不出现错位、扭曲、悬浮、断裂。"},
    {"id": "ps_off_push_in", "name": "画幅推进", "media": "video",
     "content": "将画面镜头向前推近，收紧构图，从当前画幅推进到特写景别。主体的外形、结构、比例、颜色、材质、图案和文字完全不变；拍摄角度、光线方向、色温、色调和整体摄影风格与原图一致。推近后要重新呈现更高清的细节：主体轮廓、材质纹理和边缘。"},
    {"id": "ps_off_hands", "name": "手部与肢体正常", "media": "image",
     "content": "每只手五根手指，指节比例自然，手势符合解剖结构；肢体数量正确，关节弯曲方向合理；人物与物体接触处（握持、倚靠）自然贴合，无穿模、无融合。"},
    {"id": "ps_off_text", "name": "画面文字准确", "media": "image",
     "content": "画面中只出现引号内指定的文字“XXX”，字形清晰、笔画完整、无错字乱码，排版端正；除此之外不出现任何其他文字、字母或水印。"},
    {"id": "ps_off_local_edit", "name": "局部修改保持不变", "media": "image",
     "content": "只修改提示词指定的区域或对象，画面其余部分（人物身份、构图、背景、光影、色调）与原图保持完全一致；修改处与周围的光影和透视自然融合。"},
    {"id": "ps_off_character_sheet", "name": "角色设定提取", "media": "both",
     "content": "根据输入的角色图片或文字描述，提取一份可重复使用的角色外貌设定，用于在后续的图像和视频中保持同一角色。按顺序描述：性别、年龄感、脸型与五官、肤色与面部标记（痣、雀斑、疤痕）、发型与发色、体型与身高比例。"},
    {"id": "ps_off_lighting", "name": "光影逻辑统一", "media": "both",
     "content": "画面中只有统一且明确的光源方向，人物、物体与环境的受光面、背光面和投影方向一致，阴影的长度、软硬与光源强度匹配，反光和高光位置合理，不出现多个互相矛盾的光源或没有来源的亮斑。"},
]


class PresetStore:
    """提示词预设：官方预设 + 用户自建，按图片/视频/通用分类。"""

    def __init__(self):
        self.items = []
        self.load()

    def load(self):
        existing = []
        if os.path.exists(PRESETS_FILE):
            try:
                with open(PRESETS_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                existing = data.get("items", []) if isinstance(data, dict) else (data or [])
            except Exception:                    # noqa: BLE001
                existing = []
        have = {str(i.get("id") or "") for i in existing if isinstance(i, dict)}
        self.items = [self._normalize(i) for i in existing if isinstance(i, dict)]
        for d in PRESET_DEFAULTS:
            if d["id"] not in have:
                self.items.append(self._normalize({**d, "source": "official"}))
        self.save()

    def _normalize(self, r):
        media = str(r.get("media") or "both")
        if media not in PRESET_MEDIA:
            media = "both"
        source = "official" if r.get("source") == "official" else "custom"
        return {
            "id": str(r.get("id") or ""),
            "name": str(r.get("name") or "")[:60],
            "content": str(r.get("content") or "")[:5000],
            "media": media,
            "source": source,
            "uses": int(r.get("uses") or 0),
            "last_used": float(r.get("last_used") or 0),
            "created": float(r.get("created") or 0),
            "updated": float(r.get("updated") or 0),
        }

    def save(self):
        tmp = PRESETS_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": self.items}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, PRESETS_FILE)

    def save_item(self, data):
        name = str(data.get("name") or "").strip()
        content = str(data.get("content") or "").strip()
        media = str(data.get("media") or "both")
        uid = str(data.get("id") or "").strip()
        if not name:
            raise ValueError("请填写预设名称")
        if not content:
            raise ValueError("请填写提示词内容")
        if media not in PRESET_MEDIA:
            raise ValueError("适用类型只能是图片、视频或通用")
        with _lock:
            if uid:
                item = next((i for i in self.items if i["id"] == uid), None)
                if not item:
                    raise ValueError("预设不存在")
                if item["source"] == "official":
                    raise ValueError("官方预设不能修改，可新建自己的预设")
            else:
                item = {"id": "ps_" + uuid.uuid4().hex[:12], "source": "custom",
                        "uses": 0, "last_used": 0, "created": time.time()}
                self.items.append(item)
            item.update({"name": name[:60], "content": content[:5000],
                         "media": media, "updated": time.time()})
            self.save()
            return copy.deepcopy(item)

    def drop(self, uid):
        with _lock:
            item = next((i for i in self.items if i["id"] == uid), None)
            if not item:
                return False
            if item["source"] == "official":
                raise ValueError("官方预设不能删除")
            self.items = [i for i in self.items if i["id"] != uid]
            self.save()
            return True

    def mark_used(self, uid):
        with _lock:
            item = next((i for i in self.items if i["id"] == uid), None)
            if not item:
                return False
            item["uses"] = int(item.get("uses") or 0) + 1
            item["last_used"] = time.time()
            self.save()
            return True


class UpdateStore:
    """站内更新记录：手动维护的表格型变更日志，附件独立落盘。"""

    def __init__(self):
        self.items = []
        self.load()

    def load(self):
        if os.path.exists(UPDATES_FILE):
            try:
                with open(UPDATES_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
                rows = data.get("items", []) if isinstance(data, dict) else (data or [])
                self.items = [self._normalize(r) for r in rows if isinstance(r, dict)]
            except Exception:                    # noqa: BLE001
                self.items = []
        self.sort()

    def save(self):
        tmp = UPDATES_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": self.items}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, UPDATES_FILE)

    def sort(self):
        self.items.sort(key=lambda x: (str(x.get("date") or ""),
                                       float(x.get("updated") or 0)), reverse=True)

    def get(self, uid):
        return next((i for i in self.items if i.get("id") == uid), None)

    def _normalize_attachment(self, a):
        if not isinstance(a, dict):
            return None
        fname = os.path.basename(str(a.get("file") or "").replace("\\", "/"))
        if not fname or fname != str(a.get("file") or ""):
            return None
        path = os.path.join(UPDATE_FILES_DIR, fname)
        if not os.path.isfile(path):
            return None
        ext = os.path.splitext(fname)[1].lower()
        kind = "image" if ext in UPDATE_IMG_EXT else ("video" if ext in UPDATE_VID_EXT else "file")
        return {
            "name": str(a.get("name") or fname)[:180],
            "file": fname,
            "mime": str(a.get("mime") or mimetypes.guess_type(fname)[0]
                        or "application/octet-stream")[:120],
            "size": int(os.path.getsize(path)),
            "kind": kind,
        }

    def _normalize(self, r):
        uid = str(r.get("id") or "")
        atts = [self._normalize_attachment(a) for a in (r.get("attachments") or [])]
        return {
            "id": uid,
            "date": str(r.get("date") or "")[:10],
            "version": str(r.get("version") or "")[:40],
            "title": str(r.get("title") or "")[:160],
            "tags": [str(t)[:12] for t in (r.get("tags") or []) if str(t).strip()][:6],
            "content": str(r.get("content") or "")[:8000],
            "attachments": [a for a in atts if a][:24],
            "created": float(r.get("created") or 0),
            "updated": float(r.get("updated") or 0),
        }

    def save_record(self, data, uid=None):
        date = str(data.get("date") or "").strip()
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            raise ValueError("日期格式应为 YYYY-MM-DD")
        try:
            time.strptime(date, "%Y-%m-%d")
        except ValueError:
            raise ValueError("日期不存在")
        title = str(data.get("title") or "").strip()
        content = str(data.get("content") or "").strip()
        if not title and not content:
            raise ValueError("标题和内容至少填一项")
        atts = [self._normalize_attachment(a) for a in (data.get("attachments") or [])]
        atts = [a for a in atts if a][:24]
        with _lock:
            now = time.time()
            old = self.get(uid) if uid else None
            if old:
                item = old
            else:
                item = {"id": "up_" + uuid.uuid4().hex[:12], "created": now}
                self.items.append(item)
            item.update({
                "date": date,
                "version": str(data.get("version") or "").strip()[:40],
                "title": title[:160],
                "tags": [str(t)[:12] for t in (data.get("tags") or [])
                         if str(t).strip() in UPDATE_TAGS][:6],
                "content": content[:8000],
                "attachments": atts,
                "updated": now,
            })
            item.setdefault("created", now)
            self.sort()
            self.save()
            return copy.deepcopy(item)

    def drop(self, uid):
        with _lock:
            target = self.get(uid)
            if not target:
                return False
            self.items = [i for i in self.items if i.get("id") != uid]
            keep_files = {a.get("file") for i in self.items for a in (i.get("attachments") or [])}
            for a in (target.get("attachments") or []):
                fname = str(a.get("file") or "")
                if fname and fname not in keep_files:
                    try:
                        os.remove(os.path.join(UPDATE_FILES_DIR, os.path.basename(fname)))
                    except OSError:
                        pass
            self.save()
            return True


UPDATES = UpdateStore()
PRESETS = PresetStore()


def update_file_kind(path):
    ext = os.path.splitext(path)[1].lower()
    if ext in UPDATE_IMG_EXT:
        return "image"
    if ext in UPDATE_VID_EXT:
        return "video"
    return "file"


def clean_update_filename(name):
    base = os.path.basename(str(name or "").replace("\\", "/")).strip()
    base = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", "_", base)
    return base[:160]


class FavoriteStore:
    """收藏夹：保存整条作品快照，独立于 records.json。

    这样历史记录被定期清理后，收藏的图文仍然完整可见。
    """

    KEEP_FIELDS = ("prompt_id", "prompt", "workflow", "files", "aspect", "megapixels",
                   "seed", "created", "finished", "status", "origin", "image",
                   "duration", "width", "height", "lora")

    def __init__(self):
        self.items = []
        self.load()

    def load(self):
        if os.path.exists(FAVORITES):
            try:
                with open(FAVORITES, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.items = data.get("items", []) if isinstance(data, dict) else (data or [])
            except Exception:                    # noqa: BLE001
                self.items = []

    def save(self):
        tmp = FAVORITES + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": self.items}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, FAVORITES)

    def ids(self):
        return {str(i.get("prompt_id") or "") for i in self.items}

    def has(self, prompt_id):
        return any(i.get("prompt_id") == prompt_id for i in self.items)

    def toggle(self, prompt_id, item=None):
        """有则取消，没有则收藏；返回 (是否已收藏, 当前列表)。"""
        with _lock:
            keep = [i for i in self.items if i.get("prompt_id") != prompt_id]
            if len(keep) != len(self.items):
                self.items = keep
                self.save()
                return False, list(self.items)
            snap = {k: item.get(k) for k in self.KEEP_FIELDS
                    if item and item.get(k) is not None}
            snap["prompt_id"] = prompt_id
            snap["fav_at"] = time.time()
            self.items.insert(0, snap)
            self.save()
            return True, list(self.items)


# ============================ 文档库（上传表格/文本，解析成可复制的词条）============================

DOCS_DIR = os.path.join(DATA_DIR, "docs")
DOC_FILES = os.path.join(DOCS_DIR, "files")
DOC_INDEX = os.path.join(DOCS_DIR, "index.json")
MAX_DOC_BYTES = 40 * 1024 * 1024      # 单份文档上限 40MB
DOC_MAX_ROWS = 5000                   # 解析后最多保留的行
DOC_MAX_CELL = 3000                   # 单个单元格最多字符
DOC_TEXT_EXT = {".txt", ".md", ".markdown", ".csv", ".tsv", ".log", ".srt", ".json"}
DOC_SHEET_EXT = {".xlsx", ".xlsm"}
DOC_WORD_EXT = {".docx"}
DOC_KEEP_EXT = DOC_TEXT_EXT | DOC_SHEET_EXT | DOC_WORD_EXT | {".pdf", ".doc", ".xls"}

XLSX_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
WORD_NS = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}


def _xlsx_col(ref):
    """A1 -> 0, B7 -> 1"""
    m = re.match(r"([A-Z]+)", ref or "")
    if not m:
        return 0
    n = 0
    for ch in m.group(1):
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def parse_xlsx(raw):
    """纯标准库把 xlsx 拆成 [{name, rows[[...]]}]"""
    z = zipfile.ZipFile(io.BytesIO(raw))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall("m:si", XLSX_NS):
            shared.append("".join(t.text or "" for t in si.iter(f"{{{XLSX_NS['m']}}}t")))
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    sheets = []
    sh_el = wb.find("m:sheets", XLSX_NS)
    names = [s.get("name") or f"Sheet{i}" for i, s in
             enumerate(sh_el if sh_el is not None else [], 1)]
    for i, nm in enumerate(names, 1):
        p = f"xl/worksheets/sheet{i}.xml"
        if p not in z.namelist():
            continue
        sh = ET.fromstring(z.read(p))
        rows = []
        for row in sh.iter(f"{{{XLSX_NS['m']}}}row"):
            cells = {}
            for c in row.findall("m:c", XLSX_NS):
                t = c.get("t")
                v = c.find("m:v", XLSX_NS)
                inline = c.find("m:is", XLSX_NS)
                if t == "s" and v is not None:
                    try:
                        txt = shared[int(v.text)]
                    except Exception:            # noqa: BLE001
                        txt = ""
                elif inline is not None:
                    txt = "".join(x.text or "" for x in inline.iter(f"{{{XLSX_NS['m']}}}t"))
                else:
                    txt = v.text if v is not None else ""
                txt = (txt or "").strip()[:DOC_MAX_CELL]
                if txt:
                    cells[_xlsx_col(c.get("r"))] = txt
            if cells:
                rows.append([cells.get(j, "") for j in range(max(cells) + 1)])
            if len(rows) >= DOC_MAX_ROWS:
                break
        sheets.append({"name": nm, "rows": rows})
    return sheets


def parse_docx(raw):
    """取 word/document.xml 里的段落文本"""
    z = zipfile.ZipFile(io.BytesIO(raw))
    root = ET.fromstring(z.read("word/document.xml"))
    rows = []
    for p in root.iter(f"{{{WORD_NS['w']}}}p"):
        txt = "".join(t.text or "" for t in p.iter(f"{{{WORD_NS['w']}}}t")).strip()
        if txt:
            rows.append([txt[:DOC_MAX_CELL]])
        if len(rows) >= DOC_MAX_ROWS:
            break
    return [{"name": "正文", "rows": rows}]


def parse_text(raw, ext):
    data = raw
    for enc in ("utf-8", "utf-8-sig", "gb18030"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = data.decode("utf-8", "replace")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if ext in (".csv", ".tsv"):
        delim = "\t" if ext == ".tsv" else ","
        rows = []
        try:
            for r in csv.reader(io.StringIO(text), delimiter=delim):
                cells = [(c or "").strip()[:DOC_MAX_CELL] for c in r]
                if cells:
                    rows.append(cells)
                if len(rows) >= DOC_MAX_ROWS:
                    break
        except Exception:                        # noqa: BLE001
            rows = []
        return [{"name": ext.lstrip(".").upper(), "rows": rows}]
    rows = [[ln.strip()[:DOC_MAX_CELL]] for ln in text.split("\n") if ln.strip()]
    return [{"name": "文本", "rows": rows[:DOC_MAX_ROWS]}]


class DocStore:
    """data/docs/index.json 存元信息，原文件放 data/docs/files/"""

    def __init__(self):
        self.lock = threading.Lock()
        self.items = []
        os.makedirs(DOC_FILES, exist_ok=True)
        self.load()

    def load(self):
        if os.path.exists(DOC_INDEX):
            try:
                with open(DOC_INDEX, "r", encoding="utf-8") as f:
                    data = json.load(f)
                self.items = data.get("items", []) if isinstance(data, dict) else data
            except Exception:                    # noqa: BLE001
                self.items = []

    def save(self):
        tmp = DOC_INDEX + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": self.items}, f, ensure_ascii=False, indent=1)
        os.replace(tmp, DOC_INDEX)

    def add(self, name, raw):
        ext = os.path.splitext(name)[1].lower()
        if ext not in DOC_KEEP_EXT:
            raise ValueError(f"暂不支持 {ext or '这种'} 格式（可用 xlsx/csv/txt/md/docx/json/pdf）")
        if len(raw) > MAX_DOC_BYTES:
            raise ValueError("文件超过 40MB")
        did = uuid.uuid4().hex[:12]
        safe = re.sub(r"[^\w\u4e00-\u9fa5.\-]+", "_", name)[:120] or ("doc" + ext)
        path = os.path.join(DOC_FILES, f"{did}_{safe}")
        with open(path, "wb") as f:
            f.write(raw)
        sheets, error = [], ""
        try:
            if ext in DOC_SHEET_EXT:
                sheets = parse_xlsx(raw)
            elif ext in DOC_WORD_EXT:
                sheets = parse_docx(raw)
            elif ext in DOC_TEXT_EXT:
                sheets = parse_text(raw, ext)
            else:
                error = "该格式只存档，暂不解析正文"
        except Exception as e:                   # noqa: BLE001
            error = f"{type(e).__name__}: {e}"
        rows_total = sum(len(s["rows"]) for s in sheets)
        item = {
            "id": did, "name": name, "ext": ext, "size": len(raw),
            "created": time.time(), "path": os.path.basename(path),
            "rows": rows_total, "error": error,
            "sheets": [{"name": s["name"], "rows": len(s["rows"])} for s in sheets],
        }
        with self.lock:
            self.items.insert(0, item)
            self.save()
        return item

    def find(self, did):
        return next((i for i in self.items if i.get("id") == did), None)

    def content(self, did):
        it = self.find(did)
        if not it:
            raise KeyError(did)
        path = os.path.join(DOC_FILES, it["path"])
        if not os.path.exists(path):
            raise FileNotFoundError(it["name"])
        with open(path, "rb") as f:
            raw = f.read()
        ext = it.get("ext") or ""
        if ext in DOC_SHEET_EXT:
            sheets = parse_xlsx(raw)
        elif ext in DOC_WORD_EXT:
            sheets = parse_docx(raw)
        elif ext in DOC_TEXT_EXT:
            sheets = parse_text(raw, ext)
        else:
            sheets = []
        return {"id": did, "name": it["name"], "ext": ext, "sheets": sheets,
                "error": it.get("error", "")}

    def raw_path(self, did):
        it = self.find(did)
        if not it:
            raise KeyError(did)
        return os.path.join(DOC_FILES, it["path"]), it

    def drop(self, did):
        with self.lock:
            it = self.find(did)
            if not it:
                return False
            try:
                os.remove(os.path.join(DOC_FILES, it["path"]))
            except Exception:                    # noqa: BLE001
                pass
            self.items = [i for i in self.items if i.get("id") != did]
            self.save()
        return True


DOCS = DocStore()


# ============================ 局域网共享（FileShare Pro）============================
SHARE_BASE = os.environ.get("SHARE_SERVER") or _CFG.get("share_server") or ""

# 局域网 AI 聊天平台（嵌在前端「AI」页里）
AI_BASE = (os.environ.get("AI_SERVER") or _CFG.get("ai_server")
           or "http://192.168.0.172:8787").rstrip("/")


def probe_ai(base=None, timeout=3.0):
    """探测 AI 聊天平台是否在线"""
    base = (base or AI_BASE).rstrip("/")
    t0 = time.time()
    try:
        req = urllib.request.Request(base + "/", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return {"ok": True, "url": base, "status": r.status,
                    "ms": int((time.time() - t0) * 1000)}
    except Exception as e:                                    # noqa: BLE001
        return {"ok": False, "url": base, "error": str(e),
                "ms": int((time.time() - t0) * 1000)}


class ShareHub:
    """以一个在线成员身份连到 FileShare Pro，缓存它的实时状态并提供操作"""

    def __init__(self, base, name="Comfy 工作台", device="workbench"):
        self.base = base.rstrip("/")
        self.name = name
        self.device = device
        self.state = {"users": [], "files": [], "chat": [], "clipboard": [],
                      "stats": {}, "net": {}, "lan": "", "me": None}
        self.connected = False
        self._stop = False
        self._thread = None
        self._beat = None
        self.id = self._load_id()

    def _load_id(self):
        p = os.path.join(DATA_DIR, "share_id.txt")
        try:
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8") as f:
                    v = f.read().strip()
                    if v:
                        return v
        except Exception:                        # noqa: BLE001
            pass
        nid = "workbench-" + uuid.uuid4().hex[:8]
        with open(p, "w", encoding="utf-8") as f:
            f.write(nid)
        return nid

    def start(self):
        if not self.base:                    # 没配共享盘就彻底静默，别刷错误
            self.connected = False
            return
        if self._thread:
            return
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        self._beat = threading.Thread(target=self._heartbeat, daemon=True)
        self._beat.start()

    def _heartbeat(self):
        while not self._stop:
            try:
                self._post("/api/presence", {"id": self.id, "name": self.name, "device": self.device})
            except Exception:                    # noqa: BLE001
                pass
            time.sleep(8)

    def _loop(self):
        while not self._stop:
            try:
                q = urllib.parse.urlencode({"id": self.id, "name": self.name, "device": self.device})
                with urllib.request.urlopen(self.base + "/api/events?" + q, timeout=180) as r:
                    self.connected = True
                    for raw in r:
                        line = raw.decode("utf-8", "replace").strip()
                        if not line.startswith("data:"):
                            continue
                        try:
                            msg = json.loads(line[5:].strip())
                        except Exception:            # noqa: BLE001
                            continue
                        self._apply(msg.get("type"), msg.get("payload"))
            except Exception:                    # noqa: BLE001
                self.connected = False
                time.sleep(3)

    def _apply(self, typ, payload):
        p = payload if isinstance(payload, dict) else {}
        with _lock:
            if typ == "snapshot":
                self.state.update({
                    "me": p.get("me"),
                    "users": p.get("users") or [],
                    "files": p.get("files") or [],
                    "chat": p.get("chat") or [],
                    "clipboard": p.get("clipboard") or [],
                    "stats": p.get("stats") or {},
                    "net": p.get("net") or {},
                    "lan": p.get("lan") or "",
                })
                if p.get("me"):
                    self.id = p["me"]
            elif typ == "presence":
                self.state["users"] = payload if isinstance(payload, list) else []
            elif typ == "files":
                self.state["files"] = p.get("files") or []
                self.state["stats"] = p.get("stats") or self.state["stats"]
            elif typ == "chat":
                if isinstance(payload, list):
                    self.state["chat"] = payload
                elif "chat" in p:
                    self.state["chat"] = p["chat"]
                elif p.get("text"):
                    self.state["chat"] = (self.state["chat"] + [p])[-200:]
            elif typ == "clipboard":
                if isinstance(payload, list):
                    self.state["clipboard"] = payload
                elif "clipboard" in p:
                    self.state["clipboard"] = p["clipboard"]
            elif typ == "stats" and isinstance(payload, dict):
                self.state["stats"] = payload
            elif typ == "net" and isinstance(payload, dict):
                self.state["net"] = payload

    def snapshot(self):
        with _lock:
            lan = self.state.get("lan")
            if isinstance(lan, list):
                lan = next((x.get("address") for x in lan
                            if isinstance(x, dict) and x.get("address")), "")
            elif isinstance(lan, dict):
                lan = lan.get("address") or ""
            return {
                "connected": self.connected,
                "disabled": not self.base,
                "name": self.name,
                "me": self.id,
                "users": self.state["users"],
                "files": self.state["files"],
                "chat": self.state["chat"],
                "clipboard": self.state["clipboard"],
                "stats": self.state["stats"],
                "net": self.state["net"],
                "lan": lan or "",
                "server": self.base,
            }

    # ---------- 操作 ----------
    def _post(self, path, data):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.base + path, data=body, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def chat(self, text):
        return self._post("/api/chat", {"text": text, "from": self.name, "fromId": self.id})

    def clip(self, text):
        return self._post("/api/clipboard", {"text": text, "from": self.name})

    def clear_chat(self):
        return self._post("/api/chat/clear", {})

    def clear_clip(self):
        return self._post("/api/clipboard/clear", {})

    def delete_file(self, fid):
        req = urllib.request.Request(self.base + f"/api/file/{fid}", method="DELETE")
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))

    def download(self, fid):
        with urllib.request.urlopen(self.base + f"/api/download/{fid}", timeout=300) as r:
            return r.read(), r.headers.get("Content-Type") or "application/octet-stream"

    def upload(self, filename, data, mime=None):
        boundary = "----share" + uuid.uuid4().hex
        mime = mime or mimetypes.guess_type(filename)[0] or "application/octet-stream"
        head = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{filename}\"\r\n"
                f"Content-Type: {mime}\r\n\r\n").encode("utf-8")
        tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
        body = head + data + tail
        q = urllib.parse.urlencode({"uploader": self.name})
        req = urllib.request.Request(self.base + "/api/upload?" + q, data=body, method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read().decode("utf-8"))


SHARE = ShareHub(SHARE_BASE)


# ============================ 服务 ============================
CLIENT = Comfy(DEFAULTS["server"], DEFAULTS["user"], DEFAULTS["password"])
REG = Registry(CLIENT)
STORE = Store()
FAV = FavoriteStore()
CANVAS = CanvasStore(os.path.join(DATA_DIR, "canvas.json"))


def _start_of_today():
    lt = time.localtime()
    return time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))


def _backup_records():
    """清理前把 records.json 备份一份，只保留最近 5 份。"""
    try:
        if not os.path.exists(RECORDS):
            return None
        name = "records-" + time.strftime("%Y%m%d-%H%M%S") + ".json"
        dst = os.path.join(BACKUP_DIR, name)
        shutil.copy2(RECORDS, dst)
        olds = sorted(f for f in os.listdir(BACKUP_DIR) if f.startswith("records-"))
        for f in olds[:-5]:
            try:
                os.remove(os.path.join(BACKUP_DIR, f))
            except OSError:
                pass
        return dst
    except Exception:                          # noqa: BLE001
        return None


def prune_library(reason="auto", dry=False):
    """清理工作台里的历史卡片，只改 records.json。

    范围：今天之前生成的卡片全部删除，只保留今天生成的和收藏的。
    - 收藏夹里的记录永不删除（快照另存在 favorites.json）
    - 正在排队/生成的保留，避免打断任务
    - 不调用 ComfyUI，不删除任何图片/视频原文件
    """
    fav = FAV.ids()
    midnight = _start_of_today()
    max_items = int(DEFAULTS.get("library_max_items") or 0)
    with _lock:
        current = list(STORE.items)
        keep, dropped_old = [], 0
        for it in current:
            pid = str(it.get("prompt_id") or "")
            st = it.get("status")
            if pid in fav or st in ("queued", "running"):
                keep.append(it)
                continue
            if float(it.get("created") or 0) < midnight:
                dropped_old += 1
                continue
            keep.append(it)
        dropped_limit = 0
        if max_items > 0:
            done = [it for it in keep
                    if str(it.get("prompt_id") or "") not in fav and it.get("status") == "done"]
            overflow = len(done) - max_items
            if overflow > 0:
                oldest = sorted(done, key=lambda x: float(x.get("created") or 0))[:overflow]
                drop_ids = {str(x.get("prompt_id") or "") for x in oldest}
                keep = [it for it in keep if str(it.get("prompt_id") or "") not in drop_ids]
                dropped_limit = len(drop_ids)
        if (dropped_old or dropped_limit) and not dry:
            backup = _backup_records()
            if not backup and os.path.exists(RECORDS):
                return {"ok": False, "error": "清理前备份 records.json 失败，已取消本次清理"}
            STORE.items = keep
            STORE.save()
    return {
        "ok": True, "reason": reason, "dry": bool(dry),
        "removed": dropped_old + dropped_limit,
        "removed_old": dropped_old, "removed_limit": dropped_limit,
        "kept": len(keep), "favorites": len(fav),
        "keep_after": int(midnight), "max_items": max_items,
    }


def _cleanup_last():
    try:
        with open(CLEANUP_STATE, "r", encoding="utf-8") as f:
            return float((json.load(f) or {}).get("last_run") or 0)
    except Exception:                          # noqa: BLE001
        return 0


def _mark_cleanup(ts=None):
    ts = time.time() if ts is None else ts
    with _cleanup_lock:
        tmp = CLEANUP_STATE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"last_run": ts}, f)
        os.replace(tmp, CLEANUP_STATE)


def _library_cleanup_loop():
    time.sleep(5)
    while True:
        try:
            if not DEFAULTS.get("library_cleanup_enabled", True):
                time.sleep(3600)
                continue
            hours = max(1.0, float(DEFAULTS.get("library_cleanup_hours") or 168))
            last = _cleanup_last()
            if not last:
                # 首次部署不立刻清空历史，先记下起点，一个周期后再自动清
                _mark_cleanup()
                last = time.time()
            wait = last + hours * 3600 - time.time()
            if wait > 0:
                time.sleep(min(wait, 3600))
                continue
            info = prune_library("auto")
            if not info.get("ok"):
                print(f"[library] 自动清理已跳过：{info.get('error')}", flush=True)
                time.sleep(3600)
                continue
            _mark_cleanup()
            print(f"[library] 每周自动清理：删除 {info['removed']} 条今天之前的记录，"
                  f"保留今天 {info['kept']} 条 / 收藏 {info['favorites']} 条", flush=True)
        except Exception as e:                  # noqa: BLE001
            print(f"[library] 自动清理失败：{e}", flush=True)
            time.sleep(60)


threading.Thread(target=_library_cleanup_loop, name="library-cleanup", daemon=True).start()


threading.Thread(target=_library_cleanup_loop, name="library-cleanup", daemon=True).start()


# ============================ 登录 / Basic Auth ============================
AUTH_FILE = os.path.join(DATA_DIR, "auth.json")
SESSION_TTL = 7 * 24 * 3600
COOKIE = "cw_sid"
_sessions = {}          # token -> {"user": ..., "ts": ...}
_auth_lock = threading.Lock()


def _load_auth():
    try:
        with open(AUTH_FILE, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:                        # noqa: BLE001
        return {}


def _save_auth(d):
    try:
        with open(AUTH_FILE, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
    except Exception:                        # noqa: BLE001
        pass


def apply_creds(user, password):
    """把凭据装到全局 Comfy 客户端 + DEFAULTS（上传/观看图都用它）"""
    DEFAULTS["user"], DEFAULTS["password"] = user, password
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    CLIENT.auth = "Basic " + token


def verify_credentials(user, password, server=None, timeout=15):
    """用给定账号真实请求 ComfyUI，成功则返回 (True, meta)"""
    srv = (server or DEFAULTS["server"]).rstrip("/")
    c = Comfy(srv, user, password, timeout=timeout)
    t0 = time.time()
    ss = c.system_stats()
    qq = c.queue_info()
    dev = (ss.get("devices") or [{}])[0]
    return True, {
        "server": srv,
        "gpu": (dev.get("name") or "").split(":")[-1].strip(),
        "vram_free_gb": round((dev.get("vram_free") or 0) / 1024 ** 3, 1),
        "version": (ss.get("system") or {}).get("comfyui_version"),
        "ms": int((time.time() - t0) * 1000),
        "queue": len(qq.get("queue_running", [])) + len(qq.get("queue_pending", [])),
    }


def probe_server(timeout=5):
    """不带凭据探活：401 也算在线，只有连不上才判离线"""
    srv = DEFAULTS["server"].rstrip("/")
    t0 = time.time()
    try:
        urllib.request.urlopen(urllib.request.Request(srv + "/api/queue", method="GET"),
                               timeout=timeout)
        online = True
    except urllib.error.HTTPError:
        online = True                      # 401 / 403：服务在，只是要凭据
    except Exception as e:                 # noqa: BLE001
        return {"online": False, "ms": int((time.time() - t0) * 1000),
                "error": f"{type(e).__name__}: {e}"}
    return {"online": online, "ms": int((time.time() - t0) * 1000)}


def new_session(user):
    tok = secrets.token_urlsafe(24)
    with _auth_lock:
        _sessions[tok] = {"user": user, "ts": time.time()}
    return tok


def drop_session(headers):
    tok = _token_of(headers)
    if tok:
        _sessions.pop(tok, None)


def _cookie_token(headers):
    raw = headers.get("Cookie") or ""
    for part in raw.split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE and v:
            return v
    return None


def _token_of(headers, query=None):
    """会话 token：Cookie / X-CW-Token 头 / ?t= 参数 三者任一。

    跨域部署时浏览器带不上 Cookie，前端改用 X-CW-Token 头；图片没法加头，
    就退化成 URL 上的 ?t=。
    """
    tok = _cookie_token(headers)
    if tok:
        return tok
    tok = headers.get("X-CW-Token")
    if tok:
        return tok.strip()
    if query:
        tok = (query.get("t") or [""])[0]
        if tok:
            return tok.strip()
    return None


def _tokens_of(headers, query=None):
    """列出所有候选 token：Cookie / X-CW-Token 头 / ?t= 参数。

    浏览器里可能残留一个已失效的 HttpOnly Cookie，而前端手里是刚换来的
    有效 token；因此不能只认第一个，交给 session_of 逐个校验。
    """
    out = []
    tok = _cookie_token(headers)
    if tok:
        out.append(tok)
    tok = (headers.get("X-CW-Token") or "").strip()
    if tok:
        out.append(tok)
    if query:
        tok = (query.get("t") or [""])[0].strip()
        if tok:
            out.append(tok)
    return out


def session_of(headers, query=None):
    for tok in _tokens_of(headers, query):
        s = _sessions.get(tok)
        if not s:
            continue
        if time.time() - s["ts"] > SESSION_TTL:
            _sessions.pop(tok, None)
            continue
        s["ts"] = time.time()
        return s
    return None


# 启动时沿用上次验证过的凭据（没有就用默认 comfy / Comfy-5b51ea51）
_saved = _load_auth()
if _saved.get("username") and _saved.get("password"):
    try:
        DEFAULTS["server"] = _saved.get("server") or DEFAULTS["server"]
        apply_creds(_saved["username"], _saved["password"])
    except Exception:                        # noqa: BLE001
        pass


def watch(pid):
    STORE.jobs[pid] = {"status": "queued"}
    deadline = time.time() + 5400
    started = False
    while time.time() < deadline:
        time.sleep(2)
        try:
            hist = CLIENT.get(f"/api/history/{pid}")
        except ComfyError as e:
            STORE.jobs[pid] = {"status": "error", "message": str(e)}
            STORE.update(pid, status="error", message=str(e))
            return
        if pid in hist:
            entry = hist[pid]
            status = (entry.get("status") or {}).get("status_str")
            outs = []
            for node_out in (entry.get("outputs") or {}).values():
                for key in ("images", "gifs", "videos"):
                    for item in node_out.get(key, []) or []:
                        outs.append({"filename": item.get("filename"),
                                     "subfolder": item.get("subfolder", ""),
                                     "type": item.get("type", "output"),
                                     "kind": key})
            if status == "error":
                msg = "执行失败"
                for m in (entry.get("status") or {}).get("messages", []):
                    if m[0] == "execution_error":
                        msg = (m[1] or {}).get("exception_message", msg)
                STORE.jobs[pid] = {"status": "error", "message": msg}
                STORE.update(pid, status="error", message=msg)
                return
            STORE.jobs[pid] = {"status": "done", "outputs": outs}
            STORE.update(pid, status="done", files=outs, finished=time.time())
            return
        q = CLIENT.queue_info()
        running = any(j[1] == pid for j in q.get("queue_running", []))
        if running and not started:
            started = True
            STORE.update(pid, run_start=time.time())
        STORE.jobs[pid] = {"status": "running" if running else "queued"}
    STORE.jobs[pid] = {"status": "error", "message": "等待超时"}


def estimate_seconds(workflow):
    """按同工作流历史「真正开跑→出图」的时长估秒数（不含排队等待）。"""
    spans = []
    for it in STORE.items:
        if it.get("workflow") != workflow:
            continue
        s, f = it.get("run_start"), it.get("finished")
        if s and f and f > s and it.get("status") == "done":
            spans.append(f - s)
    spans = spans[:6]
    if not spans:
        return 30
    spans.sort()
    return max(5, min(240, int(spans[len(spans) // 2])))


STALE_SECONDS = 180


def _collect_outputs(entry):
    outs = []
    for node_out in (entry.get("outputs") or {}).values():
        for key in ("images", "gifs", "videos"):
            for item in node_out.get(key, []) or []:
                outs.append({"filename": item.get("filename"),
                             "subfolder": item.get("subfolder", ""),
                             "type": item.get("type", "output"),
                             "kind": key})
    return outs


def job_status(pid):
    """给生成过程页用的状态快照：排队位次 / 预计时长 / 已用时间 / 结果文件。"""
    item = next((i for i in STORE.items if i.get("prompt_id") == pid), None) or {}
    job = STORE.jobs.get(pid) or {}
    running_pids, pending_pids = [], []
    queue_ok = False
    try:
        qq = CLIENT.queue_info()
        running_pids = [j[1] for j in qq.get("queue_running", [])]
        pending_pids = [j[1] for j in qq.get("queue_pending", [])]
        queue_ok = True
    except Exception:                        # noqa: BLE001
        pass
    ahead = None
    if pid in pending_pids:
        ahead = len(running_pids) + pending_pids.index(pid)
    elif pid in running_pids:
        ahead = 0
    status = job.get("status") or item.get("status") or "queued"
    message = job.get("message") or item.get("message") or ""
    files = item.get("files") or job.get("outputs") or []
    # 队列里已经没有它、但记录仍停在 queued/running：先尝试从 history 捞结果，
    # 捞不到再判为中断（否则会话流里会永久挂着一张「生成中」）。
    if status not in ("done", "error") and queue_ok \
            and pid not in running_pids and pid not in pending_pids:
        hist = None
        try:
            h = CLIENT.get(f"/api/history/{pid}")
            if pid in h:
                hist = h[pid]
        except Exception:                    # noqa: BLE001
            hist = None
        if hist:
            st = (hist.get("status") or {}).get("status_str")
            outs = _collect_outputs(hist)
            if st == "error":
                message = "执行失败"
                for m in (hist.get("status") or {}).get("messages", []):
                    if m[0] == "execution_error":
                        message = (m[1] or {}).get("exception_message", message)
                status = "error"
                STORE.update(pid, status="error", message=message)
            else:
                status = "done"
                files = outs
                STORE.update(pid, status="done", files=outs, finished=time.time())
            STORE.jobs[pid] = {"status": status, "outputs": outs, "message": message}
        elif time.time() - (item.get("created") or 0) > STALE_SECONDS:
            status = "error"
            message = "任务已中断：ComfyUI 队列里已没有这个任务，请重新生成"
            STORE.update(pid, status="error", message=message)
            STORE.jobs[pid] = {"status": "error", "message": message}
    if status in ("done", "error"):
        ahead = 0
    base = item.get("run_start") if status == "running" and item.get("run_start") else item.get("created")
    created = base or 0
    return {
        "prompt_id": pid,
        "status": status,
        "ahead": ahead,
        "queue_running": len(running_pids),
        "queue_pending": len(pending_pids),
        "elapsed": max(0, int(time.time() - created)) if created else 0,
        "est": estimate_seconds(item.get("workflow")),
        "message": message,
        "files": files,
        "item": item,
    }


def reconcile_stale():
    """服务启动后清掉「僵尸任务」：记录还停在 queued/running，但 ComfyUI 队列里早已没有它。"""
    time.sleep(3)
    try:
        qq = CLIENT.queue_info()
        live = {j[1] for j in qq.get("queue_running", [])} | {j[1] for j in qq.get("queue_pending", [])}
    except Exception:                        # noqa: BLE001
        return
    changed = 0
    for it in list(STORE.items):
        if it.get("status") in ("done", "error"):
            continue
        pid = it.get("prompt_id")
        if not pid or pid in live:
            continue
        try:
            if pid in CLIENT.get(f"/api/history/{pid}"):
                job_status(pid)              # 让 history 里的结果回填
                continue
        except Exception:                    # noqa: BLE001
            pass
        if time.time() - (it.get("created") or 0) <= STALE_SECONDS:
            continue
        STORE.update(pid, status="error",
                     message="任务已中断：ComfyUI 队列里已没有这个任务，请重新生成")
        STORE.jobs[pid] = {"status": "error", "message": "任务已中断"}
        changed += 1
    if changed:
        print(f"· 已清理 {changed} 个中断任务")


def _ui_link_map(wf):
    """UI 工作流的 links（兼容 list 和 dict 两种旧格式）"""
    links = {}
    for l in wf.get("links") or []:
        if isinstance(l, list):
            links[l[0]] = l
        elif isinstance(l, dict) and l.get("id") is not None:
            links[l["id"]] = [l.get("id"), l.get("origin_id"), l.get("origin_slot"),
                              l.get("target_id"), l.get("target_slot"), l.get("type")]
    return links


def _ui_input_value(node, name, nodes, links, depth=0):
    """取一个 UI 输入当前绑定的常量值（支持 Primitive*/Seed 等简单节点）"""
    if depth > 8:
        return None
    for inp in (node.get("inputs") or []):
        if inp.get("name") != name or inp.get("link") is None:
            continue
        l = links.get(inp["link"])
        if not l:
            return None
        origin = nodes.get(str(l[1]))
        if not origin:
            return None
        wv = origin.get("widgets_values")
        if isinstance(wv, dict):
            if name in wv:
                return wv[name]
            if "value" in wv:
                return wv["value"]
        elif isinstance(wv, list) and wv:
            return wv[0]
        return None
    return None


def _safe_int(value, default=0):
    try:
        if value is None or str(value).strip() == "":
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _effective_seed(seed):
    """种子留空 / 负数都落成一颗随机正整数；有值则原样使用。"""
    try:
        s = int(seed) if seed is not None and str(seed).strip() != "" else None
    except (TypeError, ValueError):
        s = None
    return secrets.randbelow(2 ** 31 - 1) if (s is None or s < 0) else s


def _run_power_puter(code, a, b, c):
    """执行 Power Puter 里的 Python 表达式，返回它的 9 路输出。

    Power Puter 本身是前端动态节点，API 转换时会跳过；这里在提交前把它
    展开成静态值，保留场景随机、人物开关、IP 强度等原有逻辑。
    """
    code = textwrap.dedent(str(code or "")).strip()
    if not code:
        return None
    src = "def __cw_power(a, b, c):\n" + textwrap.indent(code, "    ") + "\n"
    safe_builtins = {
        "len": len, "int": int, "str": str, "float": float, "list": list,
        "dict": dict, "min": min, "max": max, "abs": abs, "range": range,
        "enumerate": enumerate, "zip": zip, "sum": sum, "bool": bool,
        "round": round, "sorted": sorted, "tuple": tuple,
    }
    ns = {}
    exec(compile(src, "<power-puter>", "exec"), {"__builtins__": safe_builtins}, ns)  # noqa: S102
    result = ns["__cw_power"](a, b, c)
    if not isinstance(result, (tuple, list)) or len(result) < 9:
        raise ValueError("Power Puter 没有返回 9 路输出")
    return list(result[:9])


def expand_dynamic_nodes(api, workflow, *, text, seed):
    """提交前把 UI 动态节点展开成静态输入。

    目前处理 `Power Puter (rgthree)`：它承载着主提示词、缩放宽高、补边坐标
    和 IP 强度；转换器会把它跳过，导致下游 required input 缺失。这里按 UI
    连线找到每个下游输入，把计算结果直接写进 API prompt。
    """
    path = REG.files.get(workflow)
    if not path:
        return
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            wf = json.load(f)
    except Exception:                            # noqa: BLE001
        return

    nodes = {str(n.get("id")): n for n in (wf.get("nodes") or [])}
    links = _ui_link_map(wf)
    applied = 0

    for pp in (wf.get("nodes") or []):
        if pp.get("type") != "Power Puter (rgthree)" or pp.get("mode", 0) in (2, 4):
            continue
        wv = pp.get("widgets_values")
        code = None
        if isinstance(wv, list) and len(wv) > 1:
            code = wv[1]
        elif isinstance(wv, dict):
            code = wv.get("code") or wv.get("value")
        if not code:
            continue

        a = (text or "").strip()
        if not a:
            a = str(_ui_input_value(pp, "a", nodes, links) or "")
        c = _safe_int(_ui_input_value(pp, "c", nodes, links), 0)
        try:
            values = _run_power_puter(code, a, seed, c)
        except Exception as e:                   # noqa: BLE001
            raise ComfyError(400, f"动态节点展开失败：Power Puter #{pp.get('id')}：{type(e).__name__}: {e}")
        if not values:
            continue

        for slot, out in enumerate(pp.get("outputs") or []):
            if slot >= len(values):
                break
            for lid in (out.get("links") or []):
                l = links.get(lid)
                if not l:
                    continue
                target_id = str(l[3])
                target_ui = nodes.get(target_id)
                target = api.get(target_id)
                if not target_ui or not target or target_ui.get("mode", 0) in (2, 4):
                    continue
                inputs = target_ui.get("inputs") or []
                tslot = l[4]
                if not isinstance(tslot, int) or tslot >= len(inputs):
                    continue
                name = inputs[tslot].get("name")
                if not name:
                    continue
                target.setdefault("inputs", {})[name] = values[slot]
                applied += 1

    # 这张测试工作流的「真图」链路在 UI 里漏接 LoadImage #23 → ImageScale #100；
    # 提交时补上，否则 image 必填会直接失败。
    if "机箱桌搭" in os.path.basename(workflow):
        n100 = api.get("100")
        if n100 and not n100.get("inputs", {}).get("image") and "23" in api:
            n100.setdefault("inputs", {})["image"] = ["23", 0]
            applied += 1

    if applied:
        print(f"· {workflow} 提交前展开动态节点：写入 {applied} 个静态输入")


def submit_one(*, workflow, text, image=None, images=None, aspect, megapixels, width, height,
               seed, lora, prefix, origin=None, duration=None):
    caps = REG.caps_of(workflow)
    if not caps.get("ok"):
        raise ComfyError(400, f"工作流不可用：{caps.get('error')}")
    api = REG.base_prompt(workflow)
    eff_seed = _effective_seed(seed)
    expand_dynamic_nodes(api, workflow, text=text, seed=eff_seed)
    names = [x for x in (images or []) if x] or ([image] if image else [])
    apply_params(api, caps, text=text, image=image, images=names, aspect=aspect,
                 megapixels=megapixels, width=width, height=height, seed=eff_seed, lora=lora,
                 prefix=prefix, duration=duration)
    res = CLIENT.submit(api)
    if res.get("node_errors"):
        raise ComfyError(200, json.dumps(res["node_errors"], ensure_ascii=False))
    pid = res["prompt_id"]
    slots_n = len(caps.get("images") or [])
    capacity_n = caps.get("image_capacity") or slots_n
    item = {
        "id": pid, "prompt_id": pid, "workflow": workflow, "prompt": text,
        "aspect": aspect, "megapixels": megapixels, "width": width, "height": height,
        "seed": seed, "image": (names or [None])[0], "images": names, "status": "queued",
        "created": time.time(), "files": [], "origin": origin or "",
        "image_slots": capacity_n, "image_bound": min(len(names), capacity_n),
        "image_extra": max(0, len(names) - capacity_n),
        "kind": ("视频" if caps.get("kind") == "视频" else ""),
        "duration": (float(duration) if duration is not None else None),
    }
    STORE.add(item)
    threading.Thread(target=watch, args=(pid,), daemon=True).start()
    return pid


# ===== 内嵌页主题代理 =====
# 共享页(172:8080) 与 AI 页(172:8787) 原本是跨域 iframe，父页无法改它们的样式。
# 这里把两页代理到工作台同源 /embed/share/、/embed/ai/，注入主题钩子，
# 由父页 postMessage 同步黑白主题（工作流页不参与）。
EMBED_LIGHT_CSS = """
<style id="cw-embed-style">
html[data-cw-theme="light"]{
  --bg:#f4f6fa;--bg-2:#eaf0f8;--panel:#ffffff;--panel-2:#f3f7fd;--line:#e1e7f1;
  --text:#151a24;--text-dim:#5a6474;--text-mute:#8a94a4;
  --shadow:0 10px 30px rgba(20,30,50,.10);
}
html[data-cw-theme="light"] body{
  background:radial-gradient(1200px 600px at 15% -10%,rgba(91,140,255,.10),transparent 60%),
             radial-gradient(900px 500px at 95% 0%,rgba(139,92,246,.08),transparent 60%),#f4f6fa;
  color:#151a24;
}
html[data-cw-theme="light"] .topbar{background:rgba(255,255,255,.86);border-bottom-color:#e5eaf2}
html[data-cw-theme="light"] ::-webkit-scrollbar-thumb{background:#c6d2e3}
html[data-cw-theme="light"] ::-webkit-scrollbar-thumb:hover{background:#b0bfd6}
html[data-cw-theme="light"] .icon-btn{background:#f1f5fb;border-color:#e1e7f1}
html[data-cw-theme="light"] .icon-btn:hover{background:#e8effa;border-color:#c9d6e8}
html[data-cw-theme="light"] .dropzone{border-color:#c2d0e5}
html[data-cw-theme="light"] .dropzone:hover{border-color:#9db6da}
html[data-cw-theme="light"] .file-card:hover{border-color:#b9c9e2}
html[data-cw-theme="light"] .chip:hover{border-color:#b9c9e2}
html[data-cw-theme="light"] .fc-badge{background:rgba(255,255,255,.86);border-color:#dfe6f0;color:#5a6474}
html[data-cw-theme="light"] .toast{background:#fff;border-color:#e1e7f1;color:#151a24}
html[data-cw-theme="light"] .toast.ok{color:#12804a;border-color:rgba(34,197,94,.45)}
html[data-cw-theme="light"] .toast.err{color:#b42318;border-color:rgba(239,68,68,.4)}
html[data-cw-theme="light"] .modal{background:rgba(20,28,44,.38)}
html[data-cw-theme="light"] .modal-box{background:#fff;border-color:#e1e7f1}
html[data-cw-theme="light"] .net-warn{background:rgba(245,158,11,.12);color:#8a5306}
html[data-cw-theme="light"] .net-badge.ok{color:#12804a}
html[data-cw-theme="light"] .net-badge.warn{color:#a5620a}
html[data-cw-theme="light"] .search,html[data-cw-theme="light"] .select,html[data-cw-theme="light"] .chat-input{background:#fff;border-color:#e1e7f1;color:#151a24}
html[data-cw-theme="light"] .lan-line{color:#5a6474}
</style>
"""

EMBED_THEME_JS = """
<script id="cw-embed-theme">
(function(){
  function setCwTheme(t){
    var d = (t==='dark');
    try{
      document.documentElement.setAttribute('data-cw-theme', d?'dark':'light');
      document.documentElement.style.colorScheme = d?'dark':'light';
      document.body.dataset.skin = d?'dark':'light';
    }catch(e){}
    var b=document.getElementById('skinBtn'); if(b) b.textContent = d?'☀️':'🌙';
  }
  window.setCwTheme=setCwTheme;
  try{
    var q=(location.search.match(/[?&]cwTheme=(dark|light)/)||[])[1];
    setCwTheme(q || 'light');
  }catch(e){}
  window.addEventListener('message', function(e){
    if(e && e.data && e.data.cwTheme) setCwTheme(e.data.cwTheme);
  });
})();
</script>
"""

EMBED_AI_EXTRA = '<style>#skinBtn{display:none!important}</style>'


def embed_patch(text, kind, html=True):
    """把第三方页面的资源/接口路径改到代理前缀，并注入主题钩子。"""
    prefix = "/embed/share" if kind == "share" else "/embed/ai"
    if kind == "share":
        text = text.replace('href="/styles.css', 'href="%s/styles.css' % prefix)
        text = text.replace('src="/app.js', 'src="%s/app.js' % prefix)
        text = text.replace('"/api/', '"%s/api/' % prefix)
        text = text.replace("'/api/", "'%s/api/" % prefix)
        text = text.replace('"/assets/', '"%s/assets/' % prefix)
        head = EMBED_LIGHT_CSS
        extra = ""
    else:
        text = text.replace('"/api/', '"%s/api/' % prefix)
        text = text.replace('"/history/', '"%s/history/' % prefix)
        text = text.replace('"/skills/', '"%s/skills/' % prefix)
        text = text.replace('"/assets/', '"%s/assets/' % prefix)
        text = text.replace("'/api/", "'%s/api/" % prefix)
        text = text.replace("'/history/", "'%s/history/" % prefix)
        text = text.replace("'/skills/", "'%s/skills/" % prefix)
        text = text.replace("'/assets/", "'%s/assets/" % prefix)
        head = ""
        extra = EMBED_AI_EXTRA
    if not html:
        return text                     # JS/CSS 只重写路径，不能注入 HTML
    if "</head>" in text:
        text = text.replace("</head>", head + EMBED_THEME_JS + extra + "</head>", 1)
    elif "</body>" in text:
        text = text.replace("</body>", head + EMBED_THEME_JS + extra + "</body>", 1)
    else:
        text += head + EMBED_THEME_JS + extra
    return text


# ============================ 画布（测试版） ============================
CANVAS_IMAGE_WF = DEFAULTS.get("canvas_image_workflow") or "画布-L2定帧-16x9-0.4MP.json"
CANVAS_VIDEO_WF = DEFAULTS.get("canvas_video_workflow") or "画布-L3视频-16x9-0.4MP-5s.json"
CANVAS_ASPECT = "16:9 (Widescreen)"
CANVAS_MP = 0.4
CANVAS_DURATION = 5
CANVAS_SAVE_CLASS = ("SaveImage", "SaveVideo", "VHS_VideoCombine")
# 一键全跑的后台接力状态（L2 → L3 → L4/L5）
_AUTOCHAIN = {"on": False, "stage": "idle", "error": ""}
_AUTOCHAIN_LOCK = threading.Lock()


def _canvas_wf_meta():
    """画布每层对应的工作流：文件、可改的节点号、参考图位数，前端抽屉里直接展示。"""
    out = {}
    for kind, wf in (("image", CANVAS_IMAGE_WF), ("video", CANVAS_VIDEO_WF)):
        caps = {}
        try:
            caps = REG.caps_of(wf) or {}
        except Exception:                        # noqa: BLE001
            caps = {}
        api = {}
        try:
            api = REG.base_prompt(wf) or {}
        except Exception:                        # noqa: BLE001
            api = {}
        save_node = next((nid for nid, n in api.items()
                          if n.get("class_type") in CANVAS_SAVE_CLASS), None)
        imgs = caps.get("images") or []
        out[kind] = {
            "file": wf,
            "ok": bool(caps.get("ok")),
            "kind": caps.get("kind") or "",
            "nodes": {
                "prompt": (caps.get("prompt") or [None])[0],
                "ref": imgs[0][0] if imgs else None,
                "size": caps.get("size_node"),
                "sampler": caps.get("sampler"),
                "duration": (caps.get("duration") or {}).get("node"),
                "save": save_node,
            },
            "ref_slots": len(imgs),
            "capacity": caps.get("image_capacity") or len(imgs),
            "aspect": CANVAS_ASPECT,
            "megapixels": CANVAS_MP,
            "duration_sec": CANVAS_DURATION if kind == "video" else None,
        }
    return out


def _canvas_node(nid):
    return CANVAS.node(nid)


# ===== 画布：任意工作流导入 =====
# 把 ComfyUI 的一张工作流拆成「输入节点（提示词 / 参考图）+ 工作流节点 + 输出节点」放进画布，
# 输出节点里能改画幅比例和像素，运行时就地改这张工作流的对应输入再提交。
CANVAS_WF_CACHE = {"at": 0.0, "rows": []}

_TEXT_TYPES = ("PrimitiveStringMultiline", "PrimitiveString", "CLIPTextEncode",
               "CLIPTextEncodeSDXL", "TextEncodeQwenImageEdit")
_REF_TYPES = ("LoadImage", "LoadImageMask", "LoadImageOutput")
_SAVE_IMAGE = ("SaveImage", "SaveAnimatedWEBP", "SaveAnimatedPNG")
_SAVE_VIDEO = ("SaveVideo", "VHS_VideoCombine", "SaveWEBM")


def _wf_rows(force=False):
    """ComfyUI 上的工作流清单（带书签标记）；30 秒缓存，避免每次都打 ComfyUI。"""
    if not force and time.time() - CANVAS_WF_CACHE["at"] < 30:
        return CANVAS_WF_CACHE["rows"]
    try:
        data = CLIENT.get("/api/userdata?dir=workflows")
        names = data if isinstance(data, list) else json.loads(data or "[]")
    except Exception:                            # noqa: BLE001
        names = sorted(REG.files)
    try:
        favs = set(REG.favorites() or [])
    except Exception:                            # noqa: BLE001
        favs = set()
    wdir = DEFAULTS["workflow_dir"]
    rows = [{"name": n, "fav": n in favs,
             "local": os.path.exists(os.path.join(wdir, n))}
            for n in sorted(names, key=lambda s: s.lower())]
    CANVAS_WF_CACHE["at"] = time.time()
    CANVAS_WF_CACHE["rows"] = rows
    return rows


def _wf_local(name):
    """确保工作流在本地有一份，并让 Registry 认它（不要求是书签）。"""
    path = REG.files.get(name) or os.path.join(DEFAULTS["workflow_dir"], name)
    if not os.path.exists(path) or os.path.getsize(path) < 200:
        enc = urllib.parse.quote("workflows/" + name, safe="")
        raw = CLIENT.get("/api/userdata/" + enc)
        blob = raw if isinstance(raw, bytes) else json.dumps(raw, ensure_ascii=False).encode("utf-8")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(blob)
    if not REG.files.get(name):
        REG.files[name] = path
        with REG._lock:
            REG.base.pop(name, None)
            REG.caps.pop(name, None)
            REG.errors.pop(name, None)
        if name not in REG.names:
            REG.names = sorted(list(REG.names) + [name])
    return path


def _wf_analyze(name):
    """解析一张工作流：提示词 / 参考图 / 输出 / 尺寸 / 时长 / 种子。"""
    path = _wf_local(name)
    with open(path, "r", encoding="utf-8-sig") as f:
        wf = json.load(f)
    nodes = {str(n.get("id")): n for n in (wf.get("nodes") or [])}
    texts, refs, saves = [], [], []
    for nid, n in nodes.items():
        t = str(n.get("type") or "")
        wv = n.get("widgets_values")
        title = str(n.get("title") or "")
        if t in _TEXT_TYPES:
            val = ""
            if isinstance(wv, list) and wv and isinstance(wv[0], str) and len(wv[0]) > 8:
                val = wv[0]
            elif isinstance(wv, str):
                val = wv
            if val:
                texts.append({"nid": nid, "type": t, "title": title or t,
                              "chars": len(val), "value": val})
        elif t in _REF_TYPES:
            refs.append({"nid": nid, "type": t, "title": title or t,
                         "value": (wv[0] if isinstance(wv, list) and wv else "")})
        elif t in _SAVE_IMAGE or t in _SAVE_VIDEO:
            saves.append({"nid": nid, "type": t,
                          "title": title or t,
                          "kind": "视频" if t in _SAVE_VIDEO else "图像",
                          "prefix": (wv[0] if isinstance(wv, list) and wv else "")})
    size = next((nid for nid, n in nodes.items() if n.get("type") == "ResolutionSelector"), None)
    if size is None:
        size = next((nid for nid, n in nodes.items()
                     if str(n.get("type") or "").startswith("Empty")), None)
    dur = None
    for nid, n in nodes.items():
        if n.get("type") == "PrimitiveFloat" and str(n.get("title") or "").lower().find("duration") >= 0:
            dur = nid
            break
    if dur is None:
        for nid, n in nodes.items():
            if n.get("type") == "PrimitiveFloat":
                dur = nid
                break
    seed = next((nid for nid, n in nodes.items()
                 if n.get("type") in ("RandomNoise", "KSampler", "KSamplerAdvanced")), None)
    kind = "视频" if any(s["kind"] == "视频" for s in saves) else "图像"
    return {"file": name, "kind": kind, "nodes": len(nodes), "texts": texts,
            "refs": refs, "saves": saves, "size": size, "duration": dur, "seed": seed}


def _canvas_layer_w():
    data = CANVAS.get()
    if not any(l["id"] == "W" for l in data["layers"]):
        data["layers"].append({"id": "W", "name": "工作流", "en": "WORKFLOW",
                               "budget": [0, 40], "constraint": "一张工作流一组，输入接上游产出",
                               "note": "从 ComfyUI 拉进来的任意工作流"})
    return data


def canvas_import_workflow(name, force_new=False):
    """把工作流放进当前画布：工作流节点 + 提示词/参考图输入 + 保存输出。"""
    name = (name or "").strip()
    if not name:
        raise ComfyError(400, "缺少工作流名")
    info = _wf_analyze(name)
    data = _canvas_layer_w()
    tag = uuid.uuid4().hex[:6]
    base_x, base_y = 2600, 60
    if data["nodes"]:
        base_y = max((n.get("y", 0) + n.get("h", 168) for n in data["nodes"]), default=0) + 120
    block_id = "wf_" + tag
    title = re.sub(r"_000\d+_?$", "", os.path.splitext(name)[0]).replace("_", " ")
    title = title.replace("MiniMaxH3", "MiniMax H3")
    inputs = len(info["texts"]) + len(info["refs"])
    sub = "%s · %d 节点 → 输入 %d / 输出 %d" % (info["kind"], info["nodes"], inputs, len(info["saves"]))
    nodes, links = [], []

    nodes.append({"id": block_id, "layer": "W", "kind": "wfblock", "title": title, "sub": sub,
                  "x": base_x, "y": base_y, "w": 250, "h": 178, "status": "idle", "prompt": "",
                  "img": None, "run": None, "badge": info["kind"], "budget_note": "",
                  "template": "导入工作流",
                  "wf": {"file": name, "kind": info["kind"], "size": info["size"],
                         "duration": info["duration"], "seed": info["seed"],
                         "saves": [{"nid": s["nid"], "type": s["type"], "kind": s["kind"]} for s in info["saves"]]}})

    ty = base_y
    for i, t in enumerate(info["texts"][:4]):
        nid = "tx_%s_%s" % (tag, t["nid"])
        nodes.append({"id": nid, "layer": "W", "kind": "text", "title": t["title"][:22],
                      "sub": "提示词 · %d 字" % t["chars"], "x": base_x - 300, "y": ty,
                      "w": 270, "h": 168, "status": "idle", "prompt": t["value"],
                      "badge": "文本", "template": "工作流输入",
                      "wf_field": {"file": name, "nid": t["nid"], "type": t["type"], "slot": "text"}})
        links.append({"from": nid, "to": block_id, "kind": "text"})
        ty += 186

    ry = ty
    for i, r in enumerate(info["refs"][:4]):
        nid = "rf_%s_%s" % (tag, r["nid"])
        nodes.append({"id": nid, "layer": "W", "kind": "ref", "title": "参考图 · " + r["title"][:16],
                      "sub": "LoadImage #%s" % r["nid"], "x": base_x - 300, "y": ry,
                      "w": 270, "h": 176, "status": "idle", "prompt": "",
                      "imgs": [], "badge": "参考图", "template": "工作流输入",
                      "wf_field": {"file": name, "nid": r["nid"], "type": r["type"], "slot": "image"}})
        links.append({"from": nid, "to": block_id, "kind": "image"})
        ry += 194

    s = info["saves"][0] if info["saves"] else None
    if s:
        sid = "sv_" + tag
        nodes.append({"id": sid, "layer": "W", "kind": "save", "title": "输出 · " + s["title"][:16],
                      "sub": s["type"], "x": base_x + 300, "y": base_y, "w": 246, "h": 190,
                      "status": "idle", "prompt": "", "badge": s["kind"], "template": "输出节点",
                      "aspect": CANVAS_ASPECT, "megapixels": CANVAS_MP,
                      "duration": CANVAS_DURATION if info["kind"] == "视频" else None,
                      "save_prefix": "canvas_" + tag,
                      "wf_field": {"file": name, "nid": s["nid"], "type": s["type"],
                                   "slot": "save", "kind": s["kind"]}})
        links.append({"from": block_id, "to": sid, "kind": "data"})

    CANVAS.add_nodes(nodes, links)
    data["imported"].append({"file": name, "block": block_id, "at": time.time(),
                             "kind": info["kind"], "inputs": inputs})
    CANVAS.save()
    return {"ok": True, "imported": name, "block": block_id, "nodes": len(nodes),
            "info": {k: info[k] for k in ("kind", "nodes", "size", "duration")},
            "inputs": [{"id": n["id"], "kind": n["kind"], "title": n["title"]} for n in nodes]}


def _canvas_wf_inputs(block_id):
    """工作流节点的输入：提示词、参考图、输出设置。"""
    data = CANVAS.get()
    ups = [l["from"] for l in data["links"] if l["to"] == block_id]
    texts, imgs, save = [], [], None
    for uid in ups:
        n = _canvas_node(uid)
        if not n:
            continue
        if n.get("kind") == "text" and (n.get("prompt") or "").strip():
            texts.append(((n.get("wf_field") or {}).get("nid"), n["prompt"]))
        elif n.get("kind") == "ref":
            for it in (n.get("imgs") or []):
                if isinstance(it, dict) and it.get("filename"):
                    imgs.append(it["filename"])
                elif isinstance(it, str) and it:
                    imgs.append(it)
        elif n.get("kind") == "save":
            save = n
    if save is None:                      # 输出节点在画布上是下游，往 from==block 的方向找
        for l in data["links"]:
            if l.get("from") == block_id:
                dn = _canvas_node(l.get("to"))
                if dn and dn.get("kind") == "save":
                    save = dn
                    break
    return texts, imgs, save


def canvas_run_wf(block_id):
    """按画布上的输入改这张工作流的对应节点，再提交。"""
    n = _canvas_node(block_id)
    if not n or n.get("kind") != "wfblock":
        raise ComfyError(404, "不是工作流节点：%s" % block_id)
    if n.get("status") in ("queued", "running"):
        raise ComfyError(400, "这张工作流正在跑，先等它结束")
    meta = n.get("wf") or {}
    file = meta.get("file")
    texts, imgs, save = _canvas_wf_inputs(block_id)
    if not texts and not imgs:
        raise ComfyError(400, "工作流没有可用的提示词或参考图，先连上输入节点")
    aspect = (save or {}).get("aspect") or CANVAS_ASPECT
    mp = (save or {}).get("megapixels") or CANVAS_MP
    dur = (save or {}).get("duration")
    prefix = (save or {}).get("save_prefix") or ("canvas_" + block_id)
    _wf_local(file)                       # 服务重启后 Registry 里可能没有这张（非书签）工作流
    api = REG.base_prompt(file)
    for nid, val in texts:
        nd = api.get(str(nid))
        if not nd:
            continue
        for k in ("value", "text", "text_g", "prompt"):
            if k in nd.get("inputs", {}) and isinstance(nd["inputs"][k], str):
                nd["inputs"][k] = val
                break
    if imgs:
        refs = [x for x in (_canvas_node(l["from"]) for l in CANVAS.get()["links"]
                            if l["to"] == block_id) if x and x.get("kind") == "ref"]
        slots = []
        for r in refs:
            f = (r.get("wf_field") or {}).get("nid")
            if f:
                slots.append(str(f))
        for i, fn in enumerate(imgs):
            if i < len(slots) and str(slots[i]) in api:
                api[str(slots[i])]["inputs"]["image"] = fn
            else:
                for sid in slots:
                    if str(sid) in api:
                        api[str(sid)]["inputs"]["image"] = fn
                        break
    size = str(meta.get("size") or "")
    if size and size in api:
        ins = api[size]["inputs"]
        if "aspect_ratio" in ins:
            ins["aspect_ratio"] = aspect
        if "megapixels" in ins:
            ins["megapixels"] = float(mp)
        if "width" in ins and isinstance(ins["width"], int):
            ins["width"] = max(64, int(round((float(mp) * 1e6) ** 0.5 * 4 / 3 / 8) * 8))
        if "height" in ins and isinstance(ins["height"], int):
            ins["height"] = max(64, int(round((float(mp) * 1e6) / max(1, ins.get("width", 1)) / 8) * 8))
    dur_node = str(meta.get("duration") or "")
    if dur and dur_node and dur_node in api:
        for k in ("value", "float", "number"):
            if k in api[dur_node]["inputs"]:
                api[dur_node]["inputs"][k] = float(dur)
                break
    for s in (meta.get("saves") or []):
        nd = api.get(str(s["nid"]))
        if nd and "filename_prefix" in nd.get("inputs", {}):
            nd["inputs"]["filename_prefix"] = prefix
    res = _canvas_wf_submit(api)
    if res.get("node_errors"):
        raise ComfyError(200, json.dumps(res["node_errors"], ensure_ascii=False))
    pid = res["prompt_id"]
    st = {"id": pid, "prompt_id": pid, "workflow": file,
          "prompt": (texts[0][1][:200] if texts else ""), "aspect": aspect,
          "megapixels": mp, "status": "queued", "created": time.time(),
          "files": [], "origin": "canvas", "images": imgs,
          "kind": "视频" if meta.get("kind") == "视频" else "",
          "duration": (float(dur) if dur else None)}
    STORE.add(st)
    threading.Thread(target=watch, args=(pid,), daemon=True).start()
    n["status"] = "queued"
    n["run"] = {"pid": pid, "workflow": file, "images": imgs, "at": time.time()}
    n["result"] = None
    n["error"] = ""
    CANVAS.save()
    return {"ok": True, "node": n, "pid": pid, "workflow": file}


def _canvas_wf_submit(api):
    """提交工作流。ComfyUI 正在加载大模型时 /api/prompt 可能几十秒不回包，
    这时用 client_id 去队列/历史里把 prompt_id 找回来，别当成失败。"""
    cid = uuid.uuid4().hex
    try:
        return CLIENT.submit(api, client_id=cid)
    except TimeoutError:
        for _ in range(12):
            pid = _canvas_wf_find(cid)
            if pid:
                return {"prompt_id": pid, "number": 0, "node_errors": {}}
            time.sleep(5)
        raise


def _canvas_wf_find(cid):
    """按 client_id 在 ComfyUI 队列和历史里找 prompt_id。"""
    try:
        q = CLIENT.get("/api/queue") or {}
    except Exception:                        # noqa: BLE001
        q = {}
    for key in ("queue_running", "queue_pending"):
        for it in (q.get(key) or []):
            try:
                extra = it[3] if len(it) > 3 else {}
                if isinstance(extra, dict) and extra.get("client_id") == cid:
                    return it[1]
            except Exception:                # noqa: BLE001
                continue
    try:
        hist = CLIENT.get("/api/history?max_items=20") or {}
    except Exception:                        # noqa: BLE001
        hist = {}
    for pid, entry in (hist or {}).items():
        pr = entry.get("prompt") if isinstance(entry, dict) else None
        if isinstance(pr, list) and len(pr) > 3 and isinstance(pr[3], dict) \
                and pr[3].get("client_id") == cid:
            return pid
    return None


def canvas_add_node(kind, x=None, y=None):
    """画布里手动加节点：参考图 / 文本框（对应 ComfyUI 里的 LoadImage、文本节点）。"""
    kind = (kind or "").strip()
    if kind not in ("ref", "text"):
        raise ComfyError(400, "只支持新增参考图或文本框")
    tid = uuid.uuid4().hex[:6]
    data = CANVAS.get()
    if x is None:
        x = 120 + 20 * (len(data["nodes"]) % 6)
    if y is None:
        y = max((n.get("y", 0) + n.get("h", 168) for n in data["nodes"]), default=0) + 90
    if kind == "ref":
        n = {"id": "rf_" + tid, "layer": "W" if any(l["id"] == "W" for l in data["layers"]) else "L0",
             "kind": "ref", "title": "参考图", "sub": "上传一张图当输入", "x": x, "y": y,
             "w": 256, "h": 176, "status": "idle", "prompt": "", "imgs": [],
             "badge": "参考图", "template": "手动添加"}
    else:
        n = {"id": "tx_" + tid, "layer": "W" if any(l["id"] == "W" for l in data["layers"]) else "L1",
             "kind": "text", "title": "文本框", "sub": "写提示词，可拖到工作流上", "x": x, "y": y,
             "w": 270, "h": 168, "status": "idle", "prompt": "",
             "badge": "文本", "template": "手动添加"}
    CANVAS.add_nodes([n])
    return {"ok": True, "node": n}


def _canvas_imgs(nid):
    """节点上挂的参考图，返回 ComfyUI 文件名列表（丢掉空位）。"""
    n = _canvas_node(nid) or {}
    out = []
    for it in (n.get("imgs") or []):
        if isinstance(it, dict) and it.get("filename"):
            out.append(it["filename"])
        elif isinstance(it, str) and it:
            out.append(it)
    return out


def _canvas_item(pid):
    return next((i for i in STORE.items if i.get("prompt_id") == pid), None)


def _canvas_upload(pid):
    """把某个任务产出的图搬到 ComfyUI input，返回可直接填 LoadImage 的文件名。"""
    item = _canvas_item(pid) or {}
    files = [f for f in (item.get("files") or []) if f.get("filename")]
    if not files:
        raise ComfyError(404, "任务 %s 还没有产出文件" % pid)
    f = files[0]
    q = urllib.parse.urlencode({"filename": f["filename"],
                                "subfolder": f.get("subfolder") or "",
                                "type": f.get("type") or "output"})
    raw = CLIENT.get("/api/view?" + q)
    fd, tmp = tempfile.mkstemp(suffix=os.path.splitext(f["filename"])[1] or ".png")
    with os.fdopen(fd, "wb") as fh:
        fh.write(raw)
    try:
        return CLIENT.upload_image(tmp)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _canvas_ref_images(n):
    """按层决定参考图：定帧=产品多视角+风格卡，视频=上游定帧成品（不足则用产品图）。"""
    kind = n.get("kind")
    picked = []
    if kind == "video":
        ups = [l["from"] for l in CANVAS.get()["links"] if l["to"] == n["id"]]
        for uid in ups:
            u = _canvas_node(uid) or {}
            if u.get("status") == "done" and u.get("result"):
                try:
                    picked.append(_canvas_upload(u["result"]))
                except ComfyError:
                    pass
            if len(picked) >= 1:
                break
    if not picked:
        data = CANVAS.get()
        order = ["a_product"] + [x["id"] for x in data["nodes"]
                                 if x["layer"] == "L0" and x["id"] != "a_product"]
        for nid in order:
            picked.extend(_canvas_imgs(nid))
            if len(picked) >= (1 if kind == "video" else 4):
                break
    return picked[:1] if kind == "video" else picked[:4]


def _canvas_status(n):
    """合并 STORE 里的任务进度，回来就写进节点。"""
    run = n.get("run") or {}
    pid = run.get("pid")
    if n.get("status") not in ("queued", "running") or not pid:
        return n
    try:
        st = job_status(pid)
    except Exception:                        # noqa: BLE001
        return n
    if st["status"] == "running":
        n["status"] = "running"
    if st["status"] in ("done", "error"):
        n["status"] = st["status"]
        n["result"] = pid if st["status"] == "done" else None
        n["error"] = st.get("message") or ""
        n["files"] = st.get("files") or []
        CANVAS.save()
    return n


def _canvas_public():
    data = CANVAS.get()
    counts = {}
    for n in data["nodes"]:
        counts[n["layer"]] = counts.get(n["layer"], 0) + 1
    layers = []
    for L in data["layers"]:
        used = counts.get(L["id"], 0)
        lo, hi = L["budget"]
        layers.append(dict(L, used=used,
                           state="high" if used > hi else ("low" if used < lo else "ok")))
    nodes = []
    for n in data["nodes"]:
        _canvas_status(n)                    # 直接改原对象，状态才会写回 canvas.json
        nodes.append(dict(n))
    return {"ok": True, "meta": data["meta"], "layers": layers,
            "nodes": nodes, "links": data["links"],
            "canvas": {"id": data.get("id"), "name": data.get("name")},
            "canvases": CANVAS.list_canvases(),
            "imported": data.get("imported") or [],
            "workflow_rows": _wf_rows(),
            "workflows": {"image": CANVAS_IMAGE_WF, "video": CANVAS_VIDEO_WF},
            "wf_map": _canvas_wf_meta(),
            "autochain": dict(_AUTOCHAIN),
            "params": {"aspect": CANVAS_ASPECT, "megapixels": CANVAS_MP,
                       "duration": CANVAS_DURATION}}


def _canvas_wait_idle(layer, kinds, timeout=7200, poll=4):
    """等某一层的图/视频都跑完（done / failed 都算结束）。"""
    t0 = time.time()
    while time.time() - t0 < timeout:
        nodes = CANVAS.get()["nodes"]
        left = [n for n in nodes if n.get("layer") == layer
                and n.get("kind") in kinds
                and n.get("status") not in ("done", "failed", None)]
        if not left:
            return True
        time.sleep(poll)
    return False


def _canvas_submit_layer(layer, kinds):
    out, errs = [], []
    for n in CANVAS.get()["nodes"]:
        if n.get("layer") != layer or n.get("kind") not in kinds:
            continue
        if n.get("status") in ("done", "queued", "running"):
            continue
        try:
            canvas_run(n["id"], force=True)
            out.append(n["id"])
        except ComfyError as e:
            errs.append({"id": n["id"], "error": str(e)})
    return out, errs


def canvas_run_all(force=False):
    """一键全跑：L2 定帧 → 等跑完 → L3 视频 → 等跑完 → L4/L5 时间线占位。"""
    with _AUTOCHAIN_LOCK:
        if _AUTOCHAIN["on"]:
            return {"ok": True, "already": True, "stage": _AUTOCHAIN["stage"]}
        _AUTOCHAIN["on"] = True
        _AUTOCHAIN["stage"] = "L2"
    first = canvas_run_batch("L2", force=force)

    def worker():
        try:
            if _canvas_wait_idle("L2", ("keyframe",)):
                _AUTOCHAIN["stage"] = "L3"
                _canvas_submit_layer("L3", ("video",))
                if _canvas_wait_idle("L3", ("video",)):
                    _AUTOCHAIN["stage"] = "L4/L5"
                    for nid in ("e_v1", "e_v2", "e_final", "m_bgm", "m_sync"):
                        try:
                            canvas_run(nid, force=True)
                        except ComfyError:
                            pass
            _AUTOCHAIN["stage"] = "done"
        except Exception as e:  # 后台线程不能把异常抛给前端
            _AUTOCHAIN["error"] = str(e)
            _AUTOCHAIN["stage"] = "error"
        finally:
            _AUTOCHAIN["on"] = False

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True, "submitted": first.get("submitted", []),
            "failed": first.get("failed", []), "autochain": True}


def canvas_run_batch(layer=None, force=False):
    """整层跑：先 L2 定帧，全部完成后才轮到 L3 视频（视频要拿上游成品当首帧）。"""
    data = CANVAS.get()
    nodes = data["nodes"]
    order = [layer] if layer else ["L2", "L3"]
    submitted, skipped, failed = [], [], []
    for lay in order:
        todo = [n for n in nodes if n.get("layer") == lay
                and n.get("kind") in ("keyframe", "video")]
        if not todo:
            continue
        if lay == "L3":
            left = [n for n in nodes if n.get("layer") == "L2"
                    and n.get("kind") == "keyframe" and n.get("status") != "done"]
            if left and not force:
                skipped.append({"layer": lay, "reason": "L2 还有 %d 个定帧没完成" % len(left)})
                break
        for n in todo:
            if n.get("status") in ("queued", "running"):
                skipped.append({"id": n["id"], "reason": "正在跑"})
                continue
            if n.get("status") == "done" and not force:
                skipped.append({"id": n["id"], "reason": "已完成"})
                continue
            try:
                canvas_run(n["id"], force=force)
                submitted.append(n["id"])
            except ComfyError as e:
                failed.append({"id": n["id"], "error": str(e)})
        if lay == "L2":
            left = [n for n in nodes if n.get("layer") == "L2"
                    and n.get("kind") == "keyframe" and n.get("status") != "done"]
            if left and not force:
                skipped.append({"layer": "L3", "reason": "等 L2 定帧跑完再提交视频"})
                break
    return {"ok": True, "submitted": submitted, "skipped": skipped, "failed": failed}


def canvas_run(nid, force=False):
    n = _canvas_node(nid)
    if not n:
        raise ComfyError(404, "节点不存在：%s" % nid)
    if n.get("status") in ("queued", "running"):
        raise ComfyError(400, "节点正在生成中，先等它跑完")
    kind = n.get("kind")
    if kind == "wfblock":
        return canvas_run_wf(nid)
    if kind in ("asset", "script", "text", "ref", "save"):
        raise ComfyError(400, "输入 / 输出节点本身不生成，运行它所属的工作流节点即可")
    if kind in ("edit", "audio"):
        # ComfyUI 侧没有剪辑/配乐节点，这里只做时间线占位，不谎称出片。
        n["status"] = "done"
        n["simulated"] = True
        n["result"] = None
        n["finished"] = time.time()
        CANVAS.save()
        return {"ok": True, "node": n, "simulated": True,
                "message": "剪辑/配乐层为本地时间线模拟，未调用 ComfyUI"}
    imgs = _canvas_ref_images(n)
    if not imgs:
        raise ComfyError(400, "节点没有可用参考图，请先在详情面板上传")
    wf = CANVAS_VIDEO_WF if kind == "video" else CANVAS_IMAGE_WF
    prompt = (n.get("prompt") or "").strip() or n.get("title") or "产品 TVC 定帧"
    pid = submit_one(
        workflow=wf, text=prompt, images=imgs, aspect=CANVAS_ASPECT, megapixels=CANVAS_MP,
        width=None, height=None, seed=None, lora=None, prefix="canvas_" + nid,
        origin="canvas", duration=CANVAS_DURATION if kind == "video" else None,
    )
    n["status"] = "queued"
    n["run"] = {"pid": pid, "workflow": wf, "images": imgs, "at": time.time()}
    n["result"] = None
    n["error"] = ""
    n["simulated"] = False
    CANVAS.save()
    return {"ok": True, "node": n, "pid": pid, "workflow": wf}


class Handler(BaseHTTPRequestHandler):
    server_version = "ComfyWorkbench/2.0"

    def log_message(self, fmt, *args):
        pass

    # ---------- 跨域（线上页面直连本机后端时用） ----------
    def _cors(self):
        origin = self.headers.get("Origin")
        if not origin:
            return
        allow = DEFAULTS.get("cors") or ""
        if allow and allow != "*":
            if origin not in [x.strip() for x in allow.split(",") if x.strip()]:
                return
        self.send_header("Access-Control-Allow-Origin", origin)
        self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Access-Control-Allow-Headers",
                         "Content-Type, X-CW-Token, Range, Access-Control-Request-Private-Network")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        # Chrome 的 Private Network Access：公网 https 页面访问 127.0.0.1 需要显式放行
        self.send_header("Access-Control-Allow-Private-Network", "true")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ---------- 输出 ----------
    def _json(self, obj, code=200, cookie=None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._cors()
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _bytes(self, data, ctype="application/octet-stream", cache="no-store"):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        # 页面本身不缓存：改完 index.html 直接刷新就能看到新版本
        self.send_header("Cache-Control", cache)
        self._cors()
        self.end_headers()
        self.wfile.write(data)

    def _serve_update_file(self, q):
        name = clean_update_filename((q.get("name") or [""])[0])
        if not name:
            return self._json({"error": "缺少文件名"}, 400)
        path = os.path.join(UPDATE_FILES_DIR, name)
        if not os.path.isfile(path):
            return self._json({"error": "文件不存在"}, 404)
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        rng = (self.headers.get("Range") or "").strip()
        start, end = 0, size - 1
        code = 200
        m = re.match(r"^bytes=(\d*)-(\d*)$", rng)
        if m and size:
            start = int(m.group(1) or 0)
            if m.group(2):
                end = int(m.group(2))
            end = min(end, size - 1)
            if start >= size:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.send_header("Content-Length", "0")
                self._cors()
                self.end_headers()
                return
            code = 206
        length = max(0, end - start + 1)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Disposition",
                         "inline; filename*=UTF-8''" + urllib.parse.quote(name))
        self.send_header("Cache-Control", "private, max-age=604800")
        self._cors()
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    # ---------- 原版 ComfyUI 反代（给「工作流控制」页用） ----------
    def _redirect(self, to):
        self.send_response(302)
        self.send_header("Location", to)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _proxy_comfy(self, method="GET"):
        """把 /comfy/... 透传给 ComfyUI，并代填 Basic Auth（iframe 里不用再弹认证框）。"""
        rest = self.path[len("/comfy"):]           # 保留 path + query
        if not rest.startswith("/"):
            rest = "/" + rest
        url = DEFAULTS["server"].rstrip("/") + rest
        hdrs = {"Authorization": "Basic " + base64.b64encode(
            f"{DEFAULTS['user']}:{DEFAULTS['password']}".encode()).decode()}
        for h in ("Accept", "Content-Type", "Range", "If-None-Match"):
            v = self.headers.get(h)
            if v:
                hdrs[h] = v
        body = None
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            n = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(n) if n else b""
        req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                data, code, hd = r.read(), r.status, r.headers
        except urllib.error.HTTPError as e:
            data, code, hd = e.read(), e.code, e.headers
        ctype = hd.get("Content-Type") or "application/octet-stream"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        # HEAD 请求不写 body
        if method != "HEAD":
            self.wfile.write(data)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b"{}"

    def _payload(self):
        try:
            return json.loads(self._body().decode("utf-8") or "{}")
        except Exception:                        # noqa: BLE001
            return {}

    # ---------- 登录 ----------
    def _login(self):
        p = self._payload()
        user = (p.get("username") or "").strip()
        pwd = p.get("password") or ""
        server = (p.get("server") or DEFAULTS["server"]).strip()
        if not user or not pwd:
            return self._json({"error": "请填写用户名和密码", "need_login": True}, 400)
        if not server.startswith(("http://", "https://")):
            server = "http://" + server
        try:
            ok, meta = verify_credentials(user, pwd, server, timeout=15)
        except ComfyError as e:
            if e.status in (401, 403):
                return self._json({"error": "账号或密码不正确（ComfyUI 返回 401）"}, 401)
            if e.status == 0:
                return self._json({"error": f"连不上 {server}：{e.body}"}, 502)
            return self._json({"error": f"ComfyUI 返回 {e.status}：{e.body[:200]}"}, 502)
        except Exception as e:                   # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

        apply_creds(user, pwd)
        _save_auth({"server": meta["server"], "username": user,
                    "password": pwd, "verified": time.time()})
        tok = new_session(user)
        cookie = f"{COOKIE}={tok}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; SameSite=Lax"
        return self._json({"ok": True, "user": user, "meta": meta, "token": tok},
                          cookie=cookie)

    # ---------- 鉴权 ----------
    OPEN_PATHS = ("/api/login", "/api/login/status", "/api/logout")

    def _guard(self):
        """未登录时直接回 401；返回 True 表示放行"""
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        if session_of(self.headers, query):
            return True
        self._json({"error": "未登录或登录已失效", "need_login": True}, 401)
        return False

    def _origin(self):
        """提交方 IP，用于在工作台里区分是哪台电脑发起的"""
        fwd = (self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        return fwd or (self.client_address[0] if self.client_address else "")

    # ---------- 内嵌代理：共享页 / AI 页（同源化 + 主题注入） ----------
    def _proxy_embed(self, method):
        path = urllib.parse.urlparse(self.path).path
        kind = "share" if path.startswith("/embed/share") else "ai"
        prefix = "/embed/share" if kind == "share" else "/embed/ai"
        base = ((SHARE_BASE if kind == "share" else AI_BASE) or "").rstrip("/")
        if not base:
            return self._json({"error": "未配置上游地址"}, 502)

        rest = self.path[len(prefix):] or "/"
        if not rest.startswith("/"):
            rest = "/" + rest
        u = urllib.parse.urlsplit(base + rest)
        target = u.path + ("?" + u.query if u.query else "")

        fwd = []
        for k, v in self.headers.items():
            lk = k.lower()
            if lk in ("host", "connection", "content-length", "accept-encoding",
                      "origin", "referer", "cookie"):
                continue
            fwd.append((k, v))
        length = int(self.headers.get("Content-Length") or 0)

        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=300)
        try:
            conn.putrequest(method, target, skip_accept_encoding=True)
            for k, v in fwd:
                conn.putheader(k, v)
            if length:
                conn.putheader("Content-Length", str(length))
            conn.endheaders()
            if length and method in ("POST", "PUT", "PATCH", "DELETE"):
                left = length
                while left > 0:
                    b = self.rfile.read(min(65536, left))
                    if not b:
                        break
                    conn.send(b)
                    left -= len(b)

            r = conn.getresponse()
            ctype = r.getheader("Content-Type") or ""
            rewrite = method != "HEAD" and ("text/html" in ctype or "javascript" in ctype)
            data = None
            if rewrite:
                raw = r.read().decode("utf-8", "replace")
                data = embed_patch(raw, kind, "text/html" in ctype).encode("utf-8")

            self.send_response(r.status)
            for h in ("Content-Type", "Content-Disposition", "Accept-Ranges",
                      "Content-Range", "Last-Modified", "ETag"):
                v = r.getheader(h)
                if v:
                    self.send_header(h, v)
            loc = r.getheader("Location")
            if loc:
                if loc.startswith(base):
                    loc = prefix + loc[len(base):]
                self.send_header("Location", loc)
            self.send_header("Cache-Control", "no-store")
            if data is not None:
                self.send_header("Content-Length", str(len(data)))
            else:
                cl = r.getheader("Content-Length")
                if cl and "text/event-stream" not in ctype:
                    self.send_header("Content-Length", cl)
                else:
                    self.send_header("Connection", "close")
                    if "text/event-stream" in ctype:
                        self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            if method == "HEAD":
                return
            if data is not None:
                self.wfile.write(data)
                return
            while True:
                b = r.read1(65536)
                if not b:
                    break
                self.wfile.write(b)
                self.wfile.flush()
        except Exception as e:                                   # noqa: BLE001
            try:
                self._json({"error": "内嵌页代理失败：%s" % e}, 502)
            except Exception:
                pass
        finally:
            try:
                conn.close()
            except Exception:
                pass

    # ---------- GET ----------
    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        try:
            if path == "/comfy":
                return self._redirect("/comfy/")
            if path.startswith("/comfy/"):
                return self._proxy_comfy("GET")

            if path in ("/embed/share", "/embed/ai"):
                return self._redirect(path + "/")
            if path.startswith("/embed/share/") or path.startswith("/embed/ai/"):
                return self._proxy_embed("GET")

            if path in ("/", "/index.html"):
                with open(os.path.join(HERE, "index.html"), "rb") as f:
                    return self._bytes(f.read(), "text/html; charset=utf-8")

            if path == "/api/login/status":
                sess = session_of(self.headers)
                info = {
                    "authed": bool(sess),
                    "user": (sess or {}).get("user"),
                    "server": DEFAULTS["server"],
                    "default_user": DEFAULTS["user"],
                    "probe": probe_server(),
                }
                if sess:
                    try:
                        _, meta = verify_credentials(DEFAULTS["user"], DEFAULTS["password"], timeout=8)
                        info.update({"online": True, "meta": meta})
                    except Exception as e:                       # noqa: BLE001
                        info.update({"online": False, "error": str(e)})
                return self._json(info)

            if path.startswith("/api/") and path not in self.OPEN_PATHS:
                if not self._guard():
                    return

            if path == "/api/state":
                vids = [n for n in (DEFAULTS.get("video_workflows") or [])
                        if n in REG.names and REG.caps_of(n).get("ok")]
                # 没配上的视频流程，退而用探测出来是「视频」的流程
                if not vids:
                    vids = [n for n in REG.names
                            if REG.caps_of(n).get("ok") and REG.caps_of(n).get("kind") == "视频"]
                return self._json({
                    "items": STORE.items,
                    "favorites": FAV.items,
                    "library_policy": {
                        "keep_today": True,
                        "max_items": DEFAULTS.get("library_max_items"),
                        "cleanup_hours": DEFAULTS.get("library_cleanup_hours"),
                        "enabled": bool(DEFAULTS.get("library_cleanup_enabled", True)),
                    },
                    "jobs": STORE.jobs,
                    "ratios": RATIOS,
                    "server": DEFAULTS["server"],
                    "workflows": REG.summary() if REG.names else [],
                    "default_workflow": DEFAULTS["default_workflow"],
                    "video_workflows": vids,
                    "video_duration": DEFAULTS.get("video_duration"),
                    "share_server": SHARE_BASE,
                    "ai_server": AI_BASE,
                    "only_favorites": bool(DEFAULTS.get("only_favorites", True)),
                })

            if path == "/api/favorites":
                return self._json({"items": FAV.items})

            if path == "/api/presets":
                return self._json({"items": PRESETS.items,
                                   "official": sum(1 for i in PRESETS.items if i["source"] == "official"),
                                   "custom": sum(1 for i in PRESETS.items if i["source"] == "custom")})

            # ---- 画布（测试版） ----
            if path == "/api/canvas":
                try:
                    return self._json(_canvas_public())
                except Exception as e:           # noqa: BLE001
                    return self._json({"ok": False, "error": str(e)}, 500)

            if path == "/api/updates":
                return self._json({"items": UPDATES.items})

            if path == "/api/update-file":
                return self._serve_update_file(q)

            if path == "/api/ai/state":
                return self._json(probe_ai())

            if path == "/api/notice":
                return self._json(load_notice())

            if path == "/api/workflows":
                return self._json({"workflows": REG.summary()})

            # ---- 文档库 ----
            if path == "/api/docs":
                return self._json({"items": DOCS.items})

            if path == "/api/doc":
                did = (q.get("id") or [""])[0]
                if not did:
                    return self._json({"error": "missing id"}, 400)
                try:
                    return self._json(DOCS.content(did))
                except KeyError:
                    return self._json({"error": "文档不存在"}, 404)
                except FileNotFoundError as e:
                    return self._json({"error": f"原文件丢失：{e}"}, 404)

            if path == "/api/doc/raw":
                did = (q.get("id") or [""])[0]
                if not did:
                    return self._json({"error": "missing id"}, 400)
                try:
                    fp, it = DOCS.raw_path(did)
                except KeyError:
                    return self._json({"error": "文档不存在"}, 404)
                with open(fp, "rb") as f:
                    data = f.read()
                ctype = mimetypes.guess_type(it["name"])[0] or "application/octet-stream"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Disposition",
                                 "attachment; filename*=UTF-8''"
                                 + urllib.parse.quote(it["name"]))
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/img":
                fn = (q.get("filename") or [""])[0]
                sub = (q.get("subfolder") or [""])[0]
                typ = (q.get("type") or ["output"])[0]
                thumb = (q.get("thumb") or [""])[0] in ("1", "true", "yes")
                if not fn:
                    return self._json({"error": "missing filename"}, 400)
                if thumb and not re.search(r"\.(mp4|webm|mov|mkv|m4v|gif)$", fn, re.I):
                    key = hashlib.sha1(f"{fn}|{sub}|{typ}|webp60".encode()).hexdigest()
                    fp = os.path.join(THUMB_DIR, key)
                    data = None
                    if os.path.exists(fp):
                        with open(fp, "rb") as f:
                            data = f.read()
                    if not data:
                        data = CLIENT.get("/api/view?" + urllib.parse.urlencode(
                            {"filename": fn, "subfolder": sub, "type": typ,
                             "preview": "webp;60"}))
                        try:
                            tmp = fp + "." + uuid.uuid4().hex
                            with open(tmp, "wb") as f:
                                f.write(data)
                            os.replace(tmp, fp)
                        except Exception:            # noqa: BLE001
                            pass
                    ctype = "image/webp" if data[:4] == b"RIFF" else (
                        "image/png" if data[:4] == b"\x89PNG" else "image/jpeg")
                    self.send_response(200)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Cache-Control", "public, max-age=604800")
                    self._cors()
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(data)
                    return
                data = CLIENT.get("/api/view?" + urllib.parse.urlencode(
                    {"filename": fn, "subfolder": sub, "type": typ}))
                ctype = mimetypes.guess_type(fn)[0] or "image/png"
                # 视频要能拖动进度：支持 Range（浏览器播 mp4 会先发 bytes=0-）
                rng = (self.headers.get("Range") or "").strip()
                total = len(data)
                if rng.startswith("bytes=") and total:
                    part = rng[6:].split(",")[0]
                    a, _, b = part.partition("-")
                    try:
                        start = int(a) if a else 0
                        end = int(b) if b else total - 1
                    except ValueError:
                        start, end = 0, total - 1
                    end = min(end, total - 1)
                    if start > end:
                        start = 0
                    chunk = data[start:end + 1]
                    self.send_response(206)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                    self.send_header("Content-Length", str(len(chunk)))
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("Cache-Control", "max-age=300")
                    self._cors()
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(chunk)
                    return
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(total))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "max-age=300")
                self._cors()
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
                return

            if path == "/api/share/state":
                SHARE.start()
                return self._json(SHARE.snapshot())

            if path == "/api/share/download":
                fid = (q.get("id") or [""])[0]
                if not fid:
                    return self._json({"error": "missing id"}, 400)
                data, ctype = SHARE.download(fid)
                name = next((f.get("name", fid) for f in SHARE.snapshot()["files"]
                             if f.get("id") == fid), fid)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Disposition",
                                 "inline; filename*=UTF-8''" + urllib.parse.quote(name))
                self.send_header("Cache-Control", "max-age=600")
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/health":
                ss = CLIENT.system_stats()
                dev = (ss.get("devices") or [{}])[0]
                qq = CLIENT.queue_info()
                return self._json({
                    "ok": True,
                    "gpu": (dev.get("name") or "").split(":")[-1].strip(),
                    "vram_free_gb": round((dev.get("vram_free") or 0) / 1024 ** 3, 1),
                    "vram_total_gb": round((dev.get("vram_total") or 0) / 1024 ** 3, 1),
                    "running": len(qq.get("queue_running", [])),
                    "pending": len(qq.get("queue_pending", [])),
                })

            if path == "/api/genstatus":
                pid = (q.get("pid") or [""])[0]
                if not pid:
                    return self._json({"error": "missing pid"}, 400)
                return self._json(job_status(pid))

            # 未知路径统一兜底给原版 ComfyUI：内嵌页会用到 /assets、/extensions、
            # /scripts、/api/xxx 这类绝对路径请求，工作台没占用的都该落到 ComfyUI。
            return self._proxy_comfy("GET")
        except ComfyError as e:
            return self._json({"error": str(e)}, 502)
        except Exception as e:                   # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)

    # ---------- DELETE / PUT（内嵌页删除文件等） ----------
    def do_DELETE(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/embed/share/") or path.startswith("/embed/ai/"):
            return self._proxy_embed("DELETE")
        return self._json({"error": "not found"}, 404)

    def do_PUT(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/embed/share/") or path.startswith("/embed/ai/"):
            return self._proxy_embed("PUT")
        return self._json({"error": "not found"}, 404)

    # ---------- POST ----------
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        try:
            if path.startswith("/comfy/"):
                return self._proxy_comfy("POST")

            if path.startswith("/embed/share/") or path.startswith("/embed/ai/"):
                return self._proxy_embed("POST")

            if path == "/api/login":
                return self._login()

            if path == "/api/logout":
                drop_session(self.headers)
                return self._json({"ok": True},
                                  cookie=f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")

            if path.startswith("/api/") and path not in self.OPEN_PATHS:
                if not self._guard():
                    return

            if path == "/api/doc/upload":
                name = (q.get("name") or [""])[0].strip()
                raw = self._body()
                if not name:
                    return self._json({"error": "缺少文件名"}, 400)
                if not raw:
                    return self._json({"error": "文件是空的"}, 400)
                try:
                    item = DOCS.add(name, raw)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"ok": True, "item": item})

            if path == "/api/updates/upload":
                name = clean_update_filename((q.get("name") or [""])[0])
                ext = os.path.splitext(name)[1].lower()
                if not name or ext not in UPDATE_FILE_EXT:
                    return self._json({"error": "不支持的文件类型"}, 400)
                n = int(self.headers.get("Content-Length") or 0)
                if n <= 0:
                    return self._json({"error": "文件是空的"}, 400)
                if n > MAX_UPDATE_BYTES:
                    return self._json({"error": "单个附件不能超过 300MB"}, 413)
                stem = re.sub(r"[^\w\u4e00-\u9fff.-]+", "_",
                              os.path.splitext(name)[0])[:80] or "file"
                fname = uuid.uuid4().hex[:12] + "-" + stem + ext
                path_dst = os.path.join(UPDATE_FILES_DIR, fname)
                try:
                    left = n
                    with open(path_dst, "wb") as f:
                        while left > 0:
                            chunk = self.rfile.read(min(65536, left))
                            if not chunk:
                                break
                            f.write(chunk)
                            left -= len(chunk)
                    if left > 0:
                        raise IOError("上传中断")
                except Exception as e:               # noqa: BLE001
                    try:
                        os.remove(path_dst)
                    except OSError:
                        pass
                    return self._json({"error": f"上传失败：{e}"}, 500)
                att = {
                    "name": name,
                    "file": fname,
                    "mime": mimetypes.guess_type(name)[0] or "application/octet-stream",
                    "size": n,
                    "kind": update_file_kind(fname),
                }
                return self._json({"ok": True, "attachment": att})

            if path == "/api/presets/save":
                p = self._payload()
                try:
                    item = PRESETS.save_item(p)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"ok": True, "item": item})

            if path == "/api/presets/delete":
                p = self._payload()
                uid = p.get("id") or ""
                if not uid:
                    return self._json({"error": "缺少 id"}, 400)
                try:
                    return self._json({"ok": PRESETS.drop(uid)})
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)

            if path == "/api/presets/use":
                p = self._payload()
                uid = p.get("id") or ""
                if not uid:
                    return self._json({"error": "缺少 id"}, 400)
                return self._json({"ok": PRESETS.mark_used(uid)})

            if path == "/api/updates/save":
                p = self._payload()
                try:
                    item = UPDATES.save_record(p, p.get("id") or None)
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
                return self._json({"ok": True, "item": item})

            if path == "/api/updates/delete":
                p = self._payload()
                uid = p.get("id") or ""
                if not uid:
                    return self._json({"error": "缺少 id"}, 400)
                return self._json({"ok": UPDATES.drop(uid)})

            if path == "/api/doc/delete":
                p = self._payload()
                did = p.get("id") or ""
                if not did:
                    return self._json({"error": "missing id"}, 400)
                return self._json({"ok": DOCS.drop(did)})

            if path == "/api/upload":
                raw = self._body()
                req = urllib.request.Request(
                    DEFAULTS["server"] + "/api/upload/image", data=raw, method="POST",
                    headers={"Content-Type": self.headers.get("Content-Type", "")})
                tok = base64.b64encode(
                    f"{DEFAULTS['user']}:{DEFAULTS['password']}".encode()).decode()
                req.add_header("Authorization", "Basic " + tok)
                with urllib.request.urlopen(req, timeout=180) as r:
                    data = json.loads(r.read().decode("utf-8"))
                sub = data.get("subfolder", "")
                name = data.get("name", "")
                return self._json({"name": f"{sub}/{name}" if sub else name})

            # ---- 画布（测试版） ----
            if path == "/api/canvas/save":
                p = self._payload()
                for n in (p.get("nodes") or []):
                    nid = n.get("id")
                    if not nid:
                        continue
                    fields = {k: n[k] for k in ("x", "y", "w", "h", "title", "sub")
                              if k in n and isinstance(n[k], (int, float, str))}
                    CANVAS.patch(nid, fields)
                if isinstance(p.get("meta"), dict):
                    for k in ("name", "note"):
                        if k in p["meta"]:
                            CANVAS.get()["meta"][k] = p["meta"][k]
                CANVAS.save()
                return self._json({"ok": True})

            if path == "/api/canvas/node":
                p = self._payload()
                nid = p.get("id") or ""
                if not nid:
                    return self._json({"error": "缺少 id"}, 400)
                fields = {k: p[k] for k in ("prompt", "title", "sub", "imgs", "status", "result",
                                            "aspect", "megapixels", "duration", "save_prefix")
                          if k in p}
                n = CANVAS.patch(nid, fields)
                if not n:
                    return self._json({"error": "节点不存在"}, 404)
                return self._json({"ok": True, "node": n})

            if path == "/api/canvas/run":
                p = self._payload()
                try:
                    return self._json(canvas_run(p.get("id") or ""))
                except ComfyError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)

            if path == "/api/canvas/run-batch":
                p = self._payload()
                try:
                    return self._json(canvas_run_batch(p.get("layer"), bool(p.get("force"))))
                except ComfyError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)

            if path == "/api/canvas/run-all":
                p = self._payload()
                try:
                    return self._json(canvas_run_all(bool(p.get("force"))))
                except ComfyError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)

            if path == "/api/canvas/workflows":
                return self._json({"ok": True, "rows": _wf_rows(force=True)})

            if path == "/api/canvas/import":
                p = self._payload()
                try:
                    return self._json(canvas_import_workflow(p.get("workflow") or p.get("name")))
                except ComfyError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)
                except Exception as e:                      # noqa: BLE001
                    return self._json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)

            if path == "/api/canvas/add-node":
                p = self._payload()
                try:
                    return self._json(canvas_add_node(p.get("kind"), p.get("x"), p.get("y")))
                except ComfyError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)

            if path == "/api/canvas/remove-node":
                p = self._payload()
                n = CANVAS.node(p.get("id") or "")
                if not n:
                    return self._json({"ok": False, "error": "节点不存在"}, 404)
                CANVAS.remove_node(n["id"])
                return self._json({"ok": True})

            if path == "/api/canvas/new":
                p = self._payload()
                c = CANVAS.new_canvas(p.get("name"))
                return self._json({"ok": True, "canvas": {"id": c["id"], "name": c["name"]},
                                   "canvases": CANVAS.list_canvases()})

            if path == "/api/canvas/switch":
                p = self._payload()
                c = CANVAS.switch(p.get("id") or "")
                if not c:
                    return self._json({"ok": False, "error": "画布不存在"}, 404)
                return self._json({"ok": True, "canvas": {"id": c["id"], "name": c["name"]}})

            if path == "/api/canvas/rename":
                p = self._payload()
                c = CANVAS.rename(p.get("id") or CANVAS.active_id(), p.get("name") or "画布")
                if not c:
                    return self._json({"ok": False, "error": "画布不存在"}, 404)
                return self._json({"ok": True, "canvases": CANVAS.list_canvases()})

            if path == "/api/canvas/delete":
                p = self._payload()
                ok = CANVAS.delete(p.get("id") or "")
                return self._json({"ok": bool(ok), "canvases": CANVAS.list_canvases()})

            if path == "/api/canvas/run-wf":
                p = self._payload()
                try:
                    return self._json(canvas_run_wf(p.get("id") or ""))
                except ComfyError as e:
                    return self._json({"ok": False, "error": str(e)}, 400)

            if path == "/api/canvas/reset":
                CANVAS.reset()
                return self._json({"ok": True})

            if path == "/api/generate":
                p = self._payload()
                pid = submit_one(
                    workflow=p.get("workflow") or DEFAULTS["default_workflow"],
                    text=(p.get("prompt") or "").strip(),
                    image=p.get("image"), images=p.get("images"), aspect=p.get("aspect"),
                    megapixels=p.get("megapixels"), width=p.get("width"), height=p.get("height"),
                    seed=p.get("seed"), lora=p.get("lora"), prefix="comfy_ui",
                    origin=self._origin(), duration=p.get("duration"))
                it = next((i for i in STORE.items if i.get("prompt_id") == pid), {}) or {}
                return self._json({"prompt_id": pid,
                                   "image_slots": it.get("image_slots", 0),
                                   "image_bound": it.get("image_bound", 0),
                                   "image_extra": it.get("image_extra", 0)})

            if path == "/api/batch":
                p = self._payload()
                prompts = [x.strip() for x in (p.get("prompts") or []) if str(x).strip()]
                if not prompts:
                    return self._json({"error": "没有可用的提示词"}, 400)
                ids, errs = [], []
                for text in prompts:
                    try:
                        pid = submit_one(
                            workflow=p.get("workflow") or DEFAULTS["default_workflow"],
                            text=text, image=p.get("image"), images=p.get("images"), aspect=p.get("aspect"),
                            megapixels=p.get("megapixels"), width=p.get("width"),
                            height=p.get("height"), seed=p.get("seed"),
                            lora=p.get("lora"), prefix="comfy_ui", origin=self._origin(),
                            duration=p.get("duration"))
                        ids.append(pid)
                    except ComfyError as e:
                        errs.append(f"{text[:24]}… → {e}")
                return self._json({"accepted": len(ids), "prompt_ids": ids, "errors": errs})

            if path == "/api/rerun":
                p = self._payload()
                src = next((i for i in STORE.items if i.get("prompt_id") == p.get("prompt_id")), None)
                if not src:
                    return self._json({"error": "找不到这条记录"}, 404)
                pid = submit_one(
                    workflow=src.get("workflow") or DEFAULTS["default_workflow"],
                    text=src.get("prompt"), image=src.get("image"), aspect=src.get("aspect"),
                    megapixels=src.get("megapixels"), width=src.get("width"), height=src.get("height"),
                    seed=p.get("seed"), lora=p.get("lora"), prefix="comfy_ui",
                    origin=self._origin(),
                    duration=(p.get("duration") or src.get("duration")))
                return self._json({"prompt_id": pid})

            if path == "/api/favorites/toggle":
                p = self._payload()
                pid = str(p.get("prompt_id") or "").strip()
                if not pid:
                    return self._json({"error": "missing prompt_id"}, 400)
                if FAV.has(pid):
                    added, items = FAV.toggle(pid)
                else:
                    it = p.get("item") or {}
                    if it.get("status") != "done" or not (it.get("files") or []):
                        return self._json({"error": "只能收藏已完成的图片或视频"}, 400)
                    added, items = FAV.toggle(pid, it)
                return self._json({"ok": True, "favorited": added, "items": items})

            if path == "/api/library/cleanup":
                dry = (q.get("dry") or [""])[0] in ("1", "true", "yes")
                res = prune_library("manual", dry=dry)
                if not dry and res.get("ok"):
                    _mark_cleanup()
                return self._json(res)

            if path == "/api/delete":
                STORE.drop(self._payload().get("prompt_id"))
                return self._json({"ok": True})

            if path == "/api/share/chat":
                p = self._payload()
                text = (p.get("text") or "").strip()
                if not text:
                    return self._json({"error": "内容为空"}, 400)
                SHARE.start()
                return self._json(SHARE.chat(text[:2000]))

            if path == "/api/share/clip":
                p = self._payload()
                text = p.get("text") or ""
                if not text.strip():
                    return self._json({"error": "内容为空"}, 400)
                SHARE.start()
                return self._json(SHARE.clip(text))

            if path == "/api/share/chat/clear":
                SHARE.start()
                return self._json(SHARE.clear_chat())

            if path == "/api/share/clip/clear":
                SHARE.start()
                return self._json(SHARE.clear_clip())

            if path == "/api/share/delete":
                fid = self._payload().get("id")
                if not fid:
                    return self._json({"error": "missing id"}, 400)
                return self._json(SHARE.delete_file(fid))

            if path == "/api/share/upload":
                raw = self._body()
                q = urllib.parse.urlencode({"uploader": SHARE.name})
                req = urllib.request.Request(
                    SHARE.base + "/api/upload?" + q, data=raw, method="POST",
                    headers={"Content-Type": self.headers.get("Content-Type", "")})
                with urllib.request.urlopen(req, timeout=600) as r:
                    return self._json(json.loads(r.read().decode("utf-8")))

            if path == "/api/share/import":
                fid = self._payload().get("id")
                if not fid:
                    return self._json({"error": "missing id"}, 400)
                data, _ctype = SHARE.download(fid)
                name = next((f.get("name", "share.bin") for f in SHARE.snapshot()["files"]
                             if f.get("id") == fid), "share.bin")
                tmp = os.path.join(DATA_DIR, "import_" + str(int(time.time())) + "_" + name)
                with open(tmp, "wb") as f:
                    f.write(data)
                up = CLIENT.upload_image(tmp)
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return self._json({"name": up, "filename": name})

            if path == "/api/share/push":
                p = self._payload()
                fn = p.get("filename")
                sub = p.get("subfolder") or ""
                typ = p.get("type") or "output"
                if not fn:
                    return self._json({"error": "missing filename"}, 400)
                data = CLIENT.get("/api/view?" + urllib.parse.urlencode(
                    {"filename": fn, "subfolder": sub, "type": typ}))
                SHARE.start()
                return self._json(SHARE.upload(fn, data))

            if path == "/api/notice":
                p = self._payload()
                sess = session_of(self.headers) or {}
                return self._json(save_notice(p.get("text") or "", sess.get("user") or "匿名"))

            if path == "/api/share/push-batch":
                # 资产库多选分享：一次把多张作品推到共享盘
                p = self._payload()
                items = p.get("items") or []
                if not items:
                    return self._json({"error": "missing items"}, 400)
                SHARE.start()
                pushed, failed = [], []
                for it in items[:60]:
                    fn = (it or {}).get("filename")
                    if not fn:
                        continue
                    sub = it.get("subfolder") or ""
                    typ = it.get("type") or "output"
                    try:
                        data = CLIENT.get("/api/view?" + urllib.parse.urlencode(
                            {"filename": fn, "subfolder": sub, "type": typ}))
                        if isinstance(data, dict) and data.get("error"):
                            raise ComfyError(data["error"])
                        res = SHARE.upload(fn, data)
                        if isinstance(res, dict) and (res.get("ok") is False or res.get("error")):
                            raise ComfyError(str(res.get("error") or "共享盘拒绝"))
                        pushed.append(fn)
                    except Exception as e:              # noqa: BLE001
                        failed.append({"filename": fn, "error": f"{type(e).__name__}: {e}"})
                return self._json({"ok": len(pushed), "pushed": pushed, "failed": failed})

            if path == "/api/refresh-workflows":
                REG.sync()
                REG.caps.clear()
                REG.base.clear()
                REG.errors.clear()
                REG.warm()
                return self._json({"workflows": REG.summary()})

            # 未知 POST 同样兜底给 ComfyUI（内嵌页的 /prompt、/api/* 等）
            return self._proxy_comfy("POST")
        except ComfyError as e:
            return self._json({"error": str(e)}, 502)
        except Exception as e:                   # noqa: BLE001
            return self._json({"error": f"{type(e).__name__}: {e}"}, 500)


def bootstrap():
    # ComfyUI 刚开机/正忙时第一次同步常常失败，这里重试几次，别留下空列表
    names = []
    for attempt in range(1, 6):
        try:
            names = REG.sync() or []
        except Exception as e:                   # noqa: BLE001
            print(f"! 工作流同步失败（第 {attempt} 次）：{type(e).__name__}: {e}")
        else:
            if names:
                break
            print(f"! 第 {attempt} 次同步没有拿到工作流，稍后重试")
        time.sleep(8)
    print(f"· 已同步工作流 {len(names)} 个")
    try:
        REG.ensure_oi()
        REG.warm()
    except Exception as e:                       # noqa: BLE001
        print(f"! 预热失败：{e}")
    try:
        SHARE.start()
        print(f"· 共享服务已接入：{SHARE.base}（身份 {SHARE.name}）")
    except Exception as e:                       # noqa: BLE001
        print(f"! 共享服务连接失败：{e}")


def lan_ips():
    """本机所有内网 IPv4，用来在启动日志里直接告诉用户别人该访问哪个地址"""
    def usable(ip):
        # 排除回环、链路本地、以及 198.18/198.19 这类 VPN 基准测试网段
        return not ip.startswith(("127.", "0.", "169.254.", "198.18.", "198.19."))

    out = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if usable(ip) and ip not in out:
                out.append(ip)
    except Exception:                            # noqa: BLE001
        pass
    if not out:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            s.close()
            if usable(ip):
                out.append(ip)
        except Exception:                        # noqa: BLE001
            pass
    # 常见家用/办公网段排前面
    out.sort(key=lambda ip: (0 if ip.startswith("192.168.") else 1 if ip.startswith("10.") else 2))
    return out


def main():
    ap = argparse.ArgumentParser(description="ComfyUI 本地工作台 v2")
    ap.add_argument("--port", type=int, default=DEFAULTS["port"])
    ap.add_argument("--host", default=DEFAULTS["host"],
                    help="监听地址，默认 0.0.0.0（同局域网其它电脑可访问）；只给本机用可传 127.0.0.1")
    ap.add_argument("--open", action="store_true")
    args = ap.parse_args()

    # 先占住端口再后台预热：ComfyUI 卡住/关掉也不影响工作台自身启动
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    threading.Thread(target=bootstrap, daemon=True).start()
    threading.Thread(target=reconcile_stale, daemon=True).start()
    url = f"http://127.0.0.1:{args.port}"
    print(f"· 工作台已启动: {url}   （监听 {args.host}:{args.port}，后端 {DEFAULTS['server']}）")
    for ip in lan_ips():
        print(f"· 局域网访问: http://{ip}:{args.port}")
    if args.open:
        import webbrowser
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n· 已退出")


if __name__ == "__main__":
    main()
