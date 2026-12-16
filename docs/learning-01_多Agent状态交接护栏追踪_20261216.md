# 学习笔记 01：多 Agent 的状态、交接、护栏、人工确认与追踪

日期：2026-12-16  
范围：第二轮学习清单第 1 步；只读学习，不修改现有平台、规则库、SOP 或工作流  
主要来源：OpenAI Agents SDK 官方文档、Google ADK 2.0、LangGraph、CrewAI（均为 2026-12-16 可访问版本）

## 一、这一步到底在学什么

多 Agent 真正难的不是“让几个模型互相说话”，而是五件事：

1. **状态**：任务现在进行到哪一步，失败后从哪里继续；
2. **交接**：一个 Agent 把任务交给另一个 Agent 时，交什么上下文、什么产物、什么责任；
3. **护栏**：哪些输入、工具调用和最终输出必须被拦住；
4. **人工确认**：哪些动作必须暂停等老板批准，批准后怎么恢复；
5. **追踪**：整个任务谁在什么时候调用了什么模型、做了什么工具、为什么停下来。

一句话：**Agent 可以在边界内自由思考和协作；状态、权限、交接和证据由平台负责。**

## 二、核心概念拆解

### 1. 状态与持久执行：任务不是“正在运行”四个字

- Google ADK 2.0 的 Workflow Runtime 是图式执行引擎，支持路由、扇出／扇入、循环、重试、状态管理、动态节点、人工确认和嵌套工作流；Task API 则把 Agent 间委派做成结构化任务。[citation:Google ADK](https://github.com/google/adk-python)
- LangGraph 把持久执行（durable execution）作为核心能力：Agent 失败后能从上次离开的地方继续，而不是整个任务重跑；同时支持人工中断（interrupts）、短期／长期记忆和调试追踪。[citation:LangGraph](https://github.com/langchain-ai/langgraph)
- OpenAI Agents SDK 用 Runs、Sessions、Tracing 记录一次执行及多轮上下文；外部资料不必全部复制到平台，关键是平台自己要知道“当前节点、上一步结果、下一次可走哪条边”。[citation:OpenAI Agents SDK](https://github.com/openai/openai-agents-python)

**给我们的启发**：现有 `tasks`＋`runs`＋`task_events` 已经有基础；下一步不是先接框架，而是明确以后是否需要“检查点字段”和“可恢复状态”。本轮只记录建议，不改表。

### 2. 交接（Handoff）：不是随口说“你来做”，而是结构化委派

OpenAI Agents SDK 把 Handoff 当作给模型使用的工具：Agent 可以把任务委派给专门负责的另一个 Agent；可以定义交接时要传入的结构化数据（例如升级原因），还可以用输入过滤器控制新 Agent 能看到多少历史对话。[citation:OpenAI Handoffs](https://openai.github.io/openai-agents-python/handoffs/)

对我们的含义：

- 一次交接至少要写清：**从谁、给谁、为什么交、目标是什么、已有哪些产物、约束是什么、哪些历史不需要带过去**。
- 不必把整段聊天原样传给下一个 Agent；应该保留“任务卡＋关键上下文＋已有产物”。
- 交接动作要写入任务事件，成为可追溯记录，而不是一条容易丢的群聊。

### 3. 护栏（Guardrails）：输入、输出、工具三层，触发即停

OpenAI Agents SDK 把护栏分成三类：[citation:OpenAI Guardrails](https://openai.github.io/openai-agents-python/guardrails/)

- **输入护栏**：检查用户输入；默认只检查第一个 Agent，也可以配置为每次交接后检查目标 Agent 的输入；
- **输出护栏**：只检查最终产出；
- **工具护栏**：绑定在工具调用前后，每次调用都检查；可以阻止调用、替换输出或触发绊线（tripwire）。

触发 tripwire 后，运行会立即停止，而不是继续让更贵的模型或工具执行。[citation:OpenAI Guardrails](https://openai.github.io/openai-agents-python/guardrails/)

另外有三个重要细节：

1. 护栏可以由更便宜／更快的模型或普通函数完成，不必都用贵模型；[citation:OpenAI Guardrails](https://openai.github.io/openai-agents-python/guardrails/)
2. 输入护栏有“阻塞执行”和“并行执行”模式：阻塞更安全，并行更快但贵模型可能已经启动；[citation:OpenAI Guardrails](https://openai.github.io/openai-agents-python/guardrails/)
3. **失败关闭（fail closed）**：参数缺失、空值、格式错误或无法安全检查时，不默认放行。[citation:OpenAI Human-in-the-loop](https://openai.github.io/openai-agents-python/human_in_the_loop/)

**给我们的启发**：

- 输入护栏：检查预算／额度、是否越权、是否含密钥、是否要求外发或删除；
- 工具护栏：调用花 money、装软件、删文件、改重要文件、外发之前和之后都检查；
- 输出护栏：验收标准、来源证据、未完成项是否标注；
- 护栏一旦触发，任务应立即停在该节点并写明原因，而不是悄悄继续。

### 4. 人工确认（HITL）：暂停、保存、批准、恢复

OpenAI Agents SDK 的 HITL 流程是：工具用 `needs_approval` 声明“需要批准”（可静态或动态）；模型发出该工具调用时，运行暂停为 interruption；批准或拒绝后，用 `RunState` 恢复原运行。[citation:OpenAI Human-in-the-loop](https://openai.github.io/openai-agents-python/human_in_the_loop/)

关键设计点：

- 审批是**运行级**的，不只在当前顶层 Agent 生效；经过交接或嵌套 `Agent.as_tool()` 的审批，也会浮到外层运行，由外层统一批准或拒绝。[citation:OpenAI HITL](https://openai.github.io/openai-agents-python/human_in_the_loop/)
- 审批决定绑定具体工具调用 ID；可以只批准这一次，也可以设置 always approve／always reject，但要明确范围。[citation:OpenAI HITL](https://openai.github.io/openai-agents-python/human_in_the_loop/)
- `RunState` 可以序列化后保存到数据库或队列，在之后、甚至另一个进程里恢复；因此必须把它当敏感执行状态保护，不能信任客户端未经认证提交的快照。[citation:OpenAI HITL](https://openai.github.io/openai-agents-python/human_in_the_loop/)
- 拒绝时可以返回自定义消息给模型，让模型知道“为什么被拒、接下来怎么改”，而不是只给一个失败码。[citation:OpenAI HITL](https://openai.github.io/openai-agents-python/human_in_the_loop/)

**给我们的启发**：

- 审批应该针对“这一次具体动作”，例如“这一次调用免费 Seedream”“这一次向外部发文件”，而不是“这个 Agent 以后都可以”。
- 任务暂停时要保存：当前状态、待批准动作、参数、原因；老板拒绝后返回清晰理由，让 Agent 调整方案。
- 审批状态和权限校验必须留在本地平台后端，不依赖前端页面相信用户点了确认。

### 5. 追踪（Tracing）：把一次工作流拆成可检查的树干和树枝

OpenAI Agents SDK 的追踪模型：

- **Trace**：一次端到端的完整工作流，带 `workflow_name`、`trace_id`、`group_id` 等；
- **Span**：Trace 内的节点，包括 runner 调用、每一轮模型调用、每个 Agent 运行、LLM 生成、函数工具调用、护栏、交接和自定义事件。[citation:OpenAI Tracing](https://openai.github.io/openai-agents-python/tracing/)

另外：

- 追踪默认采集输入／输出的一部分可能包含敏感数据，SDK 提供是否采集敏感数据的开关；也可在导出前做脱敏。[citation:OpenAI Tracing](https://openai.github.io/openai-agents-python/tracing/)
- 可以自定义追踪处理器，把 trace/span 输出到自己的后端，而不是只上传到第三方面板。[citation:OpenAI Tracing](https://openai.github.io/openai-agents-python/tracing/)
- 长任务建议把多个 Run 包进同一个 Trace，形成完整工作流视图。[citation:OpenAI Tracing](https://openai.github.io/openai-agents-python/tracing/)

**给我们的启发**：

- 我们现在有 `runs` 和 `task_events`，但还缺少统一的 `trace_id`、每个节点耗时、父节点关系、交接／护栏／审批的独立类型；以后可逐步补，不需要现在改。
- 本地追踪应默认不把密钥、完整私密对话和敏感文件内容写进日志；导出或展示前先脱敏。

### 6. 会话（Sessions）：记住该记的，限制不该一直带的

OpenAI Agents SDK 的 Sessions 自动维护多轮对话历史：运行前取历史并拼接到新输入，结束后保存用户输入、助手回复、工具调用和工具输出；可以在运行或会话层限制历史数量。[citation:OpenAI Sessions](https://openai.github.io/openai-agents-python/sessions/)

- 会话暂停等待审批后，用同一个 session 恢复，仍然延续原来的对话历史。[citation:OpenAI Sessions](https://openai.github.io/openai-agents-python/sessions/)
- 内置 `SQLiteSession` 适合本地简单应用；会话 ID 可按用户、线程或任务组织；持久化可以用文件型 SQLite。[citation:OpenAI Sessions](https://openai.github.io/openai-agents-python/sessions/)
- 注意：同一 run 里不要同时混用两种服务端／客户端续聊机制，否则状态来源会冲突。[citation:OpenAI Sessions](https://openai.github.io/openai-agents-python/sessions/)

**给我们的启发**：

- 团队频道已经有消息历史，任务已经有事件；以后应该把“频道会话”和“任务会话”分开，不让一个长期频道无限膨胀进每次提示词。
- 会话历史要能限量、能按任务清理，并在任务归档后保留摘要而不是全文无限带入。

## 三、把五种概念拼成一条可靠工作流

```mermaid
flowchart TD
    U[老板请求] --> IG[输入护栏: 预算/权限/隐私/范围]
    IG -->|触发 tripwire| STOP[立即停止并记录原因]
    IG -->|通过| ST[工作流状态节点]
    ST --> H[结构化交接: 目标/产物/约束/上下文过滤]
    H --> A[执行 Agent]
    A --> TG[工具护栏: 调用前检查]
    TG -->|需要人工确认| HITL[暂停并保存 RunState/检查点]
    HITL -->|批准| T[执行工具/模型]
    HITL -->|拒绝| A
    TG -->|通过| T
    T --> OG[输出护栏: 验收/证据/风险]
    OG -->|不通过| A
    OG -->|通过| TR[Trace: 记录 Agent/模型/工具/交接/护栏]
    TR --> D[交付或归档]
```

这条图里有三个“停”：

1. **输入不对，直接停**；
2. **动作越权，暂停等老板**；
3. **输出没证据，退回重做**。

其余时间，Agent 可以在边界内自主选择计划和工具。

## 四、其他多 Agent 框架补充了什么

| 框架 | 数据（GitHub API，2026-12-16） | 核心补点 | 对我们的参考 |
| --- | --- | --- | --- |
| OpenAI Agents SDK | 31,291★；MIT；2026-12-16 推送 [citation:GitHub](https://github.com/openai/openai-agents-python) | Handoff 是显式工具；输入／输出／工具三类护栏；HITL 审批可暂停、序列化、跨进程恢复；Trace/Span 记录；SQLiteSession 本地会话 [citation:Handoffs](https://openai.github.io/openai-agents-python/handoffs/) [citation:Guardrails](https://openai.github.io/openai-agents-python/guardrails/) [citation:HITL](https://openai.github.io/openai-agents-python/human_in_the_loop/) | **最直接的概念蓝本**；先借数据结构和规则，不必马上装 SDK |
| Google ADK 2.0 | 22,682★；Apache-2.0；2026-12-16 推送 [citation:GitHub](https://github.com/google/adk-python) | Workflow Runtime 支持图式路由、扇出／扇入、循环、重试、状态、动态节点、人工确认、嵌套工作流；Task API 做结构化 Agent-to-Agent 委派；可对 Agent 做评估 [citation:README](https://github.com/google/adk-python) | 适合指导我们以后把任务流设计成“状态图”，而不是一条直线 |
| LangGraph | 46,383★；MIT；2026-12-15 推送 [citation:GitHub](https://github.com/langchain-ai/langgraph) | 持久执行、失败恢复、人工中断、短期／长期记忆、运行追踪 [citation:README](https://github.com/langchain-ai/langgraph) | 学“每一步可保存、可恢复”，特别适合长任务和跨天接手 |
| CrewAI | 61,939★；MIT；2026-12-16 推送 [citation:GitHub](https://github.com/crewAIInc/crewAI) | **Crews** 负责角色自主协作，**Flows** 负责事件驱动、可控的工作流；两者可以组合 [citation:README](https://github.com/crewAIInc/crewAI) | 和我们“六人聊天”与“任务卡流程”两条线的分工很像；聊天偏 Crews，任务偏 Flows |

### 四个框架最值得抄的三个设计

1. **Agent 不直接操纵全局状态**：Agent 只提出行动、调用工具或发起交接；状态变更由工作流引擎／平台调度记录。[citation:Google ADK](https://github.com/google/adk-python) [citation:LangGraph](https://github.com/langchain-ai/langgraph)
2. **交接是可验证对象**：有 `from_role`、`to_role`、原因、输入／输出、限制；不是聊天里一句“你来吧”。[citation:OpenAI Handoffs](https://openai.github.io/openai-agents-python/handoffs/)
3. **审批和追踪是运行时能力**：不是提示词里写一句“先问我”，而是系统层真的暂停、记录、等决定、再恢复。[citation:OpenAI HITL](https://openai.github.io/openai-agents-python/human_in_the_loop/) [citation:OpenAI Tracing](https://openai.github.io/openai-agents-python/tracing/)

## 五、映射到本地 AI 协作台：候选适配建议（暂不实施）

### 1. 任务状态与检查点

现状：`tasks` 存主状态，`runs` 存一次执行，`task_events` 存时间线。

候选改进：

- 给每次任务执行引入 `trace_id`（一个任务一个 trace；一次子任务／重试一个 run）。
- 在 `runs` 或独立检查点表保存：`current_step`、`attempt`、`checkpoint_json`、`parent_run_id`、`resumable`。
- 状态图不用一开始就做成复杂引擎；先用明确状态和重试次数，等出现循环／扇出／长时间等待再升级。
- 失败不自动无限重试；重试有上限、原因和最后一次错误。

### 2. 结构化交接模板

以后 Agent 之间交接任务时，使用一页固定模板，而不是把聊天记录整段转交：

```text
交接编号：
发起岗位 → 接手岗位：
交接原因（一句话）：
目标与交付物：
必须保留的上下文（最多 5 条）：
已有产物 / 路径 / 证据：
约束 / 成本上限 / 禁止动作：
不需要带过去的旧信息：
接手岗位需要回传的结果：
```

设计参考：OpenAI Handoffs 支持交接时传结构化输入和 `input_filter`，控制新 Agent 可见历史。[citation:OpenAI Handoffs](https://openai.github.io/openai-agents-python/handoffs/)

### 3. 三层护栏与 tripwire

| 层 | 检查什么 | 触发后怎么做 |
| --- | --- | --- |
| 输入护栏 | 是否含密钥／隐私、是否超预算、是否要求越权、任务描述是否缺关键完成标准 | 立即停止，不创建模型调用；提示补信息或改范围 |
| 工具护栏 | 调用前检查权限、费用、路径、外部发送；调用后检查返回是否正常、是否真的执行 | 需要批准则暂停；危险动作直接阻断；返回结果不可信则停 |
| 输出护栏 | 验收项、证据、来源、未完成项、成本／tokens／耗时 | 不通过退回对应岗位，不让“假完成”进入老板拍板 |

参考 OpenAI Guardrails 的“输入只对第一个 Agent 默认生效、可扩展为交接后检查；输出只检查最终结果；工具护栏每次调用都检查；触发 tripwire 立刻停止”。[citation:OpenAI Guardrails](https://openai.github.io/openai-agents-python/guardrails/)

### 4. 人工确认（HITL）与可恢复暂停

建议的审批规则：

- **必须审批**：花钱／使用付费额度、安装软件、删除文件、覆盖原件、对外发布、改重要配置、访问新账号、提交／合并代码、读取敏感目录；
- **一次一批准**：审批绑定到具体动作和参数，默认不是永久放行；
- **暂停要可恢复**：保存待执行动作、工具参数、上下文、当前步骤；老板拒绝时返回清楚理由，让 Agent 修改；
- **快照要可信**：恢复状态由本地服务校验和读取，不接受浏览器或外部随便提交的运行快照。[citation:OpenAI HITL](https://openai.github.io/openai-agents-python/human_in_the_loop/)

### 5. 本地追踪（Tracing）

建议平台内部用 Trace／Span 视角统一观察一次任务：

```text
trace_id：任务 #4
├─ span：用户输入（已脱敏）
├─ span：岗位路由 / 交接
├─ span：模型调用（模型、tokens、耗时）
├─ span：工具调用（工具名、参数摘要、结果摘要）
├─ span：护栏检查（通过 / 驳回 / tripwire）
├─ span：人工审批（等待时长、决定）
└─ span：最终输出与验收
```

参考 OpenAI Tracing 的 Trace/Span 模型和“可关闭敏感数据采集／导出前脱敏／自定义处理器”。[citation:OpenAI Tracing](https://openai.github.io/openai-agents-python/tracing/)

### 6. 会话与记忆策略

- 团队频道和每个任务使用不同会话 ID，不把整个频道的无限历史带进每个任务。
- 每个角色维护自己的短期会话；任务归档后保留摘要、产物和关键决定，不保留无限全文。
- 历史窗口有上限；超出后先压缩成“当前目标、已确认决定、未解决项、关键证据”，再继续。[citation:OpenAI Sessions](https://openai.github.io/openai-agents-python/sessions/)
- 本地 `SQLiteSession` 的设计说明文件型 SQLite 可以承担简单本地会话；我们已有 SQLite，不必另起数据库。[citation:OpenAI Sessions](https://openai.github.io/openai-agents-python/sessions/)

## 六、学习后建议：先做什么，暂时不做什么

### 现在只记录、不改平台

1. 暂时不引入 OpenAI Agents SDK、ADK、LangGraph、CrewAI 中的任何一个；我们当前的任务板和六岗位不需要整体迁移。
2. 先形成一份“状态／交接／护栏／人工确认／追踪”的本地规范草案；等老板决定后再改数据库和接口。
3. 如果以后只选一个最小改造，优先顺序建议是：
   - ① 先给现有 `task_events`／`runs` 加统一的 trace 视角（最适合当前平台，改动最小）；
   - ② 再加结构化交接模板；
   - ③ 再把审批门和 tripwire 做成代码强制；
   - ④ 最后才考虑可恢复检查点和状态图引擎。

### 不建议照搬的地方

- 不要把供应商默认的云端 Trace 面板当唯一追踪；我们的数据边界是纯本地。
- 不要把所有工具都设为自动批准；也不要把“审批”只写在提示词里。
- 不要把完整聊天、完整模型输入输出和敏感文件原文写进 trace；要看证据时只留摘要和路径。
- 不要在任务流程图里一开始就做循环、扇出／扇入、嵌套子图；先用线性状态机跑顺，复杂能力等真实需求出现再加。
- 不要同时维护两套会话来源（例如外部服务历史和本地 SQLite 历史）而不明确谁优先，容易产生冲突。[citation:OpenAI Sessions](https://openai.github.io/openai-agents-python/sessions/)

## 七、对比总表

| 关注点 | 最佳参考 | 我们平台当前基础 | 建议下一步（后议） |
| --- | --- | --- | --- |
| 任务状态 | ADK Workflow、LangGraph durable execution | `tasks` 状态流转、`runs`、`task_events` | 先增加 trace_id 和步骤记录；复杂图引擎暂缓 |
| 交接 | OpenAI Handoffs、ADK Task API | 手动“转成任务卡”、任务包 | 增加结构化交接卡和上下文过滤 |
| 护栏 | OpenAI Guardrails | 有规则文字和审批门，但强制力不统一 | 输入／工具／输出三层，触发后立即停止并记录 |
| 人工确认 | OpenAI HITL、ADK tool confirmation | 已有任务审批状态和部分确认弹窗 | 审批绑定具体动作，暂停可恢复，拒绝理由回传给 Agent |
| 追踪 | OpenAI Tracing、LangGraph debugging | `runs`＋`task_events` | 用本地 trace/span 统一观察模型、工具、交接、审批 |
| 会话 | OpenAI Sessions | 频道消息＋有限历史拼装 | 频道会话与任务会话分开；历史限量并定期总结 |

## 八、结论

第 1 步学到的核心不是某个框架 API，而是五个固定角色：

- **平台**：保存状态、执行护栏、决定能不能继续；
- **调度**：按任务图决定下一步和交接；
- **Agent**：在允许的边界内自主解决问题；
- **老板**：只对高风险、偏好和最终交付做决定；
- **证据**：每次交接、工具、审批、输出都留下可检查记录。

这一步只形成学习笔记和适配草案，没有改现有工作流。按顺序下一步是第 2 步：**计划先行＋审批门＋最小上下文**。

## Sources

- [OpenAI Agents SDK](https://github.com/openai/openai-agents-python)
- [OpenAI Handoffs](https://openai.github.io/openai-agents-python/handoffs/)
- [OpenAI Guardrails](https://openai.github.io/openai-agents-python/guardrails/)
- [OpenAI Human-in-the-loop](https://openai.github.io/openai-agents-python/human_in_the_loop/)
- [OpenAI Tracing](https://openai.github.io/openai-agents-python/tracing/)
- [OpenAI Sessions](https://openai.github.io/openai-agents-python/sessions/)
- [Google ADK 2.0](https://github.com/google/adk-python)
- [LangGraph](https://github.com/langchain-ai/langgraph)
- [CrewAI](https://github.com/crewAIInc/crewAI)
- [GitHub API](https://api.github.com/)

## Confidence Assessment

**High Confidence（90%+）**：Handoffs、Guardrails、HITL、Tracing、Sessions 的概念与流程来自官方文档；ADK、LangGraph、CrewAI 的功能来自各自仓库 README；star、fork、推送时间和许可证来自 2026-12-16 GitHub API。

**Medium Confidence（70–89%）**：“映射到本地平台”的具体改造顺序是基于我们当前 FastAPI＋SQLite 结构和六岗位业务做的适配建议，后续需要实际设计与测试。

**Lower Confidence（50–69%）**：是否需要完整状态图、检查点或会话服务，取决于未来任务规模和跨天长任务频率；当前只保留候选。

## Research Methodology

1. 读取四个项目的 GitHub 元数据（stars、forks、pushed_at、license）。
2. 深读 OpenAI Agents SDK 官方 Handoffs、Guardrails、HITL、Tracing、Sessions 文档。
3. 读取 Google ADK 2.0、LangGraph、CrewAI 的 README，交叉核对状态、委派、人工确认、追踪能力。
4. 把概念映射到本地平台的 `tasks`、`runs`、`task_events`、审批门和频道历史，仅形成候选建议。
5. 本轮只写学习笔记，未修改平台代码、规则库、SOP、任务流程，也未安装新工具。

**Prepared By：** 阿c（Codex）  
**Date：** 2026-12-16  
**Status：** Step 1 Complete；只读学习，等待老板决定是否继续第 2 步
