# 慧川 ComfyUI 工作台

把局域网里的 ComfyUI（`http://192.168.0.172:7177`）包成一套类似即梦/labnana 的深色工作台：首页对话式生成、生成过程流、资产库、共享盘、文档词库、内嵌原版 ComfyUI 工作流页。

前端是单文件 `comfy_web/index.html`，后端是纯标准库的 `comfy_web/server.py`（Python 3.9+，无第三方依赖）。

所有记录、文档都存在**后端这一台机器**上（`comfy_web/data/`），同一局域网里任何电脑打开 `http://<这台机器IP>:8787` 登录后，看到的是**同一份生成记录和同一批文档**；每条记录还会标注是哪台机器发起的（`origin` 字段）。

### 更新日志页

侧边栏「更新」是一个软件 Release Notes 风格的站内更新日志：

- 手动记录版本号、发布日期、版本标题、更新类型（新增 / 优化 / 修复 / 调整 / 文档）和逐条更新内容，按日期倒序排成时间线，最新版本置顶。
- 每条版本可上传截图、视频或 PDF / ZIP / 表格等文件（单个 ≤ 300MB），附件存 `comfy_web/data/updates/`，记录存 `data/updates.json`。
- 页面每 5 秒自动同步一次；支持编辑、覆盖保存和删除。
- 每次进入网站，侧边栏「更新」显示红点，打开更新日志页后红点消失。
- 附件读取走 `/api/update-file?name=...&t=<token>`，支持视频 Range 拖动；只影响工作台自己的附件目录，不动 ComfyUI 原文件。

### 预设提示词

首页输入框左侧的「✦ 预设提示词」打开提示词库，支持：

- 从参考图提取的 **18 条官方预设**，按图片 / 视频 / 通用分类；切换首页的图像或视频模式时，默认只展示对应类型（通用两类都可见）。
- 「我的提示词 / 官方提示词 / 最近使用」三个页签，搜索名称或正文，按「全部 / 🖼 图片 / 🎬 视频」筛选。
- 用户可自建、编辑、删除预设，填写名称、适用类型和完整提示词；官方预设只读。
- 点击卡片把提示词填入首页输入框，并自动切到对应的图像或视频模式；使用次数与最近使用时间会记录。
- 预设数据存 `comfy_web/data/presets.json`，接口为 `GET /api/presets`、`POST /api/presets/save|delete|use`，同一后端下多设备共享。


### 画布（测试版）

画布不是独立页面，也不是侧栏入口：点侧栏「生成」进去后，用顶部分段切到「画布」，配色沿用工作台本身的浅蓝主题变量，跟着明暗主题走。进画布会自动收起右侧生成抽屉，把宽度让给节点图，切回「单图生成」再还原。结构按《产品 TVC AI 工作流复用模板（LibTV 画布版）》把一条产品 TVC 拆成六层：

| 层 | 预算 | 硬性约束 |
| --- | --- | --- |
| L0 资产 | 8–12 | 产品图只认多视角，风格图只给光影，两者绝不混用 |
| L1 脚本 | 1–3 | 先定时间轴再出图，一镜一帧 |
| L2 定帧 | 10–20 | 每帧首位参考必须是产品多视角图 |
| L3 视频 | 6–12 | 单段不超过 10 秒，分辨率全片统一 |
| L4 剪辑 | 2–5 | 时间线按帧对齐，每版一条 |
| L5 配乐 | 1–3 | 必须连进剪辑节点，否则等于没做 |

- 默认图 33 个节点 / 70 条连线：10 镜定帧带文档里的景别、机位、光位与画面任务，另有模板 C（百分比定点修正）和模板 D（yaw/roll 机位锁定）两个修正节点。
- 顶部预算条实时显示每层「已用 / 预算」，偏少橙色、超预算红色；节点可拖动、滚轮缩放、点选后在右侧抽屉改提示词、挂参考图、单节点运行。
- 两层真正接 ComfyUI，各对应一支工作流（同名文件在 `comfy_wf/` 与 ComfyUI 的 workflows 列表里都有，可以直接在 172:7177 打开跑）：

