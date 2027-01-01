# 多 Agent 联动统一事件协议与扩展指南

> 文档用途：说明肥鱼「Agent 联动」的底层事件协议，以及第三方如何接入任意 AI Agent（不改肥鱼代码，或新增一个内置 Agent 各需要做什么）。
> 读者：想把自家 Agent / CLI 工具接入肥鱼联动的开发者与集成方。

---

## 1. 架构总览：本地文件事件总线（不访问外网）

```
Agent 侧（写方）                          肥鱼侧（读方）
┌──────────────────────────┐            ┌────────────────────────────────────┐
│ 插件 / hooks / 直读适配    │   追加写    │ ByteOffsetTailer 字节偏移增量 tail   │
│ Claude Code hooks 脚本    │  ────────▶ │ （1.5s 轮询线程，不回放历史）        │
│                          │  JSONL 文件 │   ↓ normalize_event_state 归一      │
│ Cursor/OpenCode 直读适配  │            │   ↓ 六态词汇                        │
└──────────────────────────┘            │ AgentLinkManager 状态机             │
                                        │   → 动画切换 / 气泡 / 音效           │
                                        └────────────────────────────────────┘
```

- **通信方式**：纯本地文件追加写 + 增量读，全程不访问网络。等你批准只弹提示气泡，批不批回 Agent 自己的界面。
- **读方保证**：byte-offset tail 不回放历史事件；文件不存在时静默空转；半行缓冲不丢事件；单次读取有界（64KB）。
- **默认开关**：Claude Code（本机、WSL）、Antigravity、Gemini 默认开，Cursor、OpenCode 默认关。肥鱼隐藏时监视器照常跑，
  气泡改由灵动岛记下。

## 2. 统一事件协议（写方契约）

### 2.1 事件文件位置

走统一通道的 Agent，事件文件固定为：

```
<config.dir>/agent-events/<agent>.jsonl
```

`<config.dir>` 按平台：

| 平台 | 路径 |
|---|---|
| Windows | `%APPDATA%\big-fat-fish\agent-events\` |
| macOS | `~/Library/Application Support/big-fat-fish/agent-events/` |
| Linux | `~/.config/big-fat-fish/agent-events/` |

### 2.2 JSON 行格式

文件每行一个 JSON 对象（JSON Lines，UTF-8 追加写）：

```jsonc
// 形态一：事件名（推荐，肥鱼按内置映射归一为状态）
{"ts": 1750000000.0, "agent": "myagent", "event": "PreToolUse", "tool": "bash"}

