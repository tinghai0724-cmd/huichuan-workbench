# -*- coding: utf-8 -*-
import io

P = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\comfy_web\index.html"
JS = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\tools\_canvas_js.txt"

html = io.open(P, encoding="utf-8").read()
js = io.open(JS, encoding="utf-8").read().rstrip()

start = html.index("/* ==================== 画布（测试版） ==================== */")
end = html.index("setMode('single'); syncMpLabel();", start)
html = html[:start] + js + "\n\n" + html[end:]

# 画布不再是独立全屏页，从页面互斥表里去掉
html = html.replace(", 'canvasView'", "").replace("'canvasView',", "")

io.open(P, "w", encoding="utf-8", newline="\n").write(html)
print("js spliced", len(html))

for kw in ["canvasView", "cv-side", "cvChips", "cvMini", "cvRail", "cvPublish", "cvTab("]:
    print(kw, html.count(kw))