| 画布层 | 工作流 | 提示词 | 参考图 | 尺寸 | 时长 | 采样 | 输出 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| L2 定帧 | `画布-L2定帧-16x9-0.4MP.json` | #38 | #98（+ #54/#89 预留 1–4） | #32 | — | #63 | #91 |
| L3 视频 | `画布-L3视频-16x9-0.4MP-5s.json` | #15 | #39 → #14 | #16 / #14 | #23 | #18 | #22 |

- 测试规格固定 16:9 / 0.4MP（864×480），视频 5 秒；视频节点会自动把上游已完成的定帧下载后重传成 ComfyUI input 作首帧。
- L4 剪辑 / L5 配乐在 ComfyUI 侧没有对应节点，只做本地时间线占位，节点上标「模拟」，不会假装出片或出声。
- 数据存 `comfy_web/data/canvas.json`，接口：`GET /api/canvas`（含 `wf_map` 节点映射与 `autochain` 接力状态）、`POST /api/canvas/save|node|run|run-batch|run-all|reset`。
- 「▶ 全部运行」走 `POST /api/canvas/run-all`：先按序提交 L2 十二张定帧，后台线程轮询到全跑完再提交 L3 六个视频，最后补 L4 剪辑 / L5 配乐占位；`run-batch` 仍可按层单独跑。
- 生成中高亮：`queued/running` 节点蓝色描边呼吸发光 + 底部扫描条 + 「生成中…/排队中」角标，连到热节点的连线变粗发蓝并流动；
- 产出缩略图 hover 出现「⤢ 放大 / ⭳ 下载」，点图片或视频进 `#cvViewer` 查看器（滚轮缩放、拖动、适应、下载、Esc 关闭），视频节点缩略图用原生首帧。
- 2026-12-07 全量实测：12 张定帧均 864×480（16:9 / 0.4MP），6 段视频均 864×480 / 5.17 s / 124 帧。
- 生成这两支工作流的脚本是 `tools/make_canvas_wf.py`，改尺寸/时长后重跑即可。

#### 多画布 · 加入工作流 · 手动节点（2026-12-07）

- 顶部工具栏第一行是**画布下拉**：一张画布一套节点，下拉里带「节点数 · 工作流数」，双击下拉可改名；`＋ 画布` 新建一张空白画布（自动打开工作流选择面板）。
- `▾ 加入工作流` 打开面板，列出 ComfyUI `/api/userdata?dir=workflows` 里的全部工作流（书签带标记、本地未下载的会提示），支持搜索与「↻ 同步列表」。选中即把这张工作流铺成一组节点并接到当前画布：
  - 1 个工作流节点（`wfblock`，显示文件名 / 类型 / 节点数 / 输入数）；
  - 最多 4 个**文本框**输入（`text`，对应工作流里的 `PrimitiveStringMultiline` 等提示词节点）；
  - 最多 4 个**参考图**输入（`ref`，对应 `LoadImage`，右侧抽屉上传）；
  - 1 个**输出节点**（`save`，对应 `SaveImage`/`SaveVideo`），节点上直接改**画幅比例、像素（0.2–2 MP）、时长**，运行时写进 `ResolutionSelector` / 保存节点。
- 画布上方 `#cvImported` 条列出这张画布已加入哪些工作流（点一下跳到对应工作流节点），没有时给一句引导。
- `＋ 节点` 手动加 `参考图` / `文本框` 节点，等同于 ComfyUI 里加 `LoadImage` 和字符串节点；`POST /api/canvas/remove-node` 可删除。
- 运行：工作流节点「运行」= `POST /api/canvas/run-wf`，把画布上的文本/参考图写进这张工作流的对应节点，套用输出节点的画幅/像素/时长后提交；状态、成品（含缩略图、⤢ 查看、⭳ 下载）回写到节点，输出节点同步显示成品。ComfyUI 加载大模型时 `/api/prompt` 可能久不回包，后端会用 `client_id` 去队列/历史里找回 `prompt_id`，不会误判失败。
- 实测（`MiniMax_H3_00042_.json`，33 节点）：新建画布 → 加入工作流生成 6 个节点 → 输出节点设 9:16 / 0.4 MP → 运行，出片 `canvas_911f85_00001_.mp4`，**480×864 / 5.17 s / 124 帧**，与设置一致。
- 多画布接口：`GET /api/canvas` 返回 `canvas`（当前）、`canvases`（全部）、`imported`、`workflow_rows`；写操作 `POST /api/canvas/new|switch|rename|delete|import|add-node|remove-node|workflows`。

