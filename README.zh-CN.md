# BigFatFish

[English](README.md) · **简体中文**

**给 Claude Code 用的桌面宠物。** 每开一个 Claude Code 对话，桌面上就多一条小肥鱼：头顶写着这个对话的标题和状态，
对话在干活它就干活，有对话在等你时它叫你回来，点它一下就跳回那个对话。**会话看板**把你所有的对话（开着的、关了的）
列成一张表，方便清点收尾；**配置全景**把这台机器上和 AI 有关的一切画成一张图。

<p align="center"><img src="docs/images/readme/fish-zh.png" alt="大肥鱼和四条会话小肥鱼，每条头顶一行「对话标题 · 状态」" width="100%"></p>

本项目最初 fork 自 [MerZlin/dsh-pet-indesktop](https://github.com/MerZlin/dsh-pet-indesktop)（`main@ee699c7`，
2026-10-06）。上游是为 DeepSeek Harness 做的桌宠；本项目已独立开发，围绕 **Claude Code** 工作，桌宠本体
（动画、玩法、菜单、设置）都还在。见[与上游的关系](#与上游的关系)。

> **现状**：从源码运行，在 Windows 11 上开发和实测，不出安装包、不发版。

**目录**：[快速开始](#快速开始) · [功能](#功能) · [已知限制](#已知限制) · [隐私与数据](#隐私与数据) ·
[相对上游移除的](#相对上游移除的) · [与上游的关系](#与上游的关系) · [参与开发](#参与开发)

## 快速开始

需要 Windows、Python 3.10 或更高版本，以及已经装好的 Claude Code。

```powershell
git clone https://github.com/LiminCode/BigFatFish.git
cd BigFatFish
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

1. 双击 `run.bat` 启动。程序在任务管理器和任务栏里叫 **BigFish**。
2. 右键肥鱼 → **Agent 联动** → 勾选 **Claude Code**。在 WSL 里也用 Claude Code 的，再勾 **Claude Code（WSL）**。
   肥鱼会在 `~/.claude/settings.json` 里登记几条 hook。
3. 新开一个 Claude Code 对话并提问，桌面上就会出现它的那条小鱼。

想让肥鱼自己的聊天用 Claude：右键肥鱼 → **配置全景**，点使用中的那个模型服务的磁贴 → **设置**，API 地址（在「高级」里）
填 `https://api.anthropic.com`，模型填 `claude-sonnet-5` 这样的 Claude 模型名，再贴上 API Key 保存。

界面语言（中文 / English）在 **配置全景 → 大肥鱼设置 → 语言、窗口与系统** 里切换。

## 功能

### 一眼总览

| 想做什么 | 用哪个 | 在哪 |
|---|---|---|
| 看每个开着的对话在干什么 | [会话小鱼](#会话小鱼每个-claude-code-对话一条) | 桌面上 |
| 有对话在等你时被叫回来 | [叫你回来](#叫你回来) | 配置全景 → 会话提示音 |
| 清点收掉旧对话 | [会话看板](#会话看板所有对话一张表) | 右键 → 会话看板 |
| 看清并改这台机器上和 AI 有关的一切 | [配置全景](#配置全景和-ai-有关的一切画成一张图) | 右键 → 配置全景 |
| 在屏幕顶上看用量和等你的对话，打开会话看板 | [灵动岛](#灵动岛) | 屏幕顶部 |
| 收到能点回出处的 Windows 通知 | [通知](#通知) | 配置全景 → 通知 |
| 追上公司的事：工单、PR、Slack | [公司侧](#公司侧工作简报slack-关注工作笔记) | 右键 → 工作简报 / Slack 关注 / 工作笔记 |
| 随手记下来、以后还记得住 | [个人侧](#个人侧个人简报随手记复习记忆) | 右键 → 个人助理 |
| 用听的代替看 | [朗读](#朗读) | 配置全景 → 语音；右键 → 长文转语音 |

### 会话小鱼：每个 Claude Code 对话一条

- **一个开着的对话一条小鱼**，本机和 WSL 里的都算；小鱼是大肥鱼的一半大。
- **头顶标签**写「对话标题 · 状态」。状态有：*工作中*（淡绿底）、*等你批准*（等工具审批）、*等你回复*（天蓝底：
  最后说话的是 Claude，你还没回）、*休息中*、*冻结*（灰色：最近几天开过、进程已经不在了）。
- ***等你回复* 到你回话为止**。点过去看一眼不会让它消失，只是不再念它；肥鱼重启后按对话记录补回来。
- **金色桂冠**：给跑着指定模型的对话戴（配置全景 → 会话小鱼）。
- **跟着对话动**：对话干活时它干活，一轮结束庆祝一下、等你；Claude Code 被直接杀掉时，60 秒内也会发现。
- **单击看详情卡**：在哪打开的（VS Code 插件 / Claude 桌面版 / 终端 / WSL）、状态、模型与思考强度、持续多久、
  上下文用量、最近的问题、目录与 Git 分支，以及跳转、打开文件夹、复制恢复命令三个按钮。
- **跳回对话**：VS Code 里的先调出对的窗口再打开这个对话；Claude 桌面版直接打开那个会话；Windows Terminal 按标题选中
  标签页。都不行时复制 `claude --resume <会话ID>`。
- **护驾 / 列队**：右键大肥鱼，让所有小肥鱼围到它身边，或按状态排成一排。

<p align="center"><img src="docs/images/readme/fish-zh.png" alt="大肥鱼和四条会话小肥鱼，每条头顶一行「对话标题 · 状态」" width="100%"></p>

<p align="center"><img src="docs/images/readme/session-card-zh.png" alt="会话小鱼的详情卡" width="380"></p>

### 叫你回来

标签只有看着屏幕时才有用。下面两项默认都关，在配置全景的**会话提示音**里打开。

- **等你时念一句**：Claude 答完了或停下来等批准，而你没在看（在看别的窗口，或半分钟没碰键鼠），几秒内用语音念一句是哪个
  对话在等你。每次等待只念一次；勿扰、全屏、肥鱼隐藏时不念。
- **下一个**：你刚给一个对话发了指令的那一刻，冒一个气泡说等得最久的是哪个对话、等了多久，点气泡就跳过去。
- **会话提示音**：开始、等批准、停下来、出错，各选一个声音。
- **选声音**（配置全景 → **语音**）：免费的 Edge 朗读（默认，音色、语速、音调、音量在这里调），或付费的 MiniMax（中文更
  自然）；MiniMax 没成时仍用 Edge 念出来。两个来源在图上各有一块磁贴，真合成通过了才变绿。

<p align="center"><img src="docs/images/readme/next-zh.png" alt="大肥鱼冒气泡说下一个在等你的对话" width="720"></p>

### 会话看板：所有对话一张表

小鱼回答「此刻哪个对话在动」；会话看板回答「我手上还有哪些对话，哪些早该收掉」。右键肥鱼（或托盘图标）→
**会话看板**。它在独立窗口里打开（Chrome，没有就用 Edge），没有标签栏和地址栏，适合一直挂在一块屏上；
窗口的位置和大小下次照旧。

- **最近 90 天的每个对话一行**，本机和 WSL 里的都算，进程已经退了的也在。一行是一个对话记录，不是进程，也不是
  编辑器里的标签页，从这里随时能重开。
- **按「谁该动手、多久没动」分栏**：*等你*（等你批准或回复、搁置到期了，或者标着在干活却 15 分钟没动静）、*在跑*、
  *收藏*、*最近 3 天*、*这一周*、*超过 7 天没动*，以及默认折着的*搁置*和*完成*。
- **该你动手的会亮起来**：等你的行在呼吸，在跑的行边框上有光在走，等得最久的标着**下一个**；顶上的**下一个 ↓**
  滚到那一行。
- **每一行**有标题、你最后问的、Claude 最后答的、在哪打开的、Windows 还是 WSL、当前阶段、编辑器里还有没有标签页。
- **在页面上清点**：*打开*、*完成*、*搁置*（到明天、3 天后或一周后）、*+ 下一步*（写一句接下来干什么）、*收藏*。
  *完成*和*搁置*同时把那条小鱼收掉。这些只是记号，
  不动对话本身；对话又动起来，记号就作废。
- **找得到**：搜索覆盖标题、提问和回答；主题片按工单号、工作区或文件夹归在一起；顶上一排筛选按来源、系统、状态、
  标签页缩小范围。深色 / 浅色只换这一张页。

<p align="center"><img src="docs/images/readme/board-zh.png" alt="会话看板：等你、在跑和收藏的对话" width="100%"></p>

### 配置全景：和 AI 有关的一切画成一张图

右键肥鱼 → **配置全景**（灵动岛的连接面板上也有按钮，或者跑 `python -m pet.panorama`）。肥鱼把这台机器上和 AI
有关的配置都探一遍，在浏览器里画成一张地图：它自己的 `config.json`、钥匙串、Windows 和 WSL 两份 `~/.claude`、
知识库克隆、Claude 的 connector，以及 Antigravity 和 Gemini。

- **两条账号带 × 两层**：个人和公司左右分开，云端在上、本机在下。两块磁贴之间的线表示「这个用到那个」，线的画法就是
  状态：流动 = 通着，琥珀色闪 = 待处理，红线中间断开 = 坏了，灰色点线 = 本机探测不到，很淡 = 功能没开。
- **点磁贴看详情**：账号、模型、hooks、`CLAUDE.md` 的受管块、项目记忆、插件和 MCP，每项功能写到哪，最近 12 次运行。
  列出来的文件能只读打开；「记忆一览」把两边的记忆摊开对比。
- **待处理**：哪里不对列成一张单子，有的带「修复」按钮。
- **设置在这里改**：AI 功能（模型服务、聊天、工作简报、Slack 关注、工作笔记、个人助理、随手记、知识库定时同步、语音、会话记忆
  蒸馏、Claude Code 联动、会话小鱼），以及越来越多别的设置：通知、灵动岛、语音报时、桌面布局、语言与窗口。肥鱼自己的玩法
  （动画、点击反馈、右键菜单）还在设置窗口里。一项设置只有一个地方能改，存了就生效，不用重启。
- 页面只和肥鱼进程里的一个本机服务说话：只听 `127.0.0.1`，读写数据要肥鱼交给页面的令牌。页面不从网上加载任何东西，
  图上的密钥只显示末 4 位。

<p align="center"><img src="docs/images/readme/panorama-zh.png" alt="配置全景：个人与公司账号、云端与本机，用带状态的线连起来" width="100%"></p>

**时间轴与知识库同步。** Markdown 知识库可以定时和 GitHub 同步（默认关）：提交、拉取、推送；有冲突永远不自己选边。
**时间轴**页显示什么时候跑了什么、用了多久、推上去了什么，别人推的提交也在上面。

<p align="center"><img src="docs/images/readme/timeline-zh.png" alt="时间轴：定时任务和知识库同步的运行记录" width="720"></p>

### 灵动岛

屏幕顶上的一颗胶囊，单击展开卡片。

- 胶囊上直接显示会话计数（「1 工作中 1 待回复 1 等待中」）、API 连接图标（绿 = 通、红 = 不通），以及工作简报、
  个人助理、消息记录、会话看板、配置全景五个按钮。
- **卡片**里是需要你管的对话和**消息记录**（肥鱼冒过的通知气泡都留着，点一行回到那个对话）。
- **今日用量**：今天所有 Claude Code 对话用掉的 token，只读本机文件；Windows 账号和 WSL 里的账号并排各显各的。
  点它弹出**近 7 天仪表盘**：按账号分开的用量与发出的消息、上下班时间、专注时长。
- 两种外观：原来的深色胶囊，或 Metro 磁贴。

<p align="center">
  <img src="docs/images/readme/island-zh.png" alt="灵动岛展开卡片：会话汇总、消息记录" width="49%">
  <img src="docs/images/readme/dashboard-zh.png" alt="近 7 天用量仪表盘" width="44%">
</p>

### 通知

- 用 Windows 官方的 `UserNotificationListener` 接口读各个应用的通知。
- **自家的通知弹窗**，Windows Phone / Metro 风格，出现在你选的角落和显示器上；几条可以同时留在屏幕上，
  停留时间从几秒到「一直留着」。
- **按来源叠放**：Slack 按频道、Chrome 按网站、其它应用按应用叠成一摞；点一摞先展开，再点要看的那条。
- **点了直接跳到出处**：Slack 打开那条消息，Chrome 把点击交还给网页。
- 全屏应用里或开着勿扰时不弹。
- 弹窗默认关，在配置全景的**通知**里打开。

<p align="center"><img src="docs/images/readme/toasts-zh.png" alt="通知弹窗：收起的 Slack 一摞、展开后的同一摞、一条 Chrome 通知" width="100%"></p>

### 公司侧：工作简报、Slack 关注、工作笔记

三项都在 WSL 里登录着的 Claude Code 账号下跑，只放行读取类工具。每项是浏览器里的一张页；设置、提示词、模型和时间在
配置全景里改。

- **工作简报**：工作日读你的当前 Sprint、Jira、PR、Slack、日程（邮件可选），写一份简报，一句话概要冒在气泡里。页面上
  能按优先级、bug、有更新筛选，处理完勾掉，也能看到这次是怎么生成的。
- **Slack 关注**：你在电脑前时，每 15 分钟看一眼有没有等你回复或处理的；每一条能打开、推后或标完成。
- **工作笔记**：随手贴一个 Slack / Jira 链接或一段话，Claude 去读、写摘要、定提醒，存成 Markdown。

<p align="center"><img src="docs/images/readme/briefing-zh.png" alt="工作简报页：分区、优先级和筛选" width="100%"></p>

<p align="center"><img src="docs/images/readme/notes-zh.png" alt="工作笔记页：左边列表，右边摘要和操作" width="720"></p>

### 个人侧：个人简报、随手记、复习、记忆

用肥鱼自己的 Claude（你的 API Key）和本地的 Markdown 知识库副本。

- **个人简报**（岛上的人形图标）。
- **随手记**：在那张页顶部记一句话、贴链接或截图。每条是收件箱里的一个文件，用 git 推送；两分钟后 Claude 整理进学习笔记。
- **复习**：到期的笔记一次一张卡，先回想、再看答案、说记得没记得，下次日期按这个定。每天提醒一次。
- **会话记忆蒸馏**：把你在 Claude Code 里说过的话（决定、偏好、纠正）从会话记录里抽出来，每天总结成记忆提案。你逐条
  接受、修改或拒绝，接受的写进 `~/.claude/CLAUDE.md` 的受管块和项目记忆，以后每个会话都照着做。

<p align="center"><img src="docs/images/readme/review-zh.png" alt="复习卡：答案已露出，下面三个回答" width="640"></p>

<p align="center"><img src="docs/images/readme/distill-zh.png" alt="会话记忆蒸馏的流程页" width="60%"></p>

### 朗读

把文字念成 MP3 在浏览器里听（MiniMax，要密钥）。复习页每张卡都有「朗读」；把 `.md` / `.txt` 放进朗读目录的 `inbox`，
在朗读页点一下念成音频。念之前写着字数和大约价格，超过 $0.20 先问。复习音频肥鱼自己清；朗读目录里的它从不删。

**长文转语音**是单独一页（右键菜单，或朗读页右上角的按钮），给只想存成文件的长文字用：贴进来多长都行，选 MiniMax 模型、音色和
保存目录，超长自动切段、合成、接成一个 mp3。开始前写着切成几段、大约多少钱，跑的时候有进度条；做完写明 MiniMax 实际计费了
多少字符、合多少钱。

<p align="center">
  <img src="docs/images/readme/reading-zh.png" alt="朗读页：收件箱文件（字数和估价）和已有的音频" width="48%">
  <img src="docs/images/readme/reading-paste-zh.png" alt="长文转语音：正文、字数、段数和估价，模型、音色和目录" width="48%">
</p>

### 和 Claude 聊天

- **Claude 通道**：肥鱼的聊天可以直连 Anthropic Messages API（官方 SDK），与原来的 OpenAI 兼容通道并存；
  流式回复，可调思考强度；「测试连接」不花输出额度。
- 回复按 Markdown 渲染；输入框能粘贴、拖入图片和文件；每条消息带发送时间，模型知道你离开了多久。
- **GitHub 连接器**（默认关）：在对话里只读地查仓库、提交、Issue 和 PR。

### 其它

- **多屏**：鱼能拖到任何一块屏上，重启后回到原来那块。
- **右键菜单里的入口**：VS Code 工作区（开着的和最近用过的）、Claude Desktop、Claude Code（WSL）、YouTube Music。
- **Metro 风格的设置页**，带一个「保存」按钮（`Ctrl+S`）：写入并生效，不关窗口。
- 气泡里的 **GIF / 动态 WebP** 会动；配图、台词、彩蛋弹窗洗牌式抽取，一轮之内不重复。
- **自定义托盘图标**和灵动岛图标；详情卡有五套配色。
- **做自己的角色**：[提示词配方](prompts/README.md)和[素材生成链](tools/asset_pipeline/README.md)把绿幕视频做成角色包
  （许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)）。
- 上游仍然适用的功能都在：动画、抛掷与贴边玩法、自言自语气泡、语音报时、歌词、待办提醒、可编排的右键菜单。

## 已知限制

- **新增功能只支持 Windows**，只在 Windows 11 上实测过；macOS 和 Linux 没有测试过。
- **跳转**：VS Code 里的对话，窗口能调到前台，但目标标签页是否被切到前面，从程序外部无法确认；第一次使用时
  VS Code 会弹一次确认。
- **多屏**：抛出去的鱼不跨屏；拖文件投喂只在主屏生效；各屏缩放比例不同的情况没有实测。
- **今日用量**经 `\\wsl.localhost` 共享读 WSL 账号，只读正在运行的发行版（不会把它拉起来）；发行版没开着时
  显示 `WSL --`，下一分钟再试。
- **依赖 Claude Code 的内部格式**：详情卡、最近的对话、用量、记忆蒸馏读的是 Claude Code 的对话记录和运行中会话清单，
  这些不是公开接口，Claude Code 升级后可能读不到。读不到时对应内容留空，不影响其它功能。
- **通知**：如果在 Windows 里把通知总开关关掉，Windows 会直接丢弃通知，肥鱼也拿不到；要安静请按应用关掉横幅。
- **工作简报、Slack 关注、工作笔记**需要 WSL 里登录着的 Claude Code，以及对应来源的连接器。

## 隐私与数据

- **提问正文不落盘**：hook 写下的只有会话 ID、状态、工具名、项目名、标题和路径。详情卡里的「最近的问题」是点开时临时读的，
  只在内存里。
- **最近的对话、今日用量、通知**都只读本机文件和系统接口，不联网。
- **语音提醒**（默认关）会把对话标题发给语音合成服务（edge-tts 或 MiniMax）；**朗读**会把笔记、文件或你贴进去的正文发给 MiniMax。
- **会话看板**上的记号（完成、搁置到哪天、下一步）存在数据目录的 `session-board.json`：只有会话 ID、时间、收藏、你写的那句
  下一步，和最后一句提问的 12 位摘要，不存原文。
- **配置全景**只在你要它做时才改东西（存一项设置、修 hooks、同步）。它是给你自己看的，不脱敏：账号邮箱、机器名、记忆的
  名字都在上面，文件查看器把设置文件原样显示（钥匙串和登录凭据除外）。别把页面或它的离线快照
  （`%APPDATA%\big-fat-fish\panorama\panorama.html`）分享出去。
- **工作简报、Slack 关注、工作笔记**在 WSL 里你自己的 Claude Code 账号下运行，只放行读取类工具。
- **个人简报、记忆蒸馏和随手记整理**会用你的 API Key 把摘取的内容（知识库文件、收件箱笔记、你说过的句子）发给 Anthropic；原始候选库只存在本机，
  不进 git。
- 配图池（`assets/big_blue_fat_fish/`）和 `raw-material/` 里有从网络收集的图片，出处与授权没有逐张核实，仅作个人非商业使用，
  见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) 第 6 节。

## 相对上游移除的

| 移除了什么 | 原因 |
|---|---|
| 在线更新、安装包、发版构建及其 CI 工作流 | 它们装的是上游的发布版；本项目从源码运行（`run.bat` / `python -m pet`）。 |
| DeepSeek 余额、Harness 启动器、DSH 联动 | 本项目围绕 Claude Code（[ADR 0035](docs/adr/0035-drop-dsh-harness-and-balance.md)）。 |
| 网易云 / QQ 音乐的启动入口，以及启动时为找它们扫磁盘 | 改用 YouTube Music；那次扫描每次启动要 3～5 秒。歌词照旧。 |
| 灵动岛胶囊上的状态圆点 | 换成了 API 连接图标和会话计数。 |
| 看屏幕、拖文件解读、视觉模型设置 | 这里用不上（[ADR 0016](docs/adr/0016-drop-screen-watching-and-file-interpret.md)）。 |
| 快捷启动、「工具与帮助」菜单 | 这里用不上（[ADR 0017](docs/adr/0017-drop-quick-launch-and-tools-help.md)）。 |

## 与上游的关系

- 项目沿革：[PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet) →
  [MerZlin/dsh-pet-indesktop](https://github.com/MerZlin/dsh-pet-indesktop) → BigFatFish。感谢两位原作者和上游的各位贡献者。
- 上游 README 原文（安装、使用教程、动画素材、v4.x 变更记录）：
  [README.md @ ee699c7](https://github.com/MerZlin/dsh-pet-indesktop/blob/ee699c7/README.md)。在本项目已不适用的上游文档
  已移出本仓库，去哪找见 [docs/upstream.md](docs/upstream.md)。
- 上游的改动按需挑拣，不整体合并（见 [docs/upstream.md](docs/upstream.md)）。
- 程序在系统里的名字是 `big-fat-fish`：数据目录 `%APPDATA%\big-fat-fish\`，钥匙串服务名和开机自启项也用它；
  旧名字 `dsh-pet-standalone` 下的数据在首次启动时自动迁移。
- 许可证沿用上游的 **MIT**（见 [LICENSE](LICENSE)）；第三方素材与组件的声明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 参与开发

- [AGENTS.md](AGENTS.md)：工程指南（项目结构、变更纪律、PR 交付证据要求）。
- [docs/README.md](docs/README.md)：文档入口，一个子系统一份；决策记录在 [docs/adr/](docs/adr/README.md)。
- [docs/development.md](docs/development.md)：怎么跑、怎么测、怎么提交和合并 PR。
- [CHANGELOG.md](CHANGELOG.md)：用户看得见的变化，一行一条。
- [CONTEXT.md](CONTEXT.md)：领域术语表。
- 测试：`python -m pytest -q`（无界面环境设 `QT_QPA_PLATFORM=offscreen`）。
- 本页的截图是真实组件和页面喂演示数据渲染的。重新生成：`python scripts/capture_readme_shots.py`（桌面部分；需要肥鱼
  第一次运行时生成的帧序列，或用 `BFF_FRAMES_ROOT` 指向有帧序列的检出）和 `python scripts/capture_readme_pages.py`
  （浏览器页面）。
