# -*- coding: utf-8 -*-
import io

P = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\README.md"
NEW = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\tools\_readme_canvas.md"

readme = io.open(P, encoding="utf-8").read()
new = io.open(NEW, encoding="utf-8").read().rstrip()

s0 = readme.index("### 画布（测试版）")
s1 = readme.index("\n\n## 目录", s0)
readme = readme[:s0] + new + readme[s1:]

# 目录树补两支工作流与生成脚本
readme = readme.replace(
    "  canvas_store.py      画布（测试版）数据层：六层模板、节点预算、canvas.json 读写",
    "  canvas_store.py      画布（测试版）数据层：六层模板、节点预算、canvas.json 读写")

io.open(P, "w", encoding="utf-8", newline="\n").write(readme)
print("readme ok", len(readme))