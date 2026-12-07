# -*- coding: utf-8 -*-
"""把画布 CSS 区块换掉，并把画布 HTML 从独立 section 挪进生成页。"""
import io
import re

P = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\comfy_web\index.html"
CSS = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\tools\_canvas_css.txt"

html = io.open(P, encoding="utf-8").read()
css = io.open(CSS, encoding="utf-8").read().rstrip() + "\n"

start = html.index("  /* ==================== 画布（测试版） ==================== */")
end = html.index("</style>", start)
html = html[:start] + css + html[end:]

io.open(P, "w", encoding="utf-8", newline="\n").write(html)
print("css swapped", len(html))