## 目录

```
comfy_web/
  server.py            后端：出图、任务轮询、资产库、共享盘、文档解析、/comfy/* 反代
  canvas_store.py      画布（测试版）数据层：六层模板、节点预算、canvas.json 读写
  index.html           前端（单文件，无构建）
  config.example.json  配置模板，复制成 config.local.json 后填真实值
  data/                运行数据（records.json、auth.json、presets.json、docs/），不进仓库
comfy_wf/              从 ComfyUI 拉下来的 16 个工作流（后端启动时同步）
comfy_gen.py           ComfyUI API 客户端 + UI 工作流转 API 格式
docs/index.html        GitHub Pages 版（由 tools/build-docs.ps1 生成）
tools/                 构建与发布脚本
```

## 本地跑起来

```powershell
cd comfy_web
copy config.example.json config.local.json   # 填 ComfyUI 地址 / 账号 / 密码 / 共享盘
python server.py --port 8787
```

或直接双击根目录的 `更新-本地.cmd`（会做语法自检 + 重启服务）。

浏览器打开 `http://127.0.0.1:8787`，用 ComfyUI 的 Basic Auth 账号登录。

**同局域网其它电脑**：服务默认监听 `0.0.0.0`，启动日志会打印 `局域网访问: http://192.168.x.x:8787`，别的电脑直接开这个地址（同源访问，没有跨域和 https 混合内容问题）。首次需要在 Windows 防火墙放行 8787 入站：

```powershell
netsh advfirewall firewall add rule name="Comfy Workbench 8787" dir=in action=allow protocol=TCP localport=8787
```

只给本机用时加 `--host 127.0.0.1`。

前端默认跟着「打开页面的那个地址」走：用 `http://192.168.x.x:8787` 打开就是同源，不会再去连 `127.0.0.1`；如果页面是从别的端口（比如临时起的静态服务）打开的，会自动推到同一台主机的 `8787`。所以别的电脑不要用 GitHub Pages 的 https 地址登录——https 页面连不上 http 后端，浏览器会直接拦掉，只会在登录页显示「连不上」。

## 配置

所有敏感信息都只在 `comfy_web/config.local.json`（已 gitignore），字段：

| 字段 | 说明 |
| --- | --- |
| `server` | ComfyUI 地址，如 `http://192.168.0.172:7177` |
| `user` / `password` | ComfyUI 的 Basic Auth 账号密码 |
| `share_server` | 共享盘地址（`http://192.168.0.172:8080`），留空则共享页自动置灰 |
| `ai_server` | AI 聊天平台地址（`http://192.168.0.172:8787`），AI 页 iframe 和探活都用它 |
| `port` | 服务端口，默认 8787 |
| `cors` | 允许跨域的前端来源，`*` 表示不限；线上直连时按域名收紧更安全 |

环境变量优先于文件：`COMFY_SERVER` / `COMFY_USER` / `COMFY_PASS` / `SHARE_SERVER` / `PORT` / `CW_CORS` / `CW_CONFIG`。

## 线上怎么跑（重要）

`192.168.0.172` 是局域网地址，**公网浏览器摸不到**；而 `server.py` 必须跑在一台能访问它的机器上。所以「线上站」有两种形态，别混着理解：

**A. GitHub Pages 只当前端壳子**

Pages 只能放静态文件，跑不了 Python。`docs/index.html` 是同一套界面，默认后端地址为空，需要这样指过去：

```
https://<你的账号>.github.io/<仓库>/?api=https://<你的后端域名>
```

后端得先能被公网访问（Cloudflare Tunnel / frp / 路由器端口映射随便一种），且必须是 **HTTPS** —— Pages 是 https，调 http 会被浏览器按混合内容拦掉。

**B. 后端跑在能连 ComfyUI 的机器上**

在同一台内网机器上跑 `server.py`，再用隧道把它暴露出去，Pages 前端就指向这个隧道域名。流程：本机 `python server.py` → 隧道 `cloudflared tunnel --url http://127.0.0.1:8787` → 拿到 https 域名 → 写进 Pages 的 `?api=`。

两侧靠 token 鉴权：登录接口除了写 Cookie，还会返回 `token`，前端存 localStorage 并带 `X-CW-Token` 头；图片走 `?t=` 参数。跨域请求由后端 `cors` 配置放行。

