# 本地 AI 协作台

本地运行的多 AI 协作平台（MVP 进行中）。数据、日志、任务板只存在本机 `data/`，不部署云端、不设云端 Bot。

## 当前进度

- 岗位说明书 v1.7 定稿：`docs/岗位说明书-v1.7.md`（六位成员在团队频道本人直连回复，可正常聊天；平台调度不冒充其他岗位；聊天不自动建任务卡）
- MVP 方案 v0.2：`docs/MVP方案-v0.2.md`
- Claude Code 只读自动联调通过：`smoke-tests/claude-readonly/result.md`
- 已完成 M1 和基础任务流程：本地首页、六岗位库、新建任务、任务详情、状态流转、手动任务包、交付/产物登记、时间线。
- 已完成团队频道直连：六岗位头像与职称、输入 `@` 自动补全成员、点成员卡插入点名、`@所有人` 会让六位各自回复、消息本地保存、点名计数、待回复动画、3 秒轮询、错误提示和“转成任务卡”按钮。
- 已完成任务回收站：任务详情可“移入回收站”；看板默认隐藏；顶部“回收站”可恢复或输入任务标题确认永久删除。
- 已接入轻量蒸馏 SOP：3 条核心 SOP 生效；图像 SOP 自动注入任务包；多人点名后端确认；任务归档自动生成候选经验卡。
- 已完成 v0.4.1：计划门、审批门、最小上下文、结构化交接、追踪；ffmpeg/auto-editor 粗剪、无损切段、LosslessCut/Shotcut/Kdenlive 精剪；字幕转写/校对/离线配音；rembg 去背景、图像后期与 Blender 多角度渲染均接入任务详情页和本地执行器。
- 尚未做：规则库／经验卡独立页面、可选依赖 Upscayl 的安装与验证、Whisper 模型权重下载。

## 启动

```powershell
cd ai-collab-platform
.\scripts\run_server.ps1
```

然后在本机浏览器打开：

```text
http://127.0.0.1:8787
```

平台只监听 `127.0.0.1`，不要把这个端口转发到公网或局域网。

桌面快捷方式：

- 桌面快捷方式：`本地 AI 协作台.lnk`（可由 `scripts/launch_platform.py` 创建）
- 双击后自动检查本地服务；没启动就在后台启动，再打开团队频道。
- 图标文件：`app/static/app.ico`；后台服务日志：`data/logs/server.log`。

页面入口：

- `http://127.0.0.1:8787/team`：团队频道（推荐入口）
- `http://127.0.0.1:8787/`：任务看板
- `http://127.0.0.1:8787/roles`：六岗位说明书
- `http://127.0.0.1:8787/tasks/new`：新建任务卡

## 数据位置

- 数据库：`data/platform.db`
- 产物：`data/artifacts/`
- 自动执行日志：`data/runs/`
- 备份：`data/backups/`

数据库第一次启动自动初始化并写入六岗位 v1.7 种子数据和 3 条生效 SOP；重启不会丢任务。

## 测试

```powershell
cd ai-collab-platform
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## 当前任务流程

```text
草稿 -> 待确认 -> 待执行 -> 执行中 -> 待复核 -> 待老板拍板 -> 已归档
                                  \-> 已打回 -> 重新打开
