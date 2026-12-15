# 微信 Agent 现行流程与维修手册

核实日期：2026-11-09。维护入口：`~/key_ctrler/WECHAT_PIPELINE.md`。
本文记录运行链路、用户约束和验收边界；不是宣告全部功能已修复。
旧文档中的 Qwen 优先、等待高清、重置次数清积压均不再适用。API 发起始终单并发，只读处理不持有全局日历锁。
代码与本文冲突时先查真实调用和证据，报告冲突，不照抄旧规则。

## 先读与定位

后台维修开始前必须读本文和 `~/.openclaw/workspace-wechat/AGENTS.md`。
启动器在执行时统一附上必读要求，旧 request 也适用；这不等于能证明模型真的读懂了。
先定位失败所处步骤、准确消息键、source SHA、异常和回执，再选择最小改动。
历史证据只定向搜索人物卡/对应会话/时间窗，禁止把全部历史灌给 LLM。

## 消息与媒体主流程

```mermaid
flowchart TD
    W[Windows 微信 Hook] --> B[wechat-pc-bridge.js 轮询消息]
    W --> M[wechat-pc-media.js 中清拉取与解密]
    B --> I[wechat-ingest.js 接收及持久化]
    M --> S[media/by_sha 原文件 + manifest 来源证据]
    S --> I
    P[Phone AI 手机请求] --> X[18790 代理与 OpenClaw 18789]
    X --> A[交互任务 最高优先级]
    I --> A
    I --> Q[持久化后处理任务]
    Q --> N[新消息优先领取]
    N --> V[只读筛选/图片或文件识别]
    V --> T{需要日历写入?}
    T -->|否| K[档案/摘要或有证据的无操作结论]
    T -->|是| C[日历专用串行保护]
    C --> CT[calendar_tool.py 写入并核对 uid/event_id]
    CT --> O[真实业务结果校验]
    K --> O
    O -->|成功| D[成功]
    O -->|失败| R[重试 仍计入积压]
    R --> E{自动尝试预算耗尽?}
    E -->|否且空闲| N
    E -->|是| F[持久化维修请求 唤醒 Codex]
```

代码入口：
- Windows Hook/桥接：`wechat-pc-bridge.js`、`wechat-pc-media.js`。不要拿 WSL localhost 某端口不通当作 Windows Hook 未启动的证据；实际宿主从现行服务配置核对，不硬编码旧网关 IP。
- ingest/调度：`wechat-ingest.js`、`postprocess-repair.js`（选择器在 ingest 的实际导入模块中继续定位）。
- 媒体：`~/.openclaw/workspace-wechat/skills/wechat-media/` 内 `distill_media.py`、`media_lib.py`、`vision_pipeline.py`、`media_dispatch.py`。
- 日历：`skills/wechat-calendar/`，写入只能通过 `calendar_tool.py`；禁止直接改 `calendar/tasks.ics`。
- 展示：`wechat-dashboard/server.js` 的 `canonicalQueueCounts` 合并 job 与 manifest 并去重。只看 jobs 文件不能代替网页真实总数。

### 图片与附件

只识别与消息键绑定的真实中清图，不等待高清、不主动补高清。
Hook 的中清自动拉取与模型识别是两个步骤：缺中清时先查 Hook 下载/解密/身份映射。
`fileType=2`、文件名或 captured_tier 标签都不能单独证明图片是中清。
中清 SHA 与缩略图 SHA 相同、仅有 thumbnail 或身份不匹配时，不得伪提升为中清。
文件摘要必须打开原文件；Excel 用精确表格解析，保留行列对应关系，不能凭几行片段猜整张监考表。
广告来源先筛选；不因清晰图后来到达而对无关广告重复识别。

## 模型与优先级

```mermaid
flowchart LR
    A[识别/初筛/整理任务] --> B[Antigravity 订阅 Flash]
    B -->|失败/超时/冷却| C[Gemini Flash API 回退]
    B -->|成功| D[校验实际结果]
    C --> D
    E[任意积压数量] --> F[禁止 API 并发 全局单路回退]
    F --> D
```