// 形态二：显式状态（直接给六态词汇，优先级最高）
{"ts": 1750000000.0, "agent": "myagent", "state": "working"}
```

| 字段 | 必填 | 说明 |
|---|---|---|
| `ts` | 建议 | 事件时间戳（秒，浮点）。肥鱼当前不校验，但写方应带，便于排查 |
| `agent` | 建议 | Agent 标识（与文件名一致即可）；肥鱼以监视器的 agent_key 为准 |
| `event` | 二选一 | 事件名，见 §2.4 内置映射；不认识的会被忽略 |
| `state` | 二选一 | 显式状态，必须是 §2.3 六态词汇之一；优先于 `event` |
| `tool` | 可选 | 工具名（小写），用于「过程汇报」气泡（如 `bash` → 「正在跑命令」） |
| `sessionId` | 可选 | 会话标识。目前只有 Claude Code 通道消费：同一 Agent 的多个会话写同一个文件时，按它分别记账（见 §3.1） |
| `ntype` | 可选 | 仅 `event: "Notification"` 时有意义：Claude Code 的通知类型（`permission_prompt` 等，见 §3.1） |

### 2.3 六态状态词汇（读方统一词汇）

| 状态 | 含义 | 肥鱼反应 |
|---|---|---|
| `thinking` | 思考中/刚接受指令 | 联动动作池轮换（写代码/吃Token…），可选「开始干活」气泡 |
| `working` | 执行中 | 同上 |
| `attention` | 需要用户注意（如回合结束待确认） | 重要气泡「需要你看一眼～」或并入完成确认 |
| `error` | 出错 | 重要气泡「好像遇到报错了…」+ error 音效 |
| `idle` | 空闲 | 恢复待机动画；busy→idle 触发「干完活啦」完成通知（默认开） |
| `sleeping` | 休眠 | 同 idle |

### 2.4 内置事件名 → 状态映射

写方若不想直接给 `state`，可使用以下事件名（与 Claude Code hooks 事件名兼容）：

| 事件名 | 状态 |
|---|---|
| `SessionStart` / `SessionEnd` | `idle` |
| `UserPromptSubmit` | `thinking` |
| `PreToolUse` / `PostToolUse` | `working` |
| `PostToolUseFailure` | `error` |
| `Stop` / `SubagentStop` | `attention` |
| `StopFailure` | `error` |
| `error` / `idle` / `thinking` | 同名状态 |

不在表内的事件名**一律忽略**（绝不默认当成 working，防止 transcript 类密集写入过度触发）。

### 2.5 写方注意事项（对接清单）

1. **追加写**（append），UTF-8 编码；PowerShell 写入方建议 `-Encoding UTF8`（读方已兼容首行 BOM）。
2. **去重**：连续相同状态不要重复落盘（状态切换瞬间可能抖出重复事件，重复行会占住肥鱼端换帧节流位）。
3. **轮转**：事件文件超过约 1MB 时轮转（如 `myagent.jsonl` → `myagent.jsonl.1`，只留一代）；读方通过文件身份识别自动适配，无需特殊处理。
4. **绝不阻塞宿主**：写事件失败时静默放弃——联动是锦上添花，不能影响 Agent 本体。
5. **隐私红线**：只写状态/事件元数据（状态、事件名、工具名），**不要**把代码内容、命令全文、文件内容、屏幕信息写进事件文件。

## 3. 内置的接入模式

| Agent | 模式 | 事件来源 | 是否写外部配置 |
|---|---|---|---|
| Claude Code | hooks 注入 | 向 `~/.claude/settings.json` 注入官方 hooks，落地脚本把事件写 `agent-events/claude.jsonl` | 注入/卸载 hooks（弹窗同意） |
| Claude Code (WSL) | hooks 注入 | 同上，但注入的是 WSL 默认发行版里的 `~/.claude/settings.json`（经 `wsl.exe` 读写）；事件仍写 Windows 侧的 `agent-events/claude_wsl.jsonl`（发行版里是 `/mnt/c/…`）。仅 Windows | 注入/卸载 hooks（弹窗同意） |
| Cursor | transcript 直读 | 直接 tail `~/.cursor/projects/**/agent-transcripts/*.jsonl`（官方转写文件，按 role/content 解析） | 否 |
| Antigravity | 对话库直读 | 只读 `~/.gemini/antigravity*/conversation_summaries.db`；只报逐会话更新（会话小鱼、看板），不走六态 | 否 |
| Gemini 桌面客户端 | 界面直读 | UI 自动化看客户端显示出来的侧栏和窗口；同上，只报逐会话更新 | 否 |
| OpenCode | 数据库直读 | 只读 `~/.local/share/opencode/opencode.db` 的 `event` 表（rowid 增量） | 否 |

给新 Agent 选择接入模式的判断依据：

- **Agent 有插件/hook 机制** → 优先「hook 注入 + 统一协议写文件」（模式同 Claude Code），这是侵入最小、协议最稳的方式。
- **Agent 有现成的本地事件源**（transcript/日志/SQLite）→ 可以像 Cursor/OpenCode 那样写直读适配器（需要改肥鱼代码，见 §5）。
- **Agent 什么都没有** → 只要它能执行任意命令（几乎都能），就可以让它周期性地往统一协议文件追加一行 JSON——配合 §4 的自定义通道，零代码接入。

### 3.1 Claude Code 通道细节（`claude` / `claude_wsl`）

两个通道共用 `ClaudeCodeMonitor`，纯逻辑在 `pet/claude_hooks.py`。

- **hook 脚本**：`agent-events/claude_event_hook.sh`，POSIX sh，由 hook 命令 `source` 执行，只用 shell 内建命令；事件名 / Agent 名 / 输出文件经环境变量（`DSH_PET_EVENT` / `DSH_PET_AGENT` / `DSH_PET_OUT`）传入，所以两个通道是同一份脚本。Windows 上 Claude Code 用 Git Bash 跑 hook（命令带 `"shell": "bash"`）；找不到 Git Bash 才回退到 PowerShell 脚本。脚本只读 stdin 的前 4096 字节：需要的字段都排在最前面，而 `PostToolUse` 的载荷可以有几百 KB。只有 `Stop` 另读末尾 64 KB（见下一条「停下来等后台 agent」）。
- **注入的事件**：`PreToolUse` / `PostToolUse` / `PostToolUseFailure` / `Stop` / `StopFailure` / `SessionStart` / `SessionEnd` / `UserPromptSubmit` / `Notification`。hook 全部同步执行——事件顺序即落盘顺序（异步 hook 会让 `Stop` 抢在迟到的工具事件前面）。
- **加载记录（附加事件 `InstructionsLoaded`）**：Claude Code 每加载一个指令文件报一次（`CLAUDE.md`、它 `@` 引用的、规则文件、进到子目录时遇到的）。
  它和联动通不通无关：**不在 `HOOK_EVENTS` 里**（`EXTRA_HOOK_EVENTS`），旧的安装没有它也不报「缺 hooks」；重新安装时和别的事件一起写进去，
  没有 Git Bash 的 Windows（PowerShell 回退）不装。这个事件的 `DSH_PET_OUT` 指向**另一个文件** `agent-events/<agent>.loads.jsonl`，
  一行一条：`ts` / `agent` / `sessionId` / `file` / `type`（`User` / `Project` / …）/ `reason`（`session_start` / `include` / `nested_traversal` /
  `path_glob_match` / `compact`）/ `parent`（谁引用的）/ `cwd`。会话记账读的是 `<agent>.jsonl`，看不到它。文件超过 1 MB 时肥鱼启动会裁到最新的
  512 KB（`claude_hooks.trim_loads`）。载荷形状 2027-01-01 在 Claude Code 2.1.310 上实机抓过。读它的是配置全景的指令清单（`docs/config-panorama.md`）。
- **多会话收敛**（`ClaudeSessionTracker`）：按 `sessionId` 分别记「忙 / 不忙」，Agent 级状态 = 任一会话在忙。一个会话收工而别的还在忙时只弹一条提示，不切待机；最后一个会话收工才走完整的完成流程。
- **与 §2.4 通用映射的差异**：`PostToolUseFailure` 算 `working`（工具失败后回合照常继续，回合失败是 `StopFailure`）；`SessionStart` 不产生状态（自动压缩上下文会在回合中途触发它）；非忙状态只在该会话此前确实在忙时才上报。
- **停下来等后台 agent**：Claude 派出后台 agent 后会先结束这一回合，它们干完再把会话叫起来。这时的 `Stop` 带着还在跑的 `background_tasks`（Claude Code 自己给的，2.1.310 核对过），
  脚本只记一个 `"bg":1`，收敛器让会话留在 `working`：不算收工，没有「等你」。只认 `subagent` 和 `workflow`——后台命令可能是一直开着的开发服务器，定时唤醒也不算。
  收场靠下一个不带 `bg` 的 `Stop`、`idle_prompt`（后台 agent 还在时 Claude Code 不发它）；桌面版不发 `idle_prompt`，所以另有保底：15 分钟没有任何事件就按收工处理。
  旧版 Claude Code 没有这个字段，行为照旧。代价：Claude 一边派 agent 一边问了你问题时，要等 agent 干完才报「等你」。
- **等待批准**：`Notification` 且 `ntype` 为 `permission_prompt` / `elicitation_dialog` → 挂一条常驻提示；同一会话的下一个事件到来即视为已答复（Claude Code 没有「用户已答复」事件）。`ntype: idle_prompt` 用来释放被 Esc 打断的会话（打断不发 `Stop`），挂着的提示也一并收掉。
- **会话标签（`SessionMeta`）**：`UserPromptSubmit` 与 `Stop` 两个回合边界上，脚本在事件行之后再追加一行 `{"event":"SessionMeta","sessionId":…,"project":…,"title":…}`。`project` 是工作目录的最后一段；`title` 取自 transcript（hook 输入的 `transcript_path`）末尾 128KB：有用户改的名字（`custom-title`）就用它的最后一个，没有才用最后一个自动标题（`ai-title`），取不到为空。两个值都是原样截出的 JSON 字符串片段，截到第一个反斜杠为止（不带转义序列）；单独成行是为了拼坏时只丢这一行。这是脚本里主要的额外开销：每回合两次、各一次 `tail`（实测 Git Bash +55ms、WSL +5ms，2026-10-10，3MB transcript）；工具事件不读 transcript。
- **逐会话更新**：收敛器另出一路 `session_update(agent_key, {sessionId, phase, title, project, …})`，`phase ∈ working / waiting / resting / gone`，
  供会话小鱼和灵动岛用；`SessionMeta` 另带 `cwd`、`transcript`、`model`，有值才出现。主肥鱼走的 Agent 级状态管线不受影响。
  小鱼的生灭、认领、冻结、详情卡见 [会话小鱼](session-fish.md)，跳转见 [跳到对话](session-jump.md)，岛上的会话汇总见 [灵动岛](island.md)。
- **进程不在了的会话**：Claude Code 被直接杀掉时不发 `SessionEnd`。监视器每 60 秒读一次运行清单（WSL 是一次 `wsl.exe`）核对（进程号 + 进程启动时间都对得上才算活着），
  进程已不在的会话按 `SessionEnd` 处理，卡在「工作中」的 Agent 级状态也随之归位。
- **事件文件归肥鱼所有**：启动时先建好空文件（避免首批事件被防回放跳过）；超过约 1MB 且没有会话在忙时由读方清空——写方是 shell 脚本，没法自己轮转（§2.5 第 3 条的例外）。
- **WSL**：只支持默认发行版。读写发行版内的 settings.json 不走 `\\wsl.localhost` 共享（经共享原子替换会把文件权限重置成 644），而是在发行版内写临时文件、照抄原权限再 `mv`；是软链接就换它指向的那份。读到写之间文件变了、传过去的内容不完整、
  或读出来有解不开的字节，都不写。所有 `wsl.exe` 调用都在后台线程并带 `CREATE_NO_WINDOW`。

## 4. 自定义 Agent 通道（不改肥鱼代码）

肥鱼支持声明任意数量的自定义联动 Agent：肥鱼对其事件文件做**只读监听**（统一协议），不写任何外部配置、无需授权弹窗。
2026-11-20 起在[配置全景](config-panorama.md)「本机联动」磁贴的设置里改（高级 → 自定义联动 Agent，一张表：标识 / 显示名 / 事件文件），
存了就生效、不用重启；直接改 `config.json` 也仍然认，形状如下：

```jsonc
// <config.dir>/config.json
{
  "agent_link": {
    "custom_agents": [
      {
        "key": "gemini",
        "name": "Gemini CLI",
        "path": "~/.gemini/pet-events.jsonl"
      }
    ]
  }
}
```

| 字段 | 约束 |
|---|---|
| `key` | `^[a-z0-9][a-z0-9_-]{0,31}$`，不得与内置键（`claude`/`claude_wsl`/`antigravity`/`gemini_app`/`cursor`/`opencode`，以及已下线的 `dsh`）重复，全局唯一 |
| `name` | 联动气泡/菜单显示名；留空时用 key |
| `path` | 事件文件路径，支持 `~` 展开；文件不必预先存在（不存在时静默等待） |

存了之后右键菜单「Agent 联动」会出现该 Agent 的开关，行为与内置 Agent 一致（六态映射、开始/过程/完成气泡、音效全部可用）。最多 8 个自定义条目。

**接入示例**：让任意 Agent 在干活时执行（或由其 hook 执行）：

```bash
printf '{"ts": %s, "state": "working"}\n' "$(date +%s)" >> ~/.gemini/pet-events.jsonl   # 开工
printf '{"ts": %s, "event": "PreToolUse", "tool": "bash"}\n' "$(date +%s)" >> ~/.gemini/pet-events.jsonl  # 过程
printf '{"ts": %s, "state": "idle"}\n' "$(date +%s)" >> ~/.gemini/pet-events.jsonl      # 收工
```

## 5. 新增一个内置 Agent（改肥鱼代码）

若要走一等公民路径（内置开关、专属直读适配器），当前需要改动以下位置：

| # | 位置 | 改什么 |
|---|---|---|
| 1 | `pet/config.py` `_default_agent_link_data()` | 新增默认开关键 |
| 2 | `pet/config.py` `_clean_agent_link_data()` | 键列表加入新键 |
| 3 | `pet/agent_link.py` `AgentLinkManager.__init__` | `monitors` 字典注册监视器实例 |
| 4 | `pet/agent_link.py` `AgentLinkManager.AGENT_NAMES` | 显示名 |
| 5 | `pet/context_menus/shared.py` `add_agent_link_menu()` | 菜单条目 |

监视器实现上，走统一协议的只需继承 `BaseAgentMonitor`（参考 `CustomAgentMonitor`）；已有本地事件源的覆写 `_poll()`（参考 `CursorMonitor`/`OpenCodeMonitor`），把解析结果经 `_emit_state(state, event, gen)` / `_emit_tool(tool, gen)` 发出；`gen` 原样传 `_poll` 收到的那个，停掉之后才读到的事件靠它丢弃。

> 后续演进方向（未实施）：把上述 5 处收敛为单一声明式注册表，内置与自定义 Agent 统一由注册表驱动。

## 6. 隐私与安全红线（不可违反）

1. **没同意就不写**：有的联动默认开着（见 §1），但那只是读本机文件；往 Agent 的配置里写东西一律先经用户同意（第 4 条）。
2. **不访问外网**：联动链路只碰本地文件/本地数据库；任何一方不得向外网发起网络请求。
3. **只存元数据**（加载记录同样：只有指令文件的路径、类型、加载原因，不读也不存文件内容）：事件文件只有状态/事件名/工具名/错误码/身份标识，绝不写截图、代码内容、命令全文、消息正文。有意的例外是 Claude Code 通道的 `SessionMeta`（项目文件夹名、会话标题、工作目录与 transcript 的路径，见 §3.1）——会话小鱼的标签、详情与跳转要用它们。会话标题是对话内容的摘要：WSL 通道的标题会随事件文件落到 Windows 侧。**提问正文不在此列**：详情卡里的「最近的问题」是用户点开时从本机的 transcript 现读进内存的，不写事件文件、日志或配置（hook 输入里虽然有 `prompt` 字段，脚本不取）。
4. **写外部配置必须先弹窗**：任何向 Agent 配置（如 `~/.claude/settings.json`）注入内容的操作，必须先经用户确认，且卸载时只清理本肥鱼自己的那几条命令（与用户的命令在同一个组里也只拿走自己的）。
5. **自定义通道只读**：`custom_agents` 仅监听用户指定的文件，不创建目录、不写任何外部位置。