```

- 手动任务包：复制给 DeepSeek、豆包、opencode 或 Claude Code 写入型任务。
- 豆包免费文本模型负责文案、图像创意、提示词和画面建议；Codex 负责用免费 Seedream 模型出图，并用 Photoshop / ffmpeg 做本地图片后期。视频生成已停用。
- 登记交付：填写交付说明和可选产物路径；执行中的任务会自动进入待复核。
- 打回/退回必须写原因。

## 计划门、审批门、交接与追踪（v0.4.1）

- 新建任务可勾选“先提交计划并由老板批准”：有该标记时，没有已批准计划不能提交确认。
- 任务详情可填写执行计划草稿、批准/驳回；已批准计划自动写进任务包。
- 任务带风险标记时，“开始执行”前必须在审批区有对应的已批准记录；审批只对本次任务生效。
- “不做什么 / 成本上限 / 停止条件 / 上下文引用”进入最小上下文快照；生成任务包时自动带上。
- 结构化交接包含原因、目标、约束和已有产物；老板确认接手后才变更主负责人。
- `trace_spans` 记录任务创建、输入检查、计划、审批、上下文、交接、状态变化、本地工具运行和交付；任务详情可查看。

## 本地媒体工作流（v0.4.1）

四个任务模板支持页面运行：`视频剪辑（粗剪→精剪）`、`字幕转写与配音`、`图像后期（去背景/放大）`、`Blender 3D/合成自动化`。任务进入“执行中”后，在详情页选动作、填输入路径和 JSON 参数；勾选“只预演”只出计划，不生成媒体成品。所有输出写到 `data/runs/task_<任务号>/run_<运行号>/`，源文件只读，不覆盖。

外部媒体工具（ffmpeg、Shotcut、Kdenlive、Audacity、Blender、LosslessCut、Upscayl 等）不随仓库分发，可通过 `PATH` 或 `AI_COLLAB_*` 环境变量指定本机路径。

命令行入口默认也是预演；确认后加 `--execute`：

```powershell
.\.venv\Scripts\python.exe scripts\video_workflow.py probe .\素材.mp4 --output-dir .\data\runs\manual --execute
.\.venv\Scripts\python.exe scripts\video_workflow.py rough-cut .\素材.mp4 --mode silence --execute
.\.venv\Scripts\python.exe scripts\video_workflow.py auto-cut .\素材.mp4 --export shotcut --execute
.\.venv\Scripts\python.exe scripts\video_workflow.py lossless-cut .\素材.mp4 --start 00:00:01 --end 00:00:05 --execute
.\.venv\Scripts\python.exe scripts\video_workflow.py refine-handoff .\素材.mp4 --clips "0-3,5-8" --execute
.\.venv\Scripts\python.exe scripts\subtitle_workflow.py extract-audio .\素材.mp4 --execute
.\.venv\Scripts\python.exe scripts\subtitle_workflow.py transcribe .\素材.mp4 --model-dir .\models\whisper-small --execute
.\.venv\Scripts\python.exe scripts\subtitle_workflow.py validate .\字幕.srt --execute
.\.venv\Scripts\python.exe scripts\subtitle_workflow.py tts .\字幕.srt --video .\素材.mp4 --execute
.\.venv\Scripts\python.exe scripts\image_post_workflow.py convert .\原图.png --format jpg --width 1920 --fit contain --execute
.\.venv\Scripts\python.exe scripts\blender_workflow.py inspect .\场景.blend --execute
.\.venv\Scripts\python.exe scripts\blender_workflow.py render-views .\场景.blend --resolution 640 --samples 8 --execute
```

能力边界：

- 视频：ffmpeg 负责确定性粗剪/无损切段；auto-editor 31.12.0 可自动识别静音/节奏并导出 Shotcut、Kdenlive 或 EDL；LosslessCut 3.70.2 提供图形界面快速无损剪切；Shotcut、Kdenlive 负责人工精剪。自动粗剪结果必须人工复看，视频生成继续停用。
- 字幕：faster-whisper 已安装，但默认不下载模型权重；需填本地 `model_dir`，或明确传 `--allow-download`。机器字幕必须校对。
- 配音：只用 Windows 本机 `System.Speech` 系统语音，不启用声音克隆，不调用云配音；可用本机语音“Microsoft Huihui Desktop（zh-CN）”。
- 图像：ffmpeg 可做尺寸/格式/裁切；rembg 2.0.93 + onnxruntime 已安装，已缓存 `u2netp` 本地模型，可实际去背景并输出透明 PNG，也支持传 `model=u2net` 使用更大模型。AI 放大 Upscayl 尚未安装，页面会标记不可用，本次不自动安装。
- Blender：打开 `.blend` 的副本做后台多角度 CPU 渲染，保留原始工程；不使用第三方付费插件或 Premium。

## 12306 余票低频监控（不自动下单）

- 脚本：`scripts/ticket_monitor.py`，只读取 12306 公开查询页信息，使用普通低频会话；不保存账号密码、不绕过验证码、不自动提交订单或付款。
- 查询一次：`.\.venv\Scripts\python.exe scripts\ticket_monitor.py check --from 北京南 --to 上海虹桥 --date 2026-12-20 --trains G1,G3 --seats 二等座,一等座`
- 低频守候：`.\.venv\Scripts\python.exe scripts\ticket_monitor.py watch --from 北京南 --to 上海虹桥 --date 2026-12-20 --seats 二等座 --interval 60 --beep --open-on-hit --stop-on-hit`
- 轮询间隔最少 30 秒；命中时只提醒/打开官方购票页并保存 JSON，提交订单和支付由本人完成。

## 团队频道（v0.3.0 本人直连）

- `@平台调度`：本机任务板程序，回答进度和操作指引；不调用大模型、不冒充其他岗位。
- `@DeepSeek`：调用已加密保存的 DeepSeek API（默认 `deepseek-flash`），单次回复限制 900 tokens。
- `@豆包`：调用火山方舟文本 Chat API，继续遵守 `free_only`；免费额度不足会停止，不会自动改用付费额度。
- `@Claude Code`：调用本机 Claude Code CLI；使用 `haiku`、低 effort、禁用全部工具、开启 `safe-mode`，单次最多 0.03 美元。
- `@opencode`：调用本机 opencode CLI；使用只读 `plan` 代理、`--pure` 和免费模型 `opencode/deepseek-v4.1-flash-free`。
- `@Codex`：调用本机 Codex CLI；使用 `--ephemeral --ignore-user-config --sandbox read-only`，通过本机加密保存的 DeepSeek 配置作为模型提供方。
- 普通消息只留档，不调用模型；AI 回复不带 `@`，不会触发新的自动回复循环。
- `@所有人` 或一次点名 3 位以上时，页面先提示可能消耗模型额度，确认后才发送；后端 `/api/chat/messages` 也会强制检查 `confirm_multi=true`，未确认返回 409。
- 聊天窗口只做交流，不直接改文件、运行命令、下单或发布；要正式派活，点原消息下方“转成任务卡”。
- 模型或 CLI 没接通时，由“平台调度”发一条失败提示，不冒充该 AI 回复。
- 后台 `chat_agent_jobs` 记录每个回复任务的状态、模型、tokens、费用（有则记录）、耗时和错误。

## 模型执行器（任务卡执行）

- 设置页填写火山方舟 API Key、`base_url`、**文本 Model ID/ep 接入点**和**免费 Seedream 图像 Model ID/ep 接入点**（不要填中文展示名）；视频字段已移除。
- 额度模式默认 `free_only`：免费额度/配额不足时标记失败并停止，不会自动改用付费额度。
- 负责人是豆包的“待执行”任务，点“开始执行”会进入执行中并自动调用方舟 `POST /chat/completions`，交付文案/创意/提示词。
- 负责人是 Codex 且标题/描述（含引用任务）出现图像关键词的任务，点“开始执行/让 Codex 出图”会调用免费 Seedream 图像接口；成功图片写到 `data/artifacts/task_<id>_codex_image_<run_id>.(png|jpg)`，并以 Codex 身份在频道交付。
- 每次调用写入 `runs`（模型、状态、用时、tokens、错误类型、日志路径）；豆包文本产物写到 `data/artifacts/task_<id>_doubao_run_<run_id>.md`，任务进入“待复核”。
- 失败（超时、网络、鉴权、模型/接入点错误、免费额度不足）会把任务标记为“失败”，并在频道由平台调度发失败通知。
- 图像生成：`POST /images/generations`，使用免费 Seedream 的 `image_model`（当前实测 `Doubao-Seedream-4.0`，实际模型 `doubao-seedream-4-0-20260415`），`size=2K`、无水印，返回 URL 后立即下载（官方 URL 仅保留 24 小时）。
- 视频生成已按要求停用：设置页不显示视频字段，带视频生成关键词的 Codex 任务只显示停用提示，不调用视频接口。
- 豆包文字与 Codex 图像执行器都遵守 `free_only`；额度/配额不足会停止并标记失败。

## 轻量蒸馏与生效 SOP（v1.0）

- 规则库 `rules` 表中有 3 条 `active` SOP（2026-12-16 生效）：
  - `SOP-IMG-01`：免费出图与本地后期（`scope=image`）
  - `SOP-CHAT-01`：团队频道直连与角色路由（`scope=team_chat`）
  - `SOP-LEARN-01`：成功任务后的轻量蒸馏（`scope=workflow`）
- `generate_packet()` 会为 Codex／豆包的图像相关任务自动附加生效的 `image` SOP；豆包的图像创意类文本任务也会带入当前 SOP。
- 任务归档时自动生成 `experience_cards` 候选经验卡（`pending_review`），并在频道通知；候选不会自动进规则库。
- 经验卡接口：`GET /api/experience-cards` 查看；`POST /api/experience-cards/{id}/decide` 传入 `accepted`／`rejected`／`backlog`。只有 `accepted` 才会以 `draft` 状态进入 `rules`，还需老板后续审阅或重复样本验证。
- 规则库／经验卡页面入口尚未实现；当前通过数据库和后端接口工作。

## 回收站与删除

- 任务详情页按钮“移入回收站”会把任务从看板隐藏，但保留任务、时间线、产物记录，可恢复原状态。
- 顶部“回收站”页面可恢复任务；永久删除必须输入任务标题确认，且只允许删除已在回收站里的任务。
- 永久删除会移除本地数据库里的任务和相关记录，不会自动删除磁盘上的外部文件。
