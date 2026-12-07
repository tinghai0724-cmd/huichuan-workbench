# -*- coding: utf-8 -*-
"""把 index.html 里的脚本抽出来交给 node 做一次语法检查。"""
import io
import re

P = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\comfy_web\index.html"
OUT = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\tools\_check.js"

html = io.open(P, encoding="utf-8").read()
blocks = re.findall(r"<script(?![^>]*src=)[^>]*>(.*?)</script>", html, re.S)
# 只查最长的那个（主脚本），其余是内嵌小片段
body = max(blocks, key=len)
io.open(OUT, "w", encoding="utf-8", newline="\n").write(body)
print("script chars:", len(body), "blocks:", len(blocks))