## 本地 / 线上互不覆盖

两套更新是两条独立通道，不会互相拉取或强制同步：

- **本地更新**：`更新-本地.cmd`（`tools/local-restart.ps1`）—— 只做语法自检、重启本机服务，不碰 GitHub。
- **线上更新**：`更新-线上.cmd`（先 `tools/build-docs.ps1` 生成 Pages 版，再 `tools/publish.ps1` 推送）—— 只推 GitHub，不重启本地服务。

推送不需要装 git：`publish.ps1` 用 GitHub REST API，逐文件算 git blob SHA 与远程对比，只上传有变化的文件，并同步删除本地已删掉的文件。

准备一次 token：GitHub → Settings → Developer settings → Personal access tokens，勾 `repo`（私有仓库）或 `public_repo`（公开仓库）+ `workflow`，写进根目录 `gh_token.txt`（已 gitignore），或设环境变量 `GH_TOKEN`。

```powershell
# 首次：建仓库 + 开 Pages
pwsh tools/build-docs.ps1
pwsh tools/publish.ps1 -Repo tinghai0724-cmd/huichuan-workbench -Create -Pages -Message "首次上线"

# 之后：只推改动
pwsh tools/publish.ps1 -Repo tinghai0724-cmd/huichuan-workbench -Message "首页改版"
```

## 排版与交互