后台禁止 Pro、Argon、auto、Ollama；Pro 留给用户主动问答。
API 每月额度会恢复，不把某个月耗尽写成永久不可用。
2026-11-09 用户撤销 API 并发授权：积压超过50也禁止并发。ingest 普通槽位3、恢复槽位1只用于正常订阅调度；Gemini 付费代理在所有入口之间强制单路，环境变量不得开启 burst。
这些是执行通路，不是新的业务状态；API 处理完成不能再作为旧任务重跑。2026-11-09起撤销超过50自动并发的旧授权。
Phone AI 始终最高优先级；旧媒体重试不能挡住私聊新消息。
网络故障先按 `skills/clash-network-recovery/SKILL.md` 检查日本出口依赖的跳板订阅/节点，不能只刷新 GLOBAL。
日历写入串行，但无关只读识别不得长时间持有同一全局锁。

## 三种业务状态与验收

业务只允许：新消息、重试、成功。
当前调度内部 queued/running 是领取过程，网页映射为新消息；已有失败历史的排队任务映射为重试。
不得增加 needs-review/manual_review/repair_required 等第四种业务状态。
耗尽、等待外部证据、等待修复的失败仍属于重试，仍在总数中；不能删除/归档/换标签/缩窄统计使数字变小。
网页保留新消息数、重试数、CPU/GPU、当前任务进度，不展示累计成功数。

“成功”必须有该条消息的实际业务结果：
- 图片识别保留与原图 SHA 对应的非空原文。行列不齐、合并表头、文字短或只有一次识别都可以交给在线代理判断。不得据此退回已完成记录。图片为空、来源不符、提供方失败或写入缺少回执时保留实际错误。
- 无操作：模型实际读取后判断与本人无关/广告，保存可核验依据；不能看到错误便直接改 noop。
- 日历：工具返回 ok、真实 uid/event_id，并核对相应结果；outcome unknown 必须先查现存日历和会话回执，不能盲目重放写入。
- 导出：输出文件存在且重新打开核验。
进程 exit 0、Codex 维修 receipt、单测通过均不能替代这些业务验收。

## 两次失败后的维修闭环

```mermaid
flowchart TD
    A[失败仍保留在重试积压] --> B[最多两次自动尝试 不重置 attempts]
    B --> C[request-ID 持久化 维修单通道]
    C --> D[启动前保存源码快照/哈希]
    D --> E[读手册 读请求 定位根因]
    E --> F[最小修复 + 针对性回归]
    F --> G[保存修改后源码与差异清单]
    G --> H[诊断 receipt 原任务仍未成功]
    H --> I{独立证据授权原任务修复执行?}
    I -->|否| J[保持重试 继续找根因或明确外部阻塞]
    I -->|是| K[受验证的有限执行 保留原 attempts 与历史]
    K --> L{原 processor 真实成功?}
    L -->|是| M[成功]
    L -->|否| J
```

普通维修不直接重放原消息、不手工改队列。现有 `repair_execution` 是带 fix_id、源 SHA、身份和验证证据的有限修复执行记录，不是额外状态。
维修 receipt 只表示诊断进程退出，不能自动恢复预算或凭 receipt 授权重放。
`_job_repair_already_completed` 必须检查任务已成功、repair_execution.pending=false、outcome=succeeded，且完成晚于请求；outcome=retry 不能算修好。
`terminal-resolution-v1` 仅用于其明确的终结证明；不能用该快捷分支吞掉 `verified-middle-dispatch-v2` 的实际处理。

### 重载协议

需要重载 ingest 时只用：

```bash
python3 ~/.openclaw/workspace-wechat/skills/wechat-media/controlled_ingest_reload.py
```

此工具负责写入 drain、等待已领取任务结束、重载、健康检查、清理自身屏障。
禁止直接 restart ingest、手写或删除 ingest-maintenance-pause，禁止杀死日历写入进程。
自修复临时维护标记 `state/codex-repair/manual-maintenance.json` 与 ingest drain 不同；人工维护结束必须恢复原维修 drain timer。
