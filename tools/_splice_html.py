# -*- coding: utf-8 -*-
import io

P = r"C:\Users\Administrator\Doubao\chats\2026-11-23\new-chat\comfy_web\index.html"
html = io.open(P, encoding="utf-8").read()

# 1) 侧栏去掉独立的「画布」导航
nav_start = html.index('    <div class="nav-item" id="navCanvas"')
nav_end = html.index('</div>', html.index('</span>', nav_start)) + len('</div>\n')
html = html[:nav_start] + html[nav_end:]

# 2) 生成页顶部加「单图生成 / 画布」切换
old_top = '''    <div class="gen-top">
      <button class="btn" onclick="backFromGen()">← 返回首页</button>
      <div class="grow"></div>
      <span class="cap" id="genCount">—</span>
    </div>'''
new_top = '''    <div class="gen-top">
      <button class="btn" onclick="backFromGen()">← 返回首页</button>
      <div class="modesw" id="genTabSw">
        <button type="button" class="ms on" data-t="gen" onclick="genTab('gen')">单图生成</button>
        <button type="button" class="ms" data-t="canvas" onclick="genTab('canvas')">画布</button>
      </div>
      <div class="grow"></div>
      <span class="cap" id="genCount">—</span>
    </div>'''
assert old_top in html
html = html.replace(old_top, new_top, 1)

# 3) 取出原来的独立画布 section 并换成生成页内嵌块
s0 = html.index('<!-- 画布（测试版）· L0 资产')
s1 = html.index('<section id="flowView">')
inline = '''    <!-- 画布（测试版）：生成页里的子视图 · L0 资产 → L1 脚本 → L2 定帧 → L3 视频 → L4 剪辑 → L5 配乐 -->
    <div id="genCanvas">
      <div class="cv-bar">
        <div class="cv-layers" id="cvLayers"></div>
        <span class="cv-spec" id="cvMeta">16:9 · 0.4MP · 5s</span>
        <button class="btn" onclick="cvFit()" title="适应窗口（F）">适应窗口</button>
        <button class="btn" onclick="cvLoad()" title="重新拉取节点与工作流状态">刷新</button>
        <button class="btn" onclick="cvReset()" title="回到六层模板">重置模板</button>
      </div>
      <div class="cv-body">
        <div class="cv-stage" id="cvStage">
          <div class="cv-world" id="cvWorld">
            <svg class="cv-links" id="cvLinks"></svg>
            <div id="cvLayerTabs"></div>
            <div id="cvNodes"></div>
          </div>
          <div class="cv-dock">
            <button class="cv-dbtn" onclick="cvZoomBy(-1)" title="缩小">−</button>
            <span class="cv-zoom" id="cvZoom" onclick="cvFit()" title="点击适应窗口">100%</span>
            <button class="cv-dbtn" onclick="cvZoomBy(1)" title="放大">＋</button>
          </div>
        </div>
        <aside class="cv-drawer" id="cvDrawer">
          <div class="cv-dhead"><b id="cvDTitle">节点</b><button class="cv-x" onclick="cvCloseDrawer()">✕</button></div>
          <div class="cv-dbody" id="cvDBody"></div>
          <div class="cv-dfoot" id="cvDFoot"></div>
        </aside>
      </div>
    </div>
'''
html = html[:s0] + html[s1:]

# 插到 gen-compose 之后（gen-wrap 结束之前）
anchor = '''        <div class="qs-hint" id="gcSizeHint" style="display:none"></div>
      </div>
    </div>
  </div>
</section>'''
assert anchor in html
html = html.replace(anchor, '''        <div class="qs-hint" id="gcSizeHint" style="display:none"></div>
      </div>
    </div>
''' + inline + '''  </div>
</section>''', 1)

io.open(P, "w", encoding="utf-8", newline="\n").write(html)
print("html ok", len(html))