- 默认白色主题（浅灰底 `#f4f6fa` + 白面板 + 品牌蓝 `#023a91`），顶栏状态区或侧栏底部的 ☀/☾ 按钮可全局切换黑/白（记忆在 `localStorage.cw_theme`）。侧栏 logo 为品牌蓝、首页大 logo 为浅蓝、光标跟随光效为蓝色；「共享」「AI」两页经 `/embed/share/`、`/embed/ai/` 同源反代注入主题，跟随全局黑白；「工作流」内嵌 ComfyUI 保持原深色不动。
- 侧栏：首页 / 资产库 / 生成 / 工作流 / 文档 / 共享 / AI / 状态
- 「生成」是左右分栏：左边生成过程卡片流，右边保留完整生成抽屉
- 「工作流」内嵌原版 ComfyUI（`/comfy/*` 反代，自动代填 Basic Auth）
- 只加载 ComfyUI 里**打了书签（星标）**的工作流：读 `userdata/workflows/.index.json` 的 `favorites`；`only_favorites: false` 可关掉（或环境变量 `CW_ONLY_FAVORITES=0`）改成全量。改完书签点 `POST /api/refresh-workflows` 即时重载，不用重启；书签里的流程若缺插件会单独标记为不可用，不影响其它流程。
- 工作流内容**以 ComfyUI 上保存的版本为准**（`sync_from_comfy: true`，默认开）：每次启动 / 刷新都会把 `userdata/workflows/*.json` 拉到本地 `comfy_wf/`，内容有变就覆盖并重新探测。所以你在 ComfyUI 里改了节点（比如把 Sage Attention Patch 换成 `ModelAttentionBackend`）、存了盘，这边刷新一下就跟着更新。配成 `false` 则只用本地副本。
- `node_swaps` 可做节点替换：把跑不起来的节点换成语义等价的实现（默认 `MiniMaxH3MemoryEfficientSageAttentionPatch → MiniMaxLowVRAMAttention`，新节点缺的必填参数用 `object_info` 的默认值补齐）；配成 `{}` 关掉。
- 「共享」页不再自己画文件列表，直接把 `share_server` 上那套原生界面（FileShare Pro）用 iframe 嵌进来——地址走同源代理 `/embed/share/`，并在代理里注入黑白主题钩子；头部只留一行状态（地址 / 文件数 / 连接）和「＋ 分享作品」「↻ 刷新」「⇗ 新窗口」按钮；共享地址取 `/api/state` 的 `share_server`，没配就按当前主机名 + `:8080` 兜底。
- 「＋ 分享作品」打开资产库多选弹层：只列已完成的作品（图 / 视频都带缩略图），可勾选、全选、清空，点「⇪ 分享所选」走 `POST /api/share/push-batch` 批量推到共享盘，成功后自动刷新 iframe 里的列表。资产库大图里的「⇪ 分享到局域网共享」仍是单张快分享（`/api/share/push`）。
- 首页右上角有「📢 公告」：点开是弹窗，默认内容是「视频建议 1080p / 1MP（约 16 分钟）」和「图片视频不要同时跑」两条。弹窗里点「✎ 编辑」可以一条一个文本域地改、删、以及「＋ 添加一条公告」，保存走 `POST /api/notice` 存到 `comfy_web/data/notice.json`；各端每 5 秒轮询 `GET /api/notice`，改完几秒内所有人看到新内容（不自动弹窗、不显示红点，点按钮才看）
- 侧栏新增「AI」页：直接 iframe 嵌局域网 AI 聊天平台（默认 `http://192.168.0.172:8787`，配置项 `ai_server`，可用 `AI_SERVER` 环境变量覆盖），iframe 地址走同源代理 `/embed/ai/`，代理会把 `/api/`、`/history/`、`/skills/`、`/assets/` 重写并把工作台黑白主题强制注入（隐藏页面自带皮肤按钮）。头部只有地址、`GET /api/ai/state` 探活（在线 + 延迟）和「↻ 刷新」「⇗ 新窗口」；切到别的页面会自动收起。
- 点侧栏「AI」先进一层 AI 专属启动页：黑蓝 → 浅蓝的渐变光斑过渡 `#aiSplash`（只在 AI 页里出现，别的页面没有），iframe 加载完成自动淡出，15 秒兜底。
- 「文档」放词表/文案：xlsx、csv、tsv、txt、md、json、docx 解析成行，按行搜索、复制或一键填进生成对话框；pdf/doc/xls 只存原文不解析
- 首页 / 生成页有 **图像 / 视频** 模式开关：图像模式只列图像类流程（视频流程全部隐藏），视频模式只列 `video_workflows` 里的流程（默认 `minimax h3 图生视频`、`MINIMax H3 文生视频`、`minimax H3 首尾帧`），整站换成彩色主题——主按钮走 `紫→青→粉→橙` 渐变动画，首页铺一层低透明度动态彩色光斑
- 视频模式下多一个「⏱ 时长」参数：档位由 `video_duration` 配置（默认 `5 / 10 / 15` 秒，受 MiniMax H3 限制），写进流程里 `PrimitiveFloat(秒)` 节点，后面的 `ComfyMathExpression` 负责折算成帧并对齐 17 帧音频块；流程没有时长节点时显示「时长固定」。首页快捷条、生成过程页底栏和「＋ 新建生成」抽屉里都有这个参数（抽屉里是按档位排的 5 / 10 / 15 秒按钮，换流程会回到该流程自己的默认秒数）
- 首页右上角有「↻ 同步工作流」：调用 `POST /api/refresh-workflows` 重新扫描 ComfyUI 工作流库，同步中按钮显示「同步中…」，完成后即时刷新首页工作流标签并提示同步数量；资产库顶栏仍保留同一入口
- 画幅比例是按截图做的可搜索下拉：`1:1 / 3:2 / 3:4 / 4:3 / 9:16 / 16:9 / 21:9`（7 项，带放大镜搜索、选中打勾）；像素是三处联动的八档滑块 `1 / 2 / 3 / 4 / 5 / 10 / 12 / 16 MP`（对齐 32 倍数），首页、生成页、抽屉里的滑块共用同一档位并双向同步，首页/生成页实时显示当前值（如 `1.0 MP`），抽屉标签同时显示实际输出尺寸（如 `1.0 MP · 1344 × 768`、`16.0 MP · 5344 × 3008`）。拉到 `16.0 MP` 时滑块下方出现「大图，生成耗时可能较长」的提示并弹一次 toast。工作流尺寸固定（`size_mode=none`）时，比例与像素都会置灰并在下面提示「不支持调节」
- 资产库收藏：作品卡片右上角 ★ 可直接收藏，筛选条「★ 收藏」只看收藏（3 列中尺寸预览，点开仍是全尺寸大图）；收藏快照独立存 `data/favorites.json`，历史记录被清掉后收藏的图文仍完整保留。大图里也能「★ 收藏 / 取消收藏」。
- 资产库自动清理：默认**每周一次**（`library_cleanup_hours: 168`），清理范围是**今天之前的所有非收藏卡片**——只保留今天生成的作品和收藏夹内容；正在排队/生成的不动。首次部署不会立刻清空，先记下起点，一个周期后开始自动清理；顶栏「清理旧卡片」可手动立即清。清理前会把 `records.json` 备份到 `data/backups/`（留最近 5 份），只改工作台记录，收藏夹和 ComfyUI 上的图片/视频原文件都不会动。首页默认只渲染 60 条，底部「加载更多」按 60 条递增。
- 缩略图加速：卡片 / 列表 / 收藏栏统一走 `GET /api/img?...&thumb=1`，后端向 ComfyUI 要 `preview=webp;60` 并把结果落盘到 `data/thumbs/`（命中约 20ms，单张 300–450KB）；点开大图仍走原图 `/api/img`，全尺寸预览/下载不受影响。实测首屏 13 张图从约 97MB 降到 4.9MB。
- 动态节点提交前展开：工作流里的 `Power Puter (rgthree)` 不会直接进 ComfyUI API（转换器会跳过它），后端 `expand_dynamic_nodes()` 会在提交前读取它的 Python 代码，按当前提示词、种子和人物开关算出主提示词、缩放宽高、补边坐标与 IP 强度，再把结果写回下游节点；因此「场景随机 / 人物开关 / IP 强度」仍按原逻辑生效。`机箱桌搭_IP双线_测试` 还会自动补上 `LoadImage #23 → ImageScale #100` 的漏线，否则真图链路会缺 `image`。
- 参考图最多 5 张：按顺序填进工作流里的图像位（首尾帧流程会标成「首帧 / 尾帧」）。`Minimax-H3-image-尘星` 会自动识别 `MiniMaxH3ImageConditioning` 预留的 `images.image_0`～`image_4` 五个图像输入，第 2～5 张会自动新建 `LoadImage` 并接到 `image_1`～`image_4` 实际参与生成；只有单图输入、又没有预留多图输入的流程（如 `BiRefNet-产品抠图`），多出来的图才退化为独立「加载图像」节点，需要在 ComfyUI 里手动连线才生效。
- 视频结果在卡片 / 生成流 / 大图里都按视频播放（`/api/img` 支持 Range，可拖动进度条）
- 种子：抽屉里留空即按 `-1` 提交（ComfyUI 的「随机」语义，占位提示也写着「留空 = -1（随机）」）。`-1` 在 API 里不合法，后端会换成同一颗随机正整数，并同时写进采样器和 `RandomNoise` 的 `noise_seed`；手填种子则全流程统一用这个值，可复现。
- 工作流里被旁路（mode=4）的节点，转换 API 时按 ComfyUI 的旁路语义把同类型输入透传给下游（否则 `SageAttentionPatch` 一类直通节点旁路后会断掉 `model` 连线、提交 400）
- 「加图即生成」的流程（有图像位、没有提示词通道，如 `BiRefNet-产品抠图`）：首页标签直接写「·加图即生成」，提示词框改成说明文案、生成按钮变绿；点「加图生成」或直接点生成若还没图，会自动拉起选图，选好就能跑，不需要写提示词
- 新版 ComfyUI 的**子图（subgraph）**工作流：转换 API 时会把子图节点就地展开，按同名插槽把子图输入/输出接回外层，内部节点 id 统一加 `外层id:` 前缀（`BiRefNet-产品抠图` 就是这种结构，展开后 `LoadImage → RemoveBackground → InvertMask → JoinImageWithAlpha → PreviewImage` 连线完整）
- 用系统默认光标（早期那套「跟随光点 + 蓝色缓动圆环 + 点击涟漪」已移除）

## 已知限制

- `/ws` 没做 WebSocket 转发（stdlib HTTP 服务器不支持协议升级），内嵌 ComfyUI 里跑任务时节点进度可能不实时；要看实时进度点「↗ 新窗口」。
- 共享盘依赖 `192.168.0.172:8080`（FileShare Pro），没配或不可达时共享页只剩空白 iframe + 头部「未连接」；iframe 里那套界面自己会连它的地址，所以从别的电脑打开工作台也能看到同一批文件。
- `records.json` 只在本地，仓库不含任何出图记录。
- **公网暴露前注意**：`/comfy/*` 反代目前不校验登录（iframe 没法带请求头），相当于把 ComfyUI 直接开给任何拿到后端地址的人。用隧道暴露后端时，请在隧道层加访问策略（Cloudflare Access、Basic Auth），或只在可信网络里开。`/api/*` 都是要登录的。
