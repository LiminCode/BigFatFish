# 配置全景

> 把这台机器上和 AI 有关的配置（肥鱼的 `config.json`、钥匙串、Windows 与 WSL 两份 `~/.claude`、两个知识库克隆、connector）
> 采成一张图，画成一张地图页并用默认浏览器打开：两条账号带 × 两层，磁贴之间的线就是「谁用到谁、现在通不通」。
> 入口：右键菜单「配置全景」、岛的「模型连接」面板里的按钮、`python -m pet.panorama`。
>
> 从肥鱼里点开的页面由肥鱼进程里的**本机回环服务**提供（`http://127.0.0.1:<端口>/`），同时写一份自带数据的
> 离线快照。页面能改设置、做几个动作（修 hooks、同步、复习打分……），正按路线图长成主控制台，决定见
> [ADR 0014](adr/0014-panorama-becomes-the-console.md)，步骤见[路线图](roadmap.md)。

## 模块

| 文件 | 职责 |
|---|---|
| `pet/panorama/claude_home_probe.py` | 探针：只读探一个 Claude Code 家目录（账号、模型、hooks、`CLAUDE.md` 受管块、项目记忆、插件、MCP）。**只用标准库** |
| `pet/panorama/probes.py` | 探针：模型服务（`secret_tail`）、知识库克隆（`repo_info`）、`windows_side`、`wsl_side` |
| `pet/panorama/storage_probe.py` | 存储探针：把数据目录和个人 Claude Code 家目录走一遍，每个文件归到[存储表](config-and-data.md)的哪一项；配置备份此刻的状态；朗读目录里的朗读库有多大（`reading`，不往里走）。只看文件名、大小、修改时间 |
| `pet/panorama/store_walk.py` | 走目录、按存储表数文件的那段代码（`survey_tree`）。**只用标准库、不 import 肥鱼的模块**：这台机器上和 WSL 里跑的是同一段 |
| `pet/panorama/wsl_file_agent.py` | 在 WSL 里替页面列文件、读文件的那一小段（`agent_main`）。**只用标准库**，由 `files.Reader` 喂给发行版里的 `python3 -` |
| `pet/panorama/instruction_agent.py` | 指令清单的「去读」：`instr_scan` 照 Claude Code 的加载规则找出用户级的指令文件（`CLAUDE.md` → `@` 引用 → `rules/`），每个带正文。**只用标准库**，Windows 上直接调，WSL 里整段喂给 `python3 -` |
| `pet/panorama/instructions.py` | `InstructionReader.read(side)`：去哪一侧读（这台机器 / 经 `wsl.exe`）。页面只能给 `side`，给不了路径 |
| `pet/panorama/instruction_loads.py` | 加载记录的「读」：`summary` 把 `agent-events/<agent>.loads.jsonl` 的末尾读成最近的会话各自加载了哪些文件，路径换成和指令清单一样的写法 |
| `pet/panorama/features.py` | 肥鱼的 AI 功能表 `FEATURES`，一行一项：走哪条线、生效的设置、写到哪 |
| `pet/panorama/memory_scope.py` | 记忆按作用域：`analyse` 把两台机器的记忆索引摊平比对，给每条标上 `dup` / `to_global` / `in_global` / `both_sides`。纯函数 |
| `pet/panorama/places.py` | 存储画在图上哪里：`PLACES`（一个地方 = 几个根 + 分区 + 列 + 谁往这里写）、`OWN_TILE`、`ALSO_ON` |
| `pet/panorama/model.py` | 图模型 `Graph`：账号带 `ZONES`、层 `TIERS`、分区、列、节点、连线、待处理；状态取值校验。没有坐标 |
| `pet/panorama/sources.py` | 来源：若干 `@source` 纯函数，把事实翻译成节点 / 连线 / 待处理；`build(facts)` |
| `pet/panorama/page/` | 页面代码，两种交付方式共用：`shell.html`（外壳）、`app.css`，和一组原生模块——`util.js`（转义、图标、颜色）、`layout.js`（版面）、`roads.js`（走线）、`draw.js`（画）、`viewer.js`（文件查看面板）、`memory.js`（记忆一览面板）、`instructions.js`（指令清单面板：清单、全文搜索、原地展开）、`form.js`（设置表单）、`settings.js`（设置面板：开、关、跨重画存活）、`repair.js`（待处理里的「修复」）、`timeline.js`（右栏里的时间轴）、`motion.js`（动效闸门：循环的动画只放一小段，会话看板也用它）、`zoom.js`（地图的缩放和拖动）、`interact.js`（追踪、详情、搜索、筛选）、`app.js`（`start(G)` 把四步串起来）、`client.js`（取令牌、带令牌的 fetch、`api.blob` 取音频，各张页共用）、`player.js`（朗读的播放器：blob → `<audio>`、倍速，复习页和朗读页共用）、`boot.js`（入口：数据从哪来、等新数据、连接断了）；报告页自己的 `report.html` / `report.css` / `report.js`；`activity.css`（时间轴的样式，两张页共用） |
| `pet/panorama/render.py` | 把图变成页面要的那份数据（`page_data` / `payload`）；`shell()` / `asset()` 给本机服务；`render()` / `write()` 出离线快照 |
| `pet/panorama/service.py` | `PanoramaService`：应用里的后台两段采集与发布；持有本机服务 |
| `pet/panorama/server.py` | 本机回环服务 `PanoramaServer` + 路由表 `Router`：生命周期、守门检查、分发。**只用标准库、不碰 Qt** |
| `pet/panorama/feed.py` | 发布台 `Feed`：存最近一次发布的数据和它的编号，让「等新数据」的请求等到有为止。**只用标准库** |
| `pet/panorama/routes.py` | `build_router`：登记有哪些网址（外壳、静态文件、`/api/ping`、`/api/graph` 及它的「等更新的」用法、`/api/files`、`/api/file`、`/api/instructions`、`/api/settings/<组>`、`/api/audit`、`/api/actions/<动作>`、`/report/<名字>` + `/api/report/<名字>`、`/api/audio/<标识>`） |
| `pet/panorama/actions.py` | 页面动作的处理器，一个动作一个：装 hooks、重新生成报告、核对 / 同步克隆、试听、试 Key、加删模型服务、选文件…… 登记在 `pet/app.py` 建 `PanoramaService` 的地方 |
| `pet/panorama/reports.py` | 报告页的数据：`work_briefing` / `personal_briefing(service_of, config)` 把各自服务的最近一份翻成页面要摆的字典；`split_sections`、`trace_sections` / `personal_details`、`generate_briefing`、`capture_composer` / `add_capture`（个人简报页顶部的随手记，可带图）、`organize_captures`（随手记磁贴的「现在整理」）、`open_obsidian` |
| `pet/panorama/notes.py` | 笔记页的数据与动作：`work_notes(service_of, config)` / `slack_watch(notes_of, watch_of, config)` 把 `WorkNotesService`（和 Slack 关注的检查状态）翻成页面字典（provider 带 `page = "notes"`）；`note_action` 把页面的 `add / done / snooze / delete / resummarize / open_link / obsidian / folder / push` 分发到服务；`check_slack` 是 Slack 页「现在检查」的分发项 |
| `pet/panorama/reading_page.py` | [长材料朗读](reading.md)在页面这一侧：朗读页和长文转语音页的数据（`provider`，`off_gui`、`page = "reading"`）、复习卡上的「朗读」（`listen_card`）、动作 `reading`、取音频（`audio_reader`） |
| `pet/panorama/markdown.py` | 简报那一小块 Markdown → HTML（零依赖，只认简报会写出来的子集；★ / bug 记号变成类名） |
| `pet/panorama/settings_api.py` | 读、改一组设置的那段逻辑（`read` / `write`）：先重读、对版本、校验、落盘、记审计。不碰 Qt，拿活的 `Config` 干活 |
| `pet/panorama/files.py` | 文件查看的那道门：`VIEWABLE` 名单、`Reader.listing` / `Reader.read`。**只用标准库、不碰 Qt** |
| `pet/panorama/__main__.py` | 命令行入口 `[--no-wsl] [--no-mcp] [--no-open]` |

## 机制与不变量

### 探针 → 来源 → 渲染

- **页面只认图的结构，对具体功能一无所知。** 加一项肥鱼功能 = `features.FEATURES` 加一行 + `panorama.feature.<id>` 两条文字；
  加一类东西 = 加一个 `@source` 函数；加一台机器或一个账号 = `model.ZONES` 多一项。页面和走线都不用动。
- 来源声明的线可以指向别的来源的节点；目标这次没出现（比如没装 WSL）时 `Graph.to_dict` 把线丢掉。
- **图上显示生效值**：功能表读设置走各功能自己的 `normalize`（如 `memory_distill.side_settings`），所以总开关关着时
  「公司侧蒸馏」显示未启用，而不是照着子开关显示成开。
- **定时是功能磁贴的属性，不是另一种磁贴**（2026-11-22）。功能表那一行写上 `jobs`（它在[运行记录](config-and-data.md)里的任务名）
  和 `late`（怎么算迟），磁贴上就有：「上次 HH:MM」那一行、一排最近 12 次运行的色块（`items`；磁贴改成 `tall` 才画得出）、
  详情里每次一行、「上次运行」那条事实。数据来自运行记录（`probes.schedules`：读一遍，按任务名分给各项功能），不是配置——
  配置只说该多久跑一次，运行记录说实际跑了没有。来源是 `sources.schedules`（通用）和 `sources.vault_schedule`
  （知识库定时同步：还要写模式和「每 N 分钟」），共用 `_history`。关着的功能只多出历史，样子不变。
- **历史色块的颜色**（`_RUN_STATES`）：绿 = 有变化，**白 = 跑成了、没有变化**（`quiet`，2026-12-27；以前和「探测不到」同一种灰，
  看着像没跑成），琥珀 = 等你，红 = 没办成，暗灰 = 跳过。时间轴页的色条同一套。浅色主题的右栏是白底，白点描一圈灰边。
- **详情里的「工作流程」**：功能表 `Feature.flow` 写一个文案键，右栏在运行历史上面多一段。用和设置表单 `Group.help` 同一条文案，
  两处不会各说各的；文案里只放行 `<b>` 和 `<br>`（`util.rich`）。现在只有 Slack 关注写了。
- **迟了**（开着却该跑没跑）：磁贴和它的线变琥珀，待处理里多一条。怎么算看 `Feature.late`：`interval` = 超过两个周期
  （知识库定时同步）；`daily` = 每天一次的超过四天（两种简报——工作日才跑的，周五到周一隔三天是正常的）；空 = 不判断
  （Slack 关注只在人在的时候跑，没法按钟点说它迟）。
- **加一项定时功能**：功能表那一行写 `jobs` / `late`；让它往运行记录里写（服务有 `started` / `finished` 信号的，应用里一句
  `_record_runs(任务名, 服务)`，见 `pet/run_recording.py`）；文案库里加 `activity.job.<任务名>`。来源、页面、时间轴页都不用动。
- **功能到它写的东西的那条线**（`feature_writes`）：联动写设置文件的线（`config`）看那边的 hooks 在不在；别的线，功能磁贴自己
  是琥珀时跟着琥珀，否则是通的。（定时同步的线一度被当成 hooks 的线画成了断开，实机上看出来的。）
- WSL 一侧和 Windows 一侧是同一份探针：`wsl_side` 把一份源码从标准输入喂给发行版里的 `python3 -`。这份源码
  （`probes.wsl_source()`）是三个文件按顺序拼成的：存储表 `data_stores.py`、走目录的 `store_walk.py`、家目录探针
  `claude_home_probe.py`。探针的入口看到另外两样在同一个作用域里，就顺手把 `~/.claude` 走一遍，按存储表数出每一项
  （结果里的 `storage`）。所以**这三个文件都不能 import 标准库以外的东西，也不能定义同名的顶层名字**（拼在一起后一个会
  悄悄顶掉另一个）——`tests/test_panorama_wsl_side.py` 两条都查，并且把拼出来的源码用本机 Python 在假家目录上原样跑一遍。没有 WSL（`absent`）、跑失败（`error`）、还在探（`pending`）三种分开返回。

### 图与版面

- 结构：账号带（个人 / 公司）× 层（云端 / 本机）的格子里放分区，分区里是列，节点在列里从上往下排。
- **版面和走线由页面脚本按图的结构算，哪里都不写坐标。** 连线走列之间的通道和层之间的横槽，同一束（同种线、同一个枢纽）
  共用一条车道。
- 线的画法就是状态：流动 = 通着（`live` 是这次亲自探到的，流得快）；琥珀闪 = 待处理；红线中间断开 = 坏了；灰点线 = 本机探测不到；
  很淡 = 功能没启用。节点 / 连线状态只能取 `NODE_STATES` / `EDGE_STATES` 里的值。
- 一组 connector 按状态拆成「已连」和「待处理」两块磁贴，线才能一条流动、一条琥珀。
- **线不是一直流的**（`motion.js` 的闸门，2026-12-20）。这张页面是常开着的，而它的成本几乎全在那些无限循环的动画上（数字见下）。
  - **什么时候放**：图画出来（第一次、数据变了原地重画——`interact()` 每跑一次叫一次 `wake()`）；人在页面上动了
    （指针挪了地方、点了、按键、滚轮）；标签页重新露出来。放 12 秒（`AWAKE_MS`），期间再有动静只把到点的时刻往后推。
  - **什么时候停**：12 秒没有新动静，`body` 带上 `calm`，`app.css` 把无限循环的动画全停（`animation:none`）。
    静止以后页面上没有定时器在转，等数据的仍然只是那一个挂着的请求。
  - **停下来状态照样认得出**：线还是那种虚线（流得快的疏、慢的密、待处理的琥珀、断开的红）、点还是那个颜色。
    所以新加一种状态时，**必须能从静态样式认出来，不能只靠动**。
  - 两个例外：磁贴的入场动画（`rise`）只放一次，停了再放会让整张图在每次醒来时重新升一遍，所以 `calm` 不碰 `.tile` 自己
    （它的高光在 `::after` 上，照停）；云是 38 秒一趟的慢漂，停回原位看得到它跳一下，改成原地暂停。
  - 指针**没挪地方**的 `pointermove` 不算：页面自己重画、指针底下换了元素时浏览器会补发一个，算进去的话一只停在页面上的鼠标
    就能让它永远停不下来。
  - **顶栏「动效：开 / 关」**是用户自己的总开关（`body.still`）：关了一直静止，入场动画也不放，闸门什么都不做。
    选择记在 `localStorage`（`panorama-motion` = `on` / `off`），和右栏宽度一样只是这个浏览器的便利，不进配置；
    模块一装载就照着摆好，所以选了「关」的页面图还没画就是静止的。系统的「减少动效」（`prefers-reduced-motion`）照旧全停。
  - **开销**（2026-12-20 实测，方法同[会话看板](session-board.md)的「常开的开销」：Chrome 应用窗口 640×860、一直可见，
    真实的图——72 块磁贴、104 个循环的动画，每项 60 秒，按 CPU 周期数折成一个核的百分比）：
    改前渲染进程 40.97% + 显卡进程 45.82% = **86.79%**，渲染进程独占内存 107 MB；
    改后静止时 0.07% + 0.01% = **0.08%**，45 MB，在跑的动画 0 个（留着的 2 个是原地暂停的云）。
    放的那 12 秒和改前一样（数据更新后的 8 秒：41.9% + 47.7%），一次约 11 核·秒；图的数据平时几分钟都不变一次。
    贵是因为这些动画（`stroke-dashoffset`、`box-shadow`、`background-position`）都要主线程每帧重画，不是合成器上的 `transform` / `opacity`。
- 磁贴的尺寸在 `layout.js` 的 `SZ`。账号、模型服务、GitHub 那几块（`big`）和 connector（`tall`）同为 206×82、图标在左，
  同一行对得齐；高度正好放标题、副标题和两行字，所以来源给 `big` 的 `lines` 最多两行。
- **地图能单独缩放、拖动**（`zoom.js`，2026-12-22）：滚轮以指针为中心缩放，放大后按住拖动，右下角有 − / 倍数 / + / 复位。只改 `.map` 的
  `transform`，不重画。没缩放过 = 整张图放进左栏、居中（最多 1.3 倍），也是能缩到的最小；缩放过记「倍数 + 左栏正中对着地图上的哪一点」，
  存 `localStorage` 的 `panorama-view`，重画、改窗口大小、下次打开都还看着同一处。拖动挪够 4px 才算，拖完补的那次点击吞掉，不会误选磁贴。
  选中的磁贴或弹出的面板有一部分在视野外时自动挪进来（`reveal`），看得见的不动。
- **没缩放时整张图缩到放得下**，所以多一列、多一行，所有字都会变小：同类的东西叠在一列里，不要一块占一列。
- **左右两栏各管各的滚轮**：整页就一屏高，页面自己不滚；右栏（`#side`）自己上下滚，滚到头也不会带动别的。点了磁贴、待处理、「用到」里的跳转，
  右栏回到最上面（详情在那儿）；数据更新重画不动它。窄于 1280px 时上面地图、下面侧栏，规矩一样。
- **云端按公司分列**，两侧一样，列的先后就是 `sources.FAMILY_COLUMNS`：个人侧是 Claude（账号 + 它的 connector）、Google（Antigravity、
  Gemini）、模型服务、GitHub；公司侧是 Claude（账号 + 它的 connector）、Google（Antigravity 账号 + 它的 connector）、GitHub。
  这一层的高度由最高的一列决定，全堆在一列里下面就空出一大片；加一家公司先看能不能补进矮的那一列。
  **connector 是谁的，看它在谁的账号下面，标题上也写着**（「Claude connector」「Antigravity connector」）：同一个账号带里不止一个 AI
  有 connector，不能只写「公司 connector」。标题只写是谁的——磁贴上标题只有 140 px，再接上「· 待处理」就被截掉；
  状态在副标题（「已连 14 个」「4 失败 · 18 待授权」「7 探测不到」）、颜色和图标上。
- **公司图标**：账号磁贴和本机的程序磁贴用公司的图标（`icon="claude" / "antigravity" / "gemini" / "github"`），模型服务按地址认
  （`sources._BRAND_HOSTS`），认不出的用芯片。程序名下的文件磁贴留着功能图标（齿轮、书），不然一列全是同一个图标。
  图标是 `util.js` 里自己画的单色简化版，没有搬官方素材；页面没有的图标名会退成圆点，测试守着。
- **本机那一层按公司分节**（`sources.FAMILY_COLUMNS`）：一家公司一列，列头是公司名和图标（`g.column(..., caption=, icon=)`），
  列里从上到下是程序 → 设置 → 规矩文件 → 记忆 → 项目与会话 → 扩展 → 落盘数据。列的先后和云端那一排一致，账号线才直着下来。
  程序是 `std`，它名下的文件是矮一档的 `row`，详情里多一行「属于」——以后别家也有「项目记忆」时不会认错。
  加一家公司 = `FAMILY_COLUMNS` 加一行、文案加 `panorama.family.<id>`、`util.js` 加同名图标，再把它的磁贴指到那一列。
- **Antigravity 自己的配置**（`claude_home_probe.antigravity_config`，两侧都跑）跟在它的程序磁贴下面，顺序和 Claude 那一列一样：
  设置（权限预设、自动执行、工作区外的文件、终端沙箱、插件）→ `GEMINI.md` → 项目与会话 → MCP → 插件。设置那一块一直有，别的有东西才画。
  只带出枚举值和数量：主机名、信任的工作区路径、MCP 的命令和环境变量、项目文件的内容都不带，登录文件不碰。
  权限那几个键没改过时不在文件里，照实写「权限没改过」，不当成「关」。Windows 上桌面版和 CLI 共用 `~/.gemini`，配置挂在桌面版下面。
- **Antigravity 的 connector 是它的插件**（`sources._antigravity_plugins`，2026-12-20，2026-12-24 补 Windows 钥匙串）。Antigravity 连外部服务不靠 MCP（`mcp_config.json`
  实测是空的），靠插件：每个插件一个目录，带 `auth.json` 的要登录外部服务（GitHub、Gmail、Drive 这类，各带一个本地命令行），不带的只有技能。
  图上分两处：**本机**它那一列最后一块「插件」（`agy_plug_<侧>`，装了的全在里面：要登录 / 只有技能 / 已停用，和 Claude 的「插件」对应）；
  **云端**它的账号下面是 connector 磁贴（`conn_agy_<侧>_ok` / `_rest`，和 Claude 的同一个 `_connector_tiles`；色块不超过一行即 ≤ 11 个时磁贴正面还多写一行名字），只收启用着、要登录的那几个，
  每条下面是连到哪些域名、要了哪些权限（权限地址的最后一段）。
  **登录状态看磁盘记录或系统钥匙串**（`claude_home_probe.antigravity_plugin_logins`）：Linux / WSL 看 `~/.config/antigravity/plugin-secrets.json`
  （Windows 无钥匙串回退看 `AppData/Roaming/Antigravity/plugin-secrets.json`）；Windows 桌面版按 `AppData/Roaming/Antigravity/credential-user-scope`
  里的用户作用域去枚举 Windows 凭据管理器（`antigravity.plugins:<作用域>/*`）。两处都只数条目名、只取旁边写着账号的那一项（`_IDENTITY`），
  装令牌的字典或二进制块不碰。记录的编号对不上是哪个插件的（试过插件名、客户端 ID、权限的各种拼法和常见摘要，都不是），所以整组一个说法：
  记录够数 = 都「有登录记录」，磁贴和线是 `ok`（通，但没有亲自连一次，所以不是 Claude 那边的 `live`）；不够（含 Windows 钥匙串里 0 条）= 都进「待处理」并出一条待处理，
  写明几个要登录、存着几份；两处都读不到（如 macOS / Linux 桌面钥匙串）= 画成「探测不到」，不猜。
  已知的不准：卸掉的插件留下的旧记录会被算进去。插件自带的 MCP 服务器（`agy` 的更新说明里提到会以 `<插件>_<服务器>` 的名字挂上）
  这台机器上没有一个实例，格式没见过，所以没读。
- **一列里换了主人要起个小标题**（节点的 `heading`）：肥鱼那一列放满了功能，它的落盘数据借 Google 列的下半段，上方写「肥鱼的数据」
  （`places.Place.heading`）；三个知识库克隆在公司线那一列的底部，正对着上面的 GitHub，上方写「知识库克隆」。
  贴底那一摞的第一块，标题放在本来就留着的 26 px 空当里，不另占高度。
- **公司云端最高三行**（2026-12-20 改）：原来是 账号 | connector | GitHub、Antigravity 的账号叠在 Claude 账号下面，为的是省一行——
  公司的 connector 常常是「已连」「待处理」两块，放到账号下面就是三行。Antigravity 有了自己的 connector 之后这个排法说不清哪块是谁的
  （它的账号正好挨着 Claude 的「待处理」），所以改成和个人侧一样按公司分列，接受云端高一行（样例数据：整张图高 +56～92 px，
  宽不变；没装 Antigravity 时反而少一列，窄 252 px）。

### 页面脚本是原生模块，离线快照把它们拼起来

- 本机服务的外壳只引用入口 `boot.js`（`<script type="module">`），其余模块由浏览器按 `import` 自己装配。
- 离线快照做不到这一点（`file://` 页面加载不了模块），所以 `render.bundle()` 按 `render.MODULES` 的顺序把模块拼成
  一段普通脚本：去掉 `import` 行和 `export` 前缀，所有顶层名字落在同一个作用域里。
- 因此模块有三条写法上的约束，违反了 `bundle()` 直接报错，不会悄悄拼出坏脚本：
  只用整行的具名导入 `import {a, b} from './x.js';`；只在顶层的 `function` / `const` 前写 `export`；
  **不同模块的顶层名字不能重名**。不用默认导出、改名导入、`import *`。
- **加一个模块**：文件放进 `page/`，在 `render.MODULES` 里登记，位置在所有 import 它的模块之前。登记了才会被服务发出去
  （`ASSETS` 由它生成），也才会进快照。
- 画一张图是四步，各一个模块：`layout(G)` 算坐标并返回模型 → `roads(M)` 给每条线算折线和路径 → `draw(M, E)` 写标记 →
  `interact(M, E, map, kept)` 接交互。模型是普通对象，后一步只读前一步的结果。
- **`start(G, kept)` 可以反复调**（数据换了页面原地重画）。它返回一个 view：`capture()` 记下用户正看着什么
  （选中的节点、线路筛选、搜索词），`dispose()` 把这一次挂的监听一次摘干净（所有监听带同一个中止信号）。
  重画的顺序固定：`kept = view.capture()` → `view.dispose()` → `view = start(新数据, kept)`。
  往 `interact` 里加监听必须带上那个信号（第三个参数 `on`），否则重画一次就多一套。

### 页面上的两套颜色

- **地图自己的配色**（`app.css` 开头那组变量、磁贴、分区、线）只属于这张图，深色、浅色各一张表，都在 `app.css` 开头。
  规则里不写死颜色、只引用变量（`tests/test_panorama_theme.py` 守着：两张表名字要一样、规则里没有字面颜色、正文对比度够）。
  磁贴是例外：底色两套共用，上面一直是白字和亮的那组状态点。账号带、分区的底色随账号的强调色算，深浅两份一起写在标记里
  （`-d` / `-l`），由样式表挑，所以换主题不用重画。
- **控件的颜色**（搜索框、按钮，以及以后的表单）用 `--m-*` 变量，来自和 Qt 设置窗口共用的令牌表
  `pet/theme_tokens.py::METRO_TOKENS`。`tokens_css()` 把它生成成 `tokens.css`：本机服务当静态文件发（排在 `app.css` 前面），
  离线快照内联进去。网页样式里**控件不写死颜色**，测试守着这一条，也守着 `var(--m-…)` 引用的名字表里都有。
- 令牌表有明暗两张，`tokens.css` 里两张都在（浅色挂在 `:root[data-theme="light"]` 下）。
- **谁决定用哪套**（`page/theme.js`，2026-12-21）：顶栏的「浅色 / 深色」钮只换这一张图，记在这个浏览器里（`localStorage` 的
  `panorama-theme`）；没点过就跟肥鱼「外观」里的主题（数据里的 `page.theme`，`PanoramaService` 在界面线程上读）。和会话看板同一套规矩，
  两张页面各记各的。离线快照不知道肥鱼的主题，没点过按深色。

### 存储：设计来自存储表，此刻的情况来自探针

存储表（`pet/data_stores.py`）有几十项，一项一块磁贴图就没法看了。所以：

- **按地方归拢，再按「硬盘没了会怎样」分块。** 一个地方（`places.PLACES`）是一个或几个根：肥鱼的（数据目录 + 钥匙串 +
  系统登记项）、个人 Claude Code 的（`~/.claude` + `~/.claude.json`）、WSL 里公司 Claude Code 的。每个地方最多三块磁贴，
  对应 `data_stores.STANDINGS`：**有备份机制**（`kept`）、**只在这台机器**（`local`，琥珀色，进待处理）、**丢了不要紧**（`free`，小一号）。
  点开是里面的每一项：叫什么、里面是什么、在哪、谁在写、丢了从哪恢复——这几句来自字表的 `stores.<键>.*`。
- **存储线**从写它的入口（肥鱼、Claude Code）连到这几块磁贴；「有备份机制」那块再连到 GitHub。
- **设计和现状分开说。** 存储表说 `config.json` 有机制备份；探针（`storage_probe.backup_state`）看配置备份此刻开没开、
  上次什么时候、上次成没成，磁贴的状态和去 GitHub 那条线跟着它走：没开 = 琥珀 + 线很淡，上次失败 = 线断开，
  开着还没备份过 = 探测不到，暂停 = 琥珀。没开、失败、暂停各有一条待处理。
- **这台机器上没有的不算缺口。** 探针数出每一项此刻有多少文件；一项也没有的存储在清单里垫底、显示成未启用，
  不计入「N 种只在这台机器上」。WSL 一侧由那边的探针自己数（同一段 `store_walk.survey_tree`），所以也有数目、
  也报不认得的文件；只有垫着的是老探针的结果（没有 `storage` 这一段）时，才只按存储表列出、不说有没有。
- **表不认得的文件**单独一块磁贴（`没登记的文件`）加一条待处理：只报名字，最多 30 个，总数照实报。
  这是存储表守卫的兜底——守卫只看源码里的文件名字面量，漏掉的在真机上露出来。
- 图上本来就有磁贴的存储（两个知识库克隆 `OWN_TILE`；`CLAUDE.md`、项目记忆、`settings.json`、插件 `ALSO_ON`）
  在那块磁贴上补一行「丢了从哪恢复」。知识库克隆另外显示和远端的差距，见下面「知识库克隆：不核对不许绿」。
- 探针**不打开任何文件**（配置备份的簿记除外）；不跟符号链接和目录联接进去；一个目录最多数 50,000 个文件，
  数不完会说（`quest.truncated`）。用户的家目录不走，只看表里点了名的文件（`storage_probe.named`）。

- **朗读目录**（存储表的根 `reading`，[长材料朗读](reading.md)）是肥鱼那一列里单独一块磁贴（`st_reading_free`，小标题「朗读目录」）：
  探针（`storage_probe.reading`）只数直接放在里面的 mp3，不进 `inbox`、不报别的文件。朗读库超过设置里的提醒线
  （`tts.reading_warn_gb`）时磁贴变琥珀、多一条待处理——**只有一句话，没有动作**：朗读库是用户特意生成的，清理由他自己到文件夹里做。
  肥鱼自己管的那份（`reading_cache`）在数据目录「丢了不要紧」那块磁贴里。

**存储表里加了一个新的根**：在 `places.PLACES` 里说它画在哪，否则 `tests/test_panorama_storage.py` 会红。

### 知识库克隆：不核对不许绿（2026-11-22）

起因是一次实机事故：个人知识库的克隆落后远端 46 个提交、9 天没拉取过，磁贴却是绿色「已连通」。探针只数领先的提交，
而且不联网——「领先 0」只是按上一次碰到远端时的样子算的。

- **磁贴上是差距和它有多旧**：副标题 `↑领先 ↓落后`（有没提交的改动再接「有改动」），下一行「核对于 月-日 时:分」。
  详情里多「落后远端的提交」「上次和远端核对」。领先和落后是一条 `git rev-list --left-right --count @{upstream}...HEAD`
  问出来的（原来只问领先，子进程数没变），仍然不联网。
- **「上次核对」只看两处文件、不起进程**（`personal_vault.remote_contact`）：非空的 `.git/FETCH_HEAD`（fetch / pull 都重写它），
  和 `.git/logs/refs/remotes/origin/<分支>`（push 成功也会动它，而 push 不写 `FETCH_HEAD`；旁边的 `origin/HEAD` 是 clone 写的），
  取最晚的。**fetch 失败时 git 把 `FETCH_HEAD` 清空、修改时间照样更新**（本机 git 2.55 实测）——所以只看修改时间会把
  「没连上」当成「刚核对过」；空文件单独记成 `check_failed`。
- **状态规则**（`sources.repositories` 里的 `vault`）：目录不在 = 断开；领先或落后不为零 = 要处理（琥珀，各一条待处理）；
  否则没核对过 / 超过 `REMOTE_CHECK_STALE_S`（现在是一天）/ 最近一次没连上 = **探测不到**（灰，一条待处理）；都不是才是已连通。
  到 GitHub 的那条线跟磁贴同一个结论。已知的差距排在「太久没核对」前面：知道的坏消息比不知道更该先看见。
- **两个按钮**：「现在核对」（动作 `check_remote`，只 fetch）和「现在同步」（动作 `sync_vault`，提交、拉取、推送，见
  [知识库同步](vault-sync.md)）。磁贴自带这两个动作（`node.actions`），详情里一直都在；待处理里，「太久没核对」那条挂核对，
  落后 / 领先 / 没提交的改动里最要紧的一条挂同步。没提交的改动那条写明几个文件、其中删除几个。只给个人侧的克隆——公司侧的 git 在 WSL 里
  （SSH 密钥只在那边），那块磁贴照样说真话，但不能从页面核对。它只 `git fetch`（`personal_vault.fetch`，每次尝试最多 30 秒），
  不动工作区和本地分支；回来后重探本机一侧，磁贴上的数字才是此刻的。没连上也重探（`FETCH_HEAD` 已经空了，磁贴要改口）。
- 每次真的 fetch 了，都在[运行记录](config-and-data.md)里记一行（任务 `vault_check`）：远端分支在这次核对前后各指向哪、
  核对后差几个提交。`busy` / `missing` 什么都没跑，不记。
- 它和灵感记录 / 蒸馏镜像的 git 不共用一把锁（那把锁在 `PersonalService` 里）：两边同时碰同一个克隆，后到的一方可能因为
  引用被锁而失败一次，重试即可。等同步器接管所有 git 操作时一并收口。

### 工作知识库的三处副本（2026-11-24）

工作知识库（AI-Base-Memory）在这台机器上有三处，图上各一块磁贴，连线说的是谁写谁：

- **WSL 克隆**（`vault_wsl`，WSL 那一格「公用」那一列）：公司侧 Claude 的家，它在这里随时提交、推送（蓝色记忆线从 WSL 的
  Claude Code 进来，GitHub 线到公司那块）。状态规则和别的克隆一样（不核对不许绿），数据由 WSL 探针同一趟读回来
  （`claude_home_probe.clone_summary`，`probes.wsl_side` 传 `--clone=` / `--mirror-log=`）：Windows 上够不着那边的 `.git`。
  详情多一行「钩子目录」（`core.hooksPath`）。
- **4-Work 镜像**（`mirror_work`，紧贴在个人克隆下面）：WSL 克隆的 git 钩子每次提交 / 拉取后把整个仓库单向复制进个人克隆的
  `4-Work/`，写一份 `MIRROR.md` 记下源提交（脚本在那个仓库的 `Workstation/mirror-to-personal.sh`）。磁贴拿 `MIRROR.md` 里的
  提交号和 WSL 克隆此刻的提交号比：一样 = 绿；不一样 = 琥珀（钩子是异步的，刚提交的几秒内也会这样）；钩子没装（`core.hooksPath`
  不是 `.githooks`）或镜像日志最后一行是报错 = 断开；WSL 那一半没到、克隆不在 = 探测不到。橙色存储线「单向镜像 · git 钩子」
  从 WSL 克隆连过来，另一条连到个人克隆（它在那个克隆里，随同步推送到个人 GitHub）。没有 `MIRROR.md` 就不出这块磁贴。
- **Obsidian 副本**（`vault_work`，Windows 第 4 列底部）：工作笔记往里写，git 经 WSL 跑；没变。

三块克隆磁贴（个人、Windows 工作、WSL 工作）**正面右下角都有「时间轴」**（节点的 `face`，页面 `draw.js` 画成按钮），详情里也有
同一个按钮；离线快照里是灰的。功能磁贴也有（2026-11-24）：功能表 `Feature.report` 写了它在浏览器里那张页的报告名，
`sources.page_action` 就给磁贴正面和详情各放一个——工作简报、个人助理、工作笔记、Slack 关注是「查看」（眼睛图标，另开浏览器页），
知识库定时同步是「时间轴」（在右栏里看）。`Feature.report` 必须是应用登记给服务的报告名（测试守着）。
`Feature.more` 是详情里「查看」后面的动作按钮（2026-11-25）：随手记磁贴的「现在整理」（`organize_captures`，不先问，
回 started / busy / empty / missing / failed）和「复习」（开复习页）。随手记的「查看」开个人简报页，因为输入框在那一页顶上。
复习页（`/report/review`，2026-11-26）是第三种报告类页面：provider 带 `page = "review"`，外壳 `review.html`、模块 `review.js`
（一次一张卡、空格看答案、1 / 2 / 3 打分），动作 `POST /api/actions/review {op: grade | flush}`。机制见[个人助理](personal-assistant.md)「随手记的复习」。
会话看板（`/report/sessions`，2026-12-04）是第四种：provider 带 `page = "sessions"` 和 `off_gui`（要读对话记录、起 `wsl.exe`，和时间轴页一样
不在界面线程上做），外壳 `sessions.html`、模块 `sessions.js`，动作 `POST /api/actions/session_board`。它不从全景图的磁贴进，从右键菜单进。
朗读页（`/report/reading`，2026-12-13）是第五种：provider 带 `page = "reading"` 和 `off_gui`（要读收件箱里的文件、读钥匙串），外壳 `reading.html`、
模块 `reading.js` + `player.js`，动作 `POST /api/actions/reading {op: start | cancel}`；从「语音」里「朗读」那张卡片的「查看」进。
「长文转语音」（`/report/reading_paste`，2026-12-22）用同一个外壳和脚本，provider 带 `paste=True`。机制见[长材料朗读](reading.md)。
工单页（`/report/work_tickets`，2026-12-31）是第六种：provider 带 `page = "tickets"` 和 `off_gui`（要起 `wsl.exe`），外壳 `tickets.html`、
模块 `tickets.js`，动作 `POST /api/actions/work_tickets {op: refresh | refetch}`；从「工单」那块磁贴的「查看」进，开着时右键 / 托盘菜单里也有。它只展示。机制见[公司侧助理](work-assistant.md)「工单页」。
provider 还可以带 `window = "app"`：`open_report` 用 Chrome / Edge 的 `--app` 开成独立窗口（`app_window.py`），开不了退回默认浏览器；
所有报告页都这样标（`render.own_window`；2026-12-23 起，之前只有会话看板和工作简报，其余开标签页）。机制见[会话看板](session-board.md)。

**一张页一扇窗**（2026-12-23，`service._open_window`）：已经开着就把那扇调到前面、最小化的还原，没开着才新开。
- **认窗靠标题**（`<页名> · 大肥鱼`，`window_icon.find_windows`，一次中位 0.33 ms），所以两张页不能重名（有测试守着），外壳一到标题就得是对的
  （`render.report_shell(title=…)`：看板的数据要等几秒）。没在前面的浏览器标签页从外面认不出来，这是全部改成应用窗口的原因。
- **调前面也要换上最新内容**：普通报告在 `open_report` 开头就重新发布；`off_gui` 的（看板、时间轴、朗读）在后台线程上重做一份（`_refresh_off_gui`）。
- **带「翻到哪」的打开**（某一组设置、某一条笔记）：改不了开着的那扇窗的网址，跟着数据发 `page.goto = {id, to}`，`client.js` 的 `follow` 交给
  `hooks.goto`。每个编号只翻一次；刚载入时带着的是以前那次的，只记下不翻（这次要翻到哪在网址里）。
- **3 秒内连点算一次**（`OPENING_S`）：浏览器还在起，窗口还没出来。
- **换过端口或令牌时**（`PanoramaServer.resumed` 为假）：之前就开着的窗里是旧地址，接不上了，不复用，另开一扇。

**每张页一扇应用窗口，各有自己的图标**（2026-12-20，2026-12-23 补齐）：会话看板青、全景图蓝、工作简报橙、个人简报紫、工作笔记绿、Slack 关注品红、
复习红、时间轴灰蓝、朗读（两张页共用）棕。图标是 `page/<名字>-icon.svg`，颜色写死，`render.ASSETS` 里登记、公开、不要令牌，任务栏上靠底色分开。
- **全景图那一页不是报告**，没有 provider：`service._open_main` 把本机服务的网址交给 `--app`，开不了退回默认浏览器；离线快照是一个文件，
  只交给默认浏览器（快照里也没有图标那一行——`/panorama-icon.svg` 在文件那儿不存在）。图标照看者的键是 `MAIN_PAGE`（空串），
  按 `render.window_title()` 找窗，有页面挂在 `/api/graph` 上等更新就算有人看着；页面载入 / 刷新由路由的 `loaded` 回调报上来
  （不带编号要现成那份的那一下），和报告页的 `_page_loaded` 走同一条信号。
- **报告外壳是几份报告共用的**（`report.html`：工作简报、个人简报、时间轴），图标不能写死在文件里：`render.report_shell(page, icon=…)`
  按 provider 的 `icon` 写进 `<head>`，只认 `ASSETS` 里登记的；外壳自己带了图标的（看板）不写第二遍。
- **换图标、重建任务栏按钮、退出时还回去**都是看板那一套（`window_icon.py`），一扇窗一个照看者；一次查看实测中位 0.25～0.27 ms（542 个顶层窗口）。
- **只换了 `open_page` 的调用方没有应用窗口**：`PanoramaService(open_page=…)` 不给 `open_app` 时，应用窗口那条路是关的（直接走 `open_page`）。
  测试都只换 `open_page`；不这样，全景图一开，测试机上就真起一个 Chrome。应用自己两个都不给，走真的。

没有页的功能也可以有 `Feature.more`（2026-11-30）：桌面布局磁贴的详情里是「保存当前布局」（`save_desktop_layout {update: true}`，先问）、
「从当前窗口添加」（`save_desktop_layout {update: false}`）、「立即恢复」（`restore_desktop_layout`），回 started / busy / empty。
`Feature.facts` 让功能在详情里多几行（cfg → `[(文案键, 参数)]`，`sources` 翻译成 `panorama.<键>_label` / `panorama.<键>`）：
桌面布局用它列规则数、桌面数和规则表里的提醒（同名工作区、写错的桌面名、按标签页标题认的浏览器）。机制见[桌面布局](desktop-layout.md)。
正面的按钮很小：动作的结果只换按钮里那格字（超长省略，全句在悬停提示上），开了页的 2.5 秒后换回原来的字（`repair.js`）。

**时间轴在右栏里看**（2026-11-24，`timeline.js`）：动作字典带 `show: "panel"` 的按钮不发动作，而是在右栏占详情那张卡的位置，
显示和时间轴页同一份数据（`GET /api/report/activity`，再挂着 `?after=编号` 等更新的：刚同步 / 核对完会自己刷新）。
- 打开时右栏不到 640px 就临时放宽到 640，关掉还原，不存；用户拖过的宽度照旧。
- 面板头上「在新页面打开」才真的发 `open_report`、另开浏览器页（按钮上的「已在浏览器里打开」也只出现在这里，不再盖住磁贴）。
- 「关闭」或点任一块磁贴、点待处理 / 「用到 / 被谁用」里的跳转，都把详情放回来；服务重发图、页面原地重画时它不关
  （和设置面板一样，整页只有一个、跨重画存活）。
- 取数据就是整页用的那个 `client.js` 的 `follow`（见「两段采集」）：连不上每 3 秒重来，留着最后一份；一份都没有就说「读不出来」；
  被拒了（4xx）不再敲门；标签页藏着时不挂请求。关掉面板 = 调它返回的 `stop()`，路上那个请求的回答丢掉。
- 样式：`.waterfall` 那一段在 `activity.css`，时间轴页和全景页都链它（全景的离线快照内联进去）；右栏的紧凑版（列窄一档）
  在 `app.css` 的 `.tl` 下面。

### 连接器详情

点一块连接器磁贴，清单里每一条下面跟着几行：**连到哪**（地址或命令行）、**类型**（远程服务 / 本地命令）、**上次探测**。

- 三种来源，能知道的多少不一样，图上如实分开：
  - `claude mcp list` 的实时结果（现在只在 WSL 一侧跑）：每条有状态、连到哪、探测时间（`mcp_probed_at`）。
    claude.ai 账号上的连接器、插件带的、自己登记的都在这一份里。
  - `~/.claude.json` 里登记的 MCP 服务器（`claude_home_probe.mcp_detail`）：用户级的和项目级的（`projects.<路径>.mcpServers`），
    每条有类型（`type`）、地址或命令行、环境变量和请求头的**名字**。这是配置，不是体检：它不说通不通。
    WSL 一侧一直有这块磁贴（「本地 MCP」）；这台机器上登记了才多一块 `mcp_win`。
  - 个人账号在 claude.ai 上的连接器：本机只读得到「连过哪些」，没有地址、没有状态、也没有探测时间，所以这些行下面什么都不跟。
- **「上次探测」是那份数据真正的年龄**：两个 Claude Code 入口磁贴上各有一行。重新打开页面时 WSL 那一半先垫着上一轮的结果，
  这时写的是上一轮的时间，后面带「（正在重新探测…）」，新的到了再换。
- **地址和命令行里的密钥不带出来**（探针里就换掉，进不了图和快照）：地址去掉 `账号:口令@` 和查询串（原来有查询串就留一个 `?…`）；
  命令行里名字像密钥的参数（`--token X`、`--api-key=X`、`TOKEN=X`）把值换成 `***`。认的是**参数名字**像不像，不是值，
  所以直接把密钥当位置参数写在命令行里的认不出来。要看原文，点「查看」开 `~/.claude.json`（那条路不脱敏）。

**详情栏的列表怎么摆**（2026-11-20，对所有带条目的磁贴一样，连接器只是条目最多的那块）：

- **默认紧凑**：每条一行（状态点 · 名字 · 右侧一句）；带说明的条目行首是 ▸，点了展开那一条的 `dl.more`（再点收起）。
  展开状态按「磁贴 id + 条目名」记在 `interact.js` 的模块变量里，数据更新重画后还在。列表头上一行工具：条数、
  「全部展开 / 全部收起」（存 `localStorage`，只是这个浏览器的便利）。
- **列表内筛选**：超过 5 条时多一个输入框，按名字 / 右侧一句 / 说明里的值过滤（`util.rowMatches`，不分大小写），只改每条的
  `hidden`、不重画（重画会丢输入焦点）；筛选词按磁贴记住。页顶的搜索框照旧只高亮磁贴。
- **相对时间**：事实和说明里长得像 `YYYY-MM-DD HH:MM(:SS)` 的值，后面补「· N 分钟 / 小时 / 天前」（`util.ago`，不到 1 分钟是
  「刚刚」，未来时间不补），按画的那一刻算——数据更新会重画，所以不另起定时器。
- **右栏能拖宽**：两列之间有一条把手（`#gutter`），拖动改 CSS 变量 `--aside-w`（`util.clampAside`：300–720px，默认 380），松手存
  `localStorage`，双击复原；地图跟着重算。窄于 1280px 的单栏版面把手藏起。离线快照同一套外壳，也能用。

### 工作空间（「项目与会话」磁贴）

两个 Claude Code 各有一块：它在哪些项目目录里干过活、各有多少次会话、上次什么时候。

- 数据由家目录探针带回来（`claude_home_probe.workspaces`）：`~/.claude/projects/` 下每个**有会话记录或有记忆**的目录一条，
  最近用过的在前，最多列 60 个（总数照实报）。既没有会话也没有记忆的目录只数个数。
- **真实路径不猜。** 目录名是绝对路径编码出来的（不是字母数字的字符全换成 `-`），反过来解不回去。所以：先拿 `~/.claude.json`
  里登记的项目路径编码后去对目录名；没登记的，看最新一份会话记录开头的工作目录，**编码后正好等于目录名才用**
  （会话中途换过目录的对不上）；都不行就写「不知道」，灰点。
- **目录还在不在**：路径知道、目录已经删掉的显示成未启用（变淡、垫底），并合成一条提示——它的会话记录和记忆还占着地方。
  路径是另一个系统的写法（在 WSL 里看到 `C:\…`）答不了，也是灰点。
- 每条下面：路径、会话原文多少次多大、记忆几条、上一次会话的几个数（时长、花费、增删行数——来自 `~/.claude.json`
  里那个项目的 `lastDuration` / `lastCost` / `lastLinesAdded` / `lastLinesRemoved`，没登记的项目没有）。
- **只读文件名、大小、时间**，外加会话记录开头的那一个 `cwd` 字段。会话里说了什么不读、不带。没有会话标题：
  那要读会话内容，这一步不做。
- 空的项目目录攒到 20 个以上单独提一句（自动化跑出来的一次性目录会留下很多）。

### 记忆按作用域（「记忆一览」）

页面右上角的「记忆一览」，和 `CLAUDE.md`、项目记忆这四块磁贴详情里的同名按钮，打开一张面板：每台机器一栏，
栏里先是全局，再是各个项目。

- **作用域是记忆放在哪决定的**，三层：机器（这台 Windows 上个人的、WSL 里公司的）→ 全局（那个家目录的 `CLAUDE.md`，
  受管块里每条规矩算一条；受管块之外你自己写的只列小标题）→ 项目（`projects/<项目>/memory/` 里每个文件，`MEMORY.md` 是目录不算）。
- **数据由家目录探针顺手带回来**（`claude_home_probe.memory_index`）：每个记忆文件只读开头 4 KB，取文件头里的
  `name` / `description` / `type`，没有文件头就取第一个标题或文件名。**只带名字和说明，不带正文**；说明和规矩正文截到 240 字，
  最多 600 条。两边是同一份探针，所以 WSL 一侧也有。
- **标记只按字面判**（`memory_scope.analyse`）：标题一样（不分大小写、不看标点和空白），或者说明一样（归一化后不足 12 个字的不比）。
  换了个说法的同一件事判不出来——那要模型去读，这里只做便宜、确定、不会冤枉人的那一半。
  - `重复`：同一台机器上还有一条一样的；
  - `像是全局的`：同一条出现在这台机器的两个以上项目里（同一个仓库的几个工作区各带一份记忆时会大量出现）；
  - `全局里已有`：这台机器的全局规矩里已经有了，项目里这份多余；
  - `两边都有`：另一台机器上也有。**不算放错**，个人和公司各需要一份，只是告诉你。
- 后两种「放错作用域」加上重复，每台机器合成一条提示（`info`，不是要处理）挂在项目记忆磁贴上。
- 面板不向服务要东西，数据就在图里（`G.memory`，文字由 `sources.memory_view` 配好）。条目带「查看」，
  点了直接在文件查看面板里翻到那个文件（WSL 一侧的经 `wsl.exe` 读）；离线快照里没有。Esc 一次只关最上面那一层。
- 这一步**只看不改**：不能在页面上合并、移动或删除记忆。

### 指令清单（每个会话都会加载的文件）

页面右上角的「指令清单」，和两块 `CLAUDE.md` 磁贴详情里的同名按钮，打开一张面板：每台机器一栏，每个文件一行。
决定和没选的路见 [ADR 0039](adr/0039-instruction-files-are-read-the-way-they-load.md)。

- **列的是 Claude Code 在用户级自动加载的文件**，照它自己的规则找（`instruction_agent.instr_scan`）：
  1. `~/.claude/CLAUDE.md`；
  2. 它用 `@路径` 引用的文件，一层层跟下去，最多 5 层。`~` 是家目录，相对路径按写这行引用的那个文件算；
     代码块和行内代码里的 `@` 不算；前面紧贴着字的 `@`（邮箱）不算；指向不存在的文件时，只有写成路径的
     （`~/`、`./`、`../`、`/` 开头，或以 `.md` 结尾）才列成「文件不存在」，`@某人` 这种不列；
  3. `~/.claude/rules/` 下的每个 `.md`，子目录也算。目录或文件是软链接就跟过去，行上写出真实位置。
  各仓库自己的 `CLAUDE.md` / `.claude/rules` 不在这里。规则文件里的 `@` 引用不跟（文档没说会跟）。
- **每行有什么**：路径、怎么被加载的（全局指令 / `@` 引用并写明来自哪个文件第几行 / 规则目录）、标题和说明（文件头里的
  `title` / `name` / `description`，没有就拿第一个小节）、行数、大小、修改时间、小节名、`paths` 条件（带条件的规则只标出
  条件，不判断此刻生效没有）。同一个文件第二次被加载时再列一次，标「前面已经列过」，正文不重复带。
- **搜索查的是正文**，在页面里做：不分大小写，命中的行带行号列在文件下面（一个文件最多 30 行，再多说还有几处），
  文件名和标题命中也算。右上角写「几处，几个文件」。「展开全文」在原地看整个文件，带行号。
- **数据不在图里。** 面板每次打开向本机服务要一遍（`GET /api/instructions?side=win|wsl`，一侧一次），看到的是此刻磁盘上的
  样子；不缓存、不落盘、不进离线快照（快照里这张面板只说要肥鱼开着）。正文原样给，不脱敏，和文件查看一样。
- **这条通道和文件查看不是同一道门**：它跟着链接、跟着引用走到 `~/.claude` 之外，因为这些文件就是这样被加载的。
  换来的约束是**页面指不了路径**（请求里只有 `side`，多给的参数没人看）、**只读文字页**（`.md` / `.markdown` / `.txt`，
  开头没有 NUL；别的只报名字）、一个文件最多 256 KB，一共最多 200 个、2 MB。
- **WSL 一侧**把 `instruction_agent.py` 的源码加一行 `instr_main('{"op": "scan"}')` 从标准输入喂给 `python3 -`，
  命令行上什么都没有。那边没回话 → 503 `unavailable`，那一栏说「这一侧没有回话」，另一栏照常。
- 图每重画一次面板脚本会换一份新的；读到的内容、搜索词、展开了哪几个记在面板元素上，搜索框不重建，正在打的字不丢。
- 这一步**只看不改**：不能在页面上增、删、改规则。

**加载记录**（清单说的是「按规则应该加载什么」，这一段说的是「会话实际加载了什么」）：

- **来源**是 Claude Code 的 `InstructionsLoaded` hook：每加载一个指令文件报一次，肥鱼的 hook 脚本把路径、类型、加载原因、谁引用的、
  工作目录追加到 `agent-events/<agent>.loads.jsonl`（写方见 `docs/agent-link-protocol.md` §3.1）。只记路径，不读也不存内容。
  肥鱼自己起的无界面运行不记。
- **装不装由你定。** 这条 hook 不算联动的一部分：没装不报「缺 hooks」，联动那条线不受影响。`/api/instructions` 的回答里带
  `hook`（那一侧的 `settings.json` 里有没有肥鱼的这一条，扫的时候顺手读）。没装时面板在那一栏的末尾说明并给一个「装上加载记录」——
  它就是 `repair_hooks` 动作（先 `confirm()`，文案写明多记什么），把肥鱼的全部 hooks 重写一遍，连这一条。本机当场装好、面板重新读；
  WSL 后台装，按钮上说明。
- **读**在打开面板的那一次请求里做（`instruction_loads.summary`）：只读文件末尾 512 KB，按会话分组，最新的 10 个给页面，一个会话最多列
  200 个文件。路径换成给人看的写法（家目录写成 `~`、正斜杠；WSL 一侧的家目录由那边扫的时候报回来），和清单里那一行的 `path` 或 `real`
  对上就算同一个文件；带盘符的路径不分大小写。
- **页面上**：每个文件下面一行「最近几个会话里加载过 · 上次什么时候」。装了 hook、有会话记录、这个文件却一次没出现的，标
  「最近 N 个会话里没有加载记录」——带 `paths` 条件的规则不标（它本来就不是每次都加载）。清单后面是「最近的会话实际加载了什么」：
  时间、项目文件夹、几个文件，点开看每个文件和加载原因（启动时 / 被引用 / 进到子目录时 / 路径匹配时 / 压缩后重新加载）。
  这里也会出现清单里没有的文件：项目自己的 `CLAUDE.md`、项目规则、子目录里的。搜索时这一块不画。
- **开销**：一次加载多起一个 shell。实测（2027-01-01，本机）Git Bash 下每次比空壳多约 2 毫秒（空壳本身约 37 毫秒），WSL 里约 4 毫秒
  （空壳约 4 毫秒）。记录每行约 300 字节；超过 1 MB 时肥鱼启动会裁到最新的 512 KB。

### 改设置：写入链路

本机服务第一批**会改东西**的接口：`GET /api/settings/<组>`（值、版本、每一项怎么画）、`PATCH /api/settings/<组>`、
`GET /api/audit`。页面上的入口见下面「改设置：页面上的入口」；审计记录还没有地方翻（路线图 M3 最后一项）。

```mermaid
sequenceDiagram
    participant P as 页面
    participant H as 本机服务（请求线程）
    participant G as 主进程界面线程
    participant D as config.json
    P->>H: PATCH {base: 版本, changes: {项: 值}}
    Note over H: 守门（server.py）：Host → 来源 → Sec-Fetch-Site → 令牌 → JSON、不超过 17 MiB
    H->>G: on_gui：排一个队列信号，请求线程等结果
    G->>D: reload()
    Note over G: 版本 → 可用 → 逐项校验（check_changes）
    G->>D: set + save()
    Note over G: 记审计 → 应用链 → 重新发布功能磁贴
    G-->>H: 新版本和新值，或者拒绝的原因
    H-->>P: 200 / 400 / 404 / 409 / 422 / 500 / 503
```

- **只有界面线程碰 `Config`。** 请求线程经 `PanoramaService.on_gui` 把活儿排过去再等（最多 10 秒）。等不到、而那边还没开始，
  这次调用就**作废**并回 503 `busy`——界面线程之后轮到它也不会再跑，不然页面以为没改成、过一会儿设置却自己变了。
  已经开始跑了就接着等它跑完。
- **先 `reload()` 再写。** 设置窗口是另一个进程，它可能刚改过同一组：先重读，下面的版本比较才是拿盘上现在的值在比。
  （别的键不靠这一步保护，`Config.save()` 自己会合并。）
- **版本是这一组生效值的指纹**（`settings_table.version`），页面读的时候拿到、写的时候交回来。对不上回 409 `stale`
  并附上现在的值。它不是计数器：值改过又改回去，原来的版本号就又有效了——页面看到的值和现在一样，没有东西会被盖掉。
- **提交的值被功能自己的校验改掉了，就拒**（422 `invalid`，指出是哪几项）。`normalize` 遇到不合法的值不报错，而是悄悄换成
  默认值；读配置时这是对的，写的时候会让用户以为存上了。`check_changes` 把改动合进去过一遍 `normalize` 再逐项比，
  不一样就是被改掉了。文本只容许去掉首尾空白这一种差别；连「9」被规范成「09:00」也算不一样。模型名、effort 会拼进
  shell 命令，这一步等于复用了它们已有的白名单。
- **一次请求要么全存、要么全不存**；只能逐项改，不能整块换掉一层字典；表里没有的项一律拒。存不上（`save()` 失败）
  就把内存里的值退回去，回 500 `save_failed`。
- **审计**（`pet/settings_audit.py`）：每改一项记一行到数据目录的 `settings-audit.jsonl`——时间、组、项、旧值、新值、来源，
  最多 500 行。旧值新值记原文（提示词也记），单个值超过 8192 个字符截断。它只留在本机（存储表里是 `mixed` / `disposable`）。
  审计写不进去只进日志，不让已经存好的设置回滚。
- **密钥走岔路**（`secret` 控件，[ADR 0034](adr/0034-secrets-go-in-through-the-page.md)）：守门、版本、可用照旧，之后不碰配置，
  由 `PanoramaService` 的 `secret_set` 直接存进系统钥匙串；存不进回 500 `secret_store`，写法不对回 422（代码 `bad_secret`，不带提交的值）。
  一次请求只许改这一项，和别的一起交是 400。回答里只有 `secret: {present, tail}`；审计那一行是 `{group, setting, secret: "changed"}`，
  没有旧值新值；和存着的一样就什么都不做、不记。
- **改完之后**：调应用链（应用构造服务时传进来的 `_apply_external_config_change`，和设置进程存盘后主进程走的是同一条；
  它出错不影响已经存好的设置），再拿上一次发布用的事实把「功能」那一段按新配置重读、发布一次，开着的页面原地更新。
  采集和重探发布时用的都是界面线程最近读到的「功能」那一段，不是自己开头时的那份，所以晚回来的不会把刚改的设置盖回去。
  声明了 `Group.reprobe` 的组（GitHub 与知识库）再重探那一侧：末 4 位、克隆在不在是探针读来的。
- 日志里只记改了哪一组的哪几项，**不记值**。

**页面这一侧的表单**是 `page/form.js` 的 `settingsForm(host, S, send, on)`：`show(描述)` 按 `GET /api/settings/<组>` 的回答画，
页面里没有任何一项设置的名字。

- 九种控件：开关（`role="switch"` 的复选框）、下拉、可自填的下拉（值不在可选值里就自动打开自填框）、数字、单行文本、长文本、
  一行一个的列表（`lines`：值是字符串列表，框里一行一项；存的时候每行去掉首尾空白、空行不要，打回原样不算改过）、
  记录表（`records`：值是字典的列表，描述里的 `fields` 是列；一行一条，「加一行」「×」删行，整张表一个「保存」；草稿是一组对象，
  第一次改时从当前值复制；存的时候每个字段去首尾空白、全空的行不要，和服务那边 `_as_stored` 一样，打回原样不算改过）、
  密钥（`secret`：`type="password"`，框永远是空的，旁边写「已保存 · 末 4 位」；填了点「保存」才替换，存上就从页面上清掉）。
  下拉的可选值可以是整数（详情卡文字大小 85 / 100 / 115 / 130）：`<option>` 的值只能是字串，提交时按 `choices` 换回声明的那个值，
  服务那边按类型校验（字串 `"115"` 是 `not_a_choice`）。
  收在「高级」里的折起来，标出有几项。每个控件都有 `<label for>` 指着它；状态行是 `role="status"`。
- 数字可以带上下限和单位（设置表里的 `Setting.bounds` / `unit`，描述里的 `min` / `max` / `unit`）：输入框带 `min` / `max`，整数范围再带 `step="1"`，
  后面跟着单位。超出范围或该是整数却带小数的，页面自己就不交，那一行写明能填多少到多少；服务那边同样按 `bounds` 拒（`out_of_range`）。
  不声明就会落到功能的 `normalize` 上——它把 3 悄悄夹成 5，用户以为存上了 3。
- 下拉的选项可以带显示文字（`Setting.labels`，描述里和 `choices` 一一对应的 `labels`，空串 = 照原样显示值）：写了文字的显示「文字 · 值」，
  值是空串时只显示文字。个人助理的模型和 effort 存空串表示「跟 AI 对话一致」，就靠它写出来。
- 一组可以带一段「这个功能怎么运作」（`Group.help` → 描述里的 `help`，2026-12-22）：表单最上面一行，默认收着，存一项之后还开着。
  文字先整段转义，再只放回 `<b>` 和 `<br>`。
- 一个配置键可以分成几组（会话记忆蒸馏的个人侧 / 公司侧）：每组把另一组的键写进 `not_editable`，磁贴用 `Feature.settings_group`
  指明是哪一组（不写就按 `config_key` 找）。
- 一组也可以是**平铺**的（`flat=True`，2026-12-20：语音报时 `voice_chime`、语言窗口与系统 `general`）：每一项就是一个顶层配置键。
  写入链路不变，只是「读这一组」「放回这一组」换成 `settings_table.stored` / `store`——后者只动改了的那几个顶层键。
  页面、接口、审计都看不出区别。规矩见[设置与右键菜单](settings-and-menu.md)的「平铺的组」。
- 一项设置可以声明这台机器上有没有（`Setting.available`，2026-12-20）：没有的项描述里不出现、页面不画，硬写报 `unavailable`；
  版本仍按整组的生效值算。规矩见同一篇的「这台机器上没有的项」。
- **什么时候交**按描述里的 `commit`：开关、下拉、数字一动就交；文本和列表等用户点「保存」，改了没存的那一行左边一条琥珀色，可以「撤销」。
  打字时不整张重画（只换那一行的按钮），所以光标不会丢。
- 长文本有 `builtin`（内置文字）时：值为空就把内置文字放进框里，旁边说「正在用内置的」；存的时候文字和内置的一样就存空，
  「恢复内置」把框里换回内置文字。和 Qt 设置窗口的提示词编辑器同一个规矩。
- 服务的每一种回答：200 换成新值、说「已保存」；409 `stale` 换成回答里带的现在的值；422 在那几项下面标红，值回到存着的；
  503、409 `unavailable`、500、连不上各一句话。**没存上的文字任何时候都不丢**，只有存上了才清掉。
- 交出去之后、回答到之前，所有控件变灰，再点也不会发第二次；点下去的那个值先显示着（开关不会先弹回去）。
- 依赖开关（`depends_on`）关着时，那一项变灰；依赖的是一个有空串选项的下拉时，选着空串就变灰。这一组在这台机器上用不了（`available` 是假）时，整张表单变灰，顶上说为什么。
- 样式在 `app.css` 的 `.sform`，控件颜色一律用 `--m-*` 令牌；尊重系统的「减少动效」。

### 改设置：页面上的入口

已搬过来的组（2026-11-19）：工作简报、Slack 关注、工作笔记、个人助理、会话记忆蒸馏（两组），以及 `agent_link` 一个配置键分成的五组——
本机联动 `link_win`、WSL 联动 `link_wsl`（公司带）、会话小鱼 `session_fish`、最近的对话 `session_history`、
会话提示音 `link_sounds`（2026-11-21 从设置窗口「互动 · Agent 联动音效」搬来：总开关、四个时刻各自的开关和声音、音量、冷却；
设置窗口原处留 `settings_moved.moved_row`；播放点 `AgentLinkManager._emit_sound` 每次读配置的当前值，存了就生效；
2026-12-13 同组加了「等你时念一句」的开关、「发出指令后提示下一个在等的对话」的开关，都不挂在提示音总开关下，机制见[会话小鱼](session-fish.md)）。
同日新增一组「语音合成来源」`tts`（来源下拉、MiniMax 的音色 / 模型 / 平台；它本来就不在设置窗口里，所以没有要删的旧控件），机制见[人设与语音](persona-and-voice.md)。
搬一组，设置窗口里那一组的控件和保存代码同时删掉，原处留一行说明和一个按钮（ADR 0014：任何时刻一项设置只有一个编辑入口）。
2026-12-20 「语音」页余下的语音报时 `voice_chime` 也搬来了（一块磁贴，走 link 这条路，不调模型）；同日搬来的节日提醒次日整个下线（ADR 0030）。
2026-12-22 「通知」整个域搬来，一组 `notifications`、「大肥鱼设置」里一块磁贴；下拉的可选值可以现问这台机器（`Setting.live_choices`：弹在哪块屏）。
2026-12-22 「桌面组件」（灵动岛）整个域搬来，一组 `island`、「大肥鱼设置」里一块磁贴；图标旁边的「选图片…」弹系统的选文件对话框（见下面「动作：设置项旁边的按钮」）。
2026-12-19 这一组改名「语音」，并入从设置窗口搬来的 Edge 音色 / 语速 / 音调 / 音量；来源下拉旁有「试听」（`preview_voice`）。图上个人云端单独一列（`sources.SPEECH_COLUMN`，种类 `speech`，中性灰：账单是个人的，但给所有 AI 用）里多了两块来源磁贴 `voice_minimax` / `voice_edge`（`sources.voice_services`）：颜色照实——试通过才绿，没试过是灰的，选了 MiniMax 却没有密钥或上一次没成是红的；密钥只显示末 4 位，详情里有「现在检查」。

`agent_link` 前四组在设置窗口里本来就没有控件（提示音效那一组有，2026-11-21 搬的时候删了控件和保存代码），删的是**右键菜单里的选值子菜单**：
开关留在菜单（通道、每个会话一只小鱼、记录最近的对话），上限 / 保留天数 / 配色 / 字号 / 桂冠换成一条「会话小鱼设置…」
（工作简报 / Slack 关注的开关、间隔、「现在生成 / 现在检查」2026-11-21 起也不在菜单里了：页上有，菜单项只开页）
（`SpriteMenuFacade.open_session_fish_settings` → `open_config_panorama(focus="session_fish")`，会话小鱼自己的菜单同一条）。
页面改完的生效链：`_apply_external_config_change` → 各窗 `refresh_pet_settings` → `AgentLinkManager.apply_config` 启停监视器
（**从不写 hooks**，ADR 0006；hooked 通道「在跑 → 停」时顺带卸掉肥鱼自己装的 hooks，和菜单关闭一样）；
`OverlayShell.refresh_settings` → `_sync_session_settings`：关掉开关在场的会话小鱼离场、核对一次名册（保留天数）、换桂冠、
「最近的对话」重取，它的保留天数 / 条数真变了才重扫一遍 transcript。

### 动作：待处理里的「修复」

页面上第一个**不是改设置、而是请主进程做一件事**的入口（2026-11-19）：联动开着、那一侧的 `settings.json` 里却没有肥鱼的 hooks 时，
待处理里那一条和 `settings.json` 磁贴的详情各出一个「修复」按钮。

```mermaid
sequenceDiagram
    participant P as 页面（repair.js）
    participant H as 本机服务
    participant G as 主进程界面线程
    participant F as ~/.claude/settings.json
    P->>P: confirm()：同意文案（同右键菜单那条路的 Qt 弹框）；取消什么都不发
    P->>H: POST /api/actions/repair_hooks {agent: claude | claude_wsl}
    H->>G: on_gui（和改设置同一条路）
    G->>F: AgentLinkManager.install_hooks_consented(agent)
    Note over G: 本机当场写 → installed；WSL 后台起 wsl.exe → pending，装完发 install_finished
    G-->>P: {state: installed | pending | failed}
    G->>G: 装好的那一侧重探一次（PanoramaService.refresh(side)），发布，页面原地重画，那条线变回来
```

- **动作是独立的 POST，不藏在 PATCH 设置里**：打开通道的开关永远只是起监视器，装 hooks 永远是另一次明确的点击（ADR 0006 的决定不变，
  只是同意框从桌面搬到了用户正看着的页面；ADR 末尾有补记）。服务端拿到请求就视为「用户点了是」，只调管理器的「装」那一半
  （`install_hooks_consented`），不再弹 Qt 的问题框；菜单那条路仍是 `set_enabled` 先问再调同一个「装」。
- **登记**：`actions.py` 里一个处理器 `handler(body) -> dict`，应用构造 `PanoramaService` 时传 `actions={"repair_hooks": ...}`；
  路由 `POST /api/actions/<名字>` 把它转到界面线程。处理器自己校验参数（只认两条 hooked 通道，400 `bad_agent`；没有管理器 503
  `no_manager`），不认识的名字 404，处理器出错 500 `action_failed`。
- **装完重探**：`_republish` 只重读功能、不重探，而 hooks 在不在是探针读文件得来的。`PanoramaService.refresh(side)` 只重探一侧，在后台线程里，不开浏览器；
  探完只把这一侧换进**最近一次发布的**那份，期间改的设置、另一侧的新结果都不会被盖回去。同一侧连着重探两次，只有后起的那次能发布。
  一轮完整采集正在路上时先记下，等它完了（成不成都算）再探：那一轮可能在动作之前就读过这一侧了。
  WSL 那条装完由 `install_finished` 信号触发重探（处理器对同一个管理器只接一次）。
- **页面**：`repair.js` 的 `actionButton` / `runAction`；结果写在按钮上（`installed` / `pending` / `failed` 可再点 / 连不上可再点）。
  离线快照里按钮是灰的。待处理项在数据里多一个 `action: {name, agent, side}`（`Graph.quest(..., action=)`），别的待处理项没有。
- **磁贴自己带动作**（`node.actions`，2026-11-22）：详情里把它们都画出来，一直都在；没有的磁贴照旧用名下第一条带动作的待处理。
- **按钮不认识具体是哪个动作**（2026-11-22，为「现在核对」改的）：`action` 里还可以写 `words`（按钮那组字在界面文字里的前缀，
  默认 `repair`：按钮上是 `ui.<words>`，过程和结果是 `ui.<words>_working` / `ui.<words>_<结果>`）、`ask: false`（不先 `confirm()`；
  装 hooks 仍然每次都问）、`body`（POST 的内容，默认 `{agent}`）。结果是 `failed` / `busy` / `missing` 或连不上时按钮可以再点，
  别的结果保持灰着等页面重画。加一个新动作 = 来源里写这几项 + 文案库里加那组字 + `render.PAGE_KEYS` 登记，`repair.js` 不用动。
- **要联网的动作不占界面线程**：处理器标 `off_gui = True`（`check_remote`、`sync_vault`），`PanoramaService.run_action` 就在请求线程上
  直接调它；它要碰 `Config` 的那几步（读克隆目录、让服务重探）自己经 `on_gui` 回界面线程。别的动作照旧整个在界面线程上跑。
- **要起进程的报告也一样**（2026-11-22，时间轴页）：provider 标 `off_gui = True`，界面线程永远不调它（`publish_report` 直接跳过，
  `open_report` 只起服务、开浏览器）。页面来要现成的那一份时（`GET /api/report/<名字>` 不带 `after`），服务在请求线程上重做并发布
  ——所以这种页每次打开 / 刷新都是此刻的；`refresh_report(名字)` 给动作在跑完之后叫一声，有人开过那一页才重做。
  发布台（`Feed`）同一时刻只能有一个发布者：全景图的发布在一把锁里（两轮采集、界面线程都会来），这类报告一份一把锁，慢的那份不挡别的报告。
- **开一张报告页也是动作**：`open_report {report}`（界面线程上调 `PanoramaService.open_report`），回 `opened`。按钮对 `opened` 不灰掉
  （开的是另一张页，图不会重画）。知识库克隆磁贴的「时间轴」用它。

### 动作：设置项旁边的按钮（试听、选图片）

第二种动作（2026-11-21）：**一项设置旁边的按钮**。设置表里 `Setting.action` 写一个 `settings_table.ACTIONS` 里的名字（`preview_sound`；
后来加了语音的 `preview_voice`，2026-12-20 加了 `preview_chime`——语音报时总开关旁边的「试听」，
处理器 `actions.preview_now(组, 触发)`：只认自己那一组，在界面线程上调 `AppShell.trigger_voice_chime_now`，回 `played`），`describe` 把它随这一项交给页面；`form.js` 画一个按钮（文字取 `form_<动作名>`），点了把
`{group, id, value: 页面上此刻选着的值}` `POST /api/actions/<名字>`（`settings.js` 的 `actor`，和「修复」同一个口），回答只写在表单的
状态行上（`played` / `missing` / 失败 / 连不上），不改任何值、不锁表单、不用确认框。处理器 `actions.preview_sound`：只认设置表里标了这个动作
的项（别的 400 `bad_setting`），`builtin:<id>` 按 `click_sound.BUILTIN_AGENT_SOUNDS` 找文件、否则当路径，文件不在回 `missing`；音量取那一组
存着的 `sound_volume`；在界面线程上 `play_sound`（QtMultimedia 的对象只能在那条线程上建）。它和联动真正的播放点只共用 `play_sound`
这一个出口，不动联动的冷却。

**带回一个值的动作（2026-12-22 `pick_island_icon`，2026-12-23 `pick_chat_background`；两个都是 `actions.pick_image`）**：浏览器给不出本机文件的真实路径，所以由肥鱼弹系统的选文件对话框
（`folder_picker.ask_file`，置顶，不然躲在浏览器后面）。处理器标 `off_gui`，在请求线程上等人挑完（最多 10 分钟），界面线程只管弹框
和读配置。它**不存设置**：回 `picked` 和 `value`，`form.js` 拿着这个值照常 `PATCH`，版本、校验、审计都走同一条路。别的回答写在状态行上：
`cancelled` / `unusable`（不是图）/ `busy`（对话框已经开着）。能收下什么由那一项的 `live_choices` 说了算——只有固定的那几个、在用的和刚挑的
那一张，页面自己编一个路径交上来是 `not_a_choice`。一项要不止一个按钮时写进 `Setting.more_actions`（「打开文件夹」）；按钮和回答的文字
按动作名取（`form_<动作名>`、`form_<动作名>_<回答>`），没有就用试听的那几句。收图、清旧副本、记住刚挑的那一张在
`pet/image_shelf.py`，每一项一个 `ImageShelf`（放哪个子目录、最长边多少）；清的只是自己起的名字，用户自己的文件不碰。
守卫：`tests/test_island_icon_pick.py`、`tests/test_settings_chat_look_group.py`。

**检查 GitHub Token（2026-12-23，`check_vault`）**：Token 旁边的「检查」。处理器 `actions.check_vault` 标 `off_gui`，只回界面线程读一下克隆目录，
再按**存着的** Token 跑 `pet/github_check.py`；页面打了一半、还没存的不参与，也不会随请求带过来。回 `works` / `read_only` / `rejected` /
`hidden` / `no_token` / `no_clone` / `not_github` / `unreachable` / `busy`，各有一句话。结果不落盘，图上仍写着「平时不探测」。

**测试模型服务的连接（2026-12-23，`check_service`）**：API Key 旁边的「测试连接」。同样 `off_gui`、只测**存着的**地址、模型和 Key，最多等 10 秒。
回 `works` / `refused` / `busy`，带一句 `message`（对方怎么说的）；文案里写了 `{message}` 的状态才会显示它，页面照样转义。
对方把 Key 抄在报错里的，在统一入口 `anthropic_provider.test_connection` 就抹成「…」——岛上的体检走的也是它，那句话会写到图上和离线快照里。
测的是使用中的那个而且通了，就告诉体检器（`note_success`），岛上的连接图标不用等下一次体检。

**添加 / 删除模型服务（2026-12-23，`add_service` / `delete_service`）**：磁贴详情里的两个，`{group}`，在界面线程上跑（只碰配置和钥匙串，不联网）。
回 `added`（带 `open`：新的那一组）/ `deleted` / `in_use` / `missing` / `failed`。按钮为它们多认了三样，写在 `action` 里：
`subject`（确认那句话里 `{name}` 的位置写谁）、`why`（现在不能做的原因：按钮灰着、悬停说明）、`last`（排在那排按钮的最后）。回答里带 `open` 的，
页面马上打开那组设置，它的磁贴要等重探完才画出来，画出来的那一次就选中它。规矩见[设置与菜单](settings-and-menu.md)「模型服务列表与 API Key」。

```mermaid
flowchart LR
    Q["设置窗口（另一个进程）<br/>「到配置全景里改」"] -- "写 overlay-settings-command.json<br/>open_panorama + focus=组" --> M["主进程<br/>壳 / AppShell 消费指令"]
    M -- "open_config_panorama(focus)" --> S["PanoramaService.open"]
    S -- "浏览器打开 …/#令牌&settings=组" --> B["boot.js：取走令牌，抹掉地址"]
    B -- "第一张图画完 → openSettings(组)" --> P["选中那块磁贴，打开设置面板"]
    T["磁贴详情的「设置」按钮"] --> P
    P -- "GET /api/settings/组" --> F["form.js 画表单"]
    F -- "api.patch：PATCH {base, changes}" --> W["写入链路（上一节）"]
```

- **「大肥鱼设置」是一块会展开的磁贴**（2026-12-21）：只通到一组设置、图上没有线的那几块（语言窗口与系统、语音报时、会话提示音、
  会话小鱼、最近的对话）收在它里面，它紧挨在「大肥鱼」那一条下面（2026-12-22 从这一列最后挪上来）。点一下在旁边弹出一块悬浮面板，子磁贴摆在里面；再点一次、点空白处、选别的磁贴或按 Esc 收起。
  面板盖在地图上面，**不占版面**：开合时别的磁贴、分区、线都不动。每次打开页面都是收着的。它自己的详情里也列着这几组，点了直接打开那一组的表单。
  - 新搬来的设置组如果也是这一类，功能表那一行写 `inside="settings"` 就进去了；有连线的不许收（收着时线画不出来，
    `tests/test_panorama_folder.py` 守着）。图上的说法是两个字段：`folder` 和 `parent`，页面不认识具体是哪块。
  - `layout.js` 排版和走线只看没有 `parent` 的节点（`M.nodes`），最后才算面板的位置（`M.flies`：贴着那块磁贴右边，放不下换左边，
    上下不出地图）。面板和子磁贴一次画好、藏着，`interact.js` 按「选中的是谁」切 `open`，不重画——所以开没开不用另存：
    从别处找过去的（设置窗口的跳转、待处理、`select`）选中子磁贴就露出来，数据更新重画后照样恢复。搜索不弹面板，收着它的那一块会亮。
- **「语音」也会展开**（2026-12-22）：里面是「长文转语音」和「朗读」（功能表里 `inside="tts"`），正面的「查看」各开各的页。
  和「大肥鱼设置」不同，它自己有连线和状态：选中时照样追踪连着的来源，里面的卡片跟着亮。详情里点卡片的名字是跳到那张卡片，不是打开表单。
- **哪块磁贴有「设置」按钮**：功能表（`features.py`）里那项功能的配置键，在设置表里登记了一组（`settings_table.group_for_config_key`），
  图上的节点就带 `settings: <组 id>`，页面据此出按钮；这块磁贴就不再写「去设置窗口哪一页」（`page`），测试守着两者不同时出现。
  离线快照里按钮是灰的，悬停说为什么。
- **面板跨重画存活**（`settings.js`）。改完一项，服务重新发布一次图，页面原地重画、`interact()` 整个重跑——可打开着的面板和里面
  打了一半的字不能跟着没。所以面板是整页只有一个的东西：第一次调 `settingsPanel()` 时建好、之后每次重画拿到的都是它；它的
  监听不挂在那一次画图的中止信号上（这是页面上唯一一个这样的监听），表单的监听挂在表单自己的宿主元素上，面板关掉时随元素一起扔掉。
- 关面板（按钮、点外面、Esc）时有没保存的文字：先在标题栏说一句，再关一次才丢。别的组还开着、又有没保存的字时，不切换。
- **写请求**是 `boot.js` 给的 `api.patch`：JSON、PATCH、带令牌头；浏览器自己带上 `Origin` 和 `Sec-Fetch-Site`，过的是同一套守门。
  服务的每一种回答（包括 4xx、5xx）原样交给表单，只有连不上才算失败。
- **从设置窗口跳过来**：按钮（`pet/settings_moved.py` 的 `moved_row`，以后每搬一组都用它）经设置进程 → 主进程的指令通道
  （`overlay_settings_command`，指令 `open_panorama`，`focus` 只许是 `[a-z][a-z0-9_]*` 的组名）请主进程打开配置全景。
  由 `OverlayShell` 消费、转给 `AppShell.open_config_panorama(focus)`；主进程没在跑时指令
  两分钟后作废。`PanoramaService.open(focus)` 只认设置表里有的组，把 `&settings=<组>` 接在令牌后面——同在 `#` 片段里，
  不发给服务器、不进日志，页面取走后整段从地址栏抹掉。服务起不来、退回离线快照时不带组名。
- **升级时开着的旧设置窗口**：它跑的是旧代码，里面还有搬走的那一组，一保存就把页面改的值盖回去。主进程启动 2.5 秒后发现设置窗口
  已经开着，就弹一条通知请用户关掉重开（`AppShell._warn_settings_window_from_before`，跟着「系统通知」总开关）。不替用户关：里面可能有没存的改动。

### 报告页：在浏览器里读生成出来的内容（工作简报、个人简报）

本机服务的第二类页面（2026-11-19，[ADR 0018](adr/0018-content-pages-move-to-the-browser.md)）：`/report/<名字>` 是公开的外壳
（无数据），`/api/report/<名字>` 要令牌，和 `/api/graph` 一样认 `?after=<编号>` 等更新的。
在配置全景里，对应功能磁贴正面的「查看」开它（见上面「工作知识库的三处副本」最后一段）。

- **登记**：应用构造 `PanoramaService` 时传 `reports={"work_briefing": …, "personal_briefing": …}`（`reports.py`）。provider 在**界面线程**上被调
  （它读 Qt 对象），返回固定字段的字典：`title / theme / summary / generated / usage[] / html / busy / busy_text / empty_text /
  error / action{name, report, label, hint} / actions[] / available / details[] / settings_focus`。页面（`report.js`）只按字段摆，不认识功能。
  `actions[]` 是主按钮旁边的副按钮（同一种字典，走同一个动作通道；个人简报的「在 Obsidian 打开 AI-Base」回 `opened`，页面在状态栏说一声）；
  `composer` 是顶部的输入区（个人简报的随手记，可以带图；工作简报是 null）：`{placeholder, label, hint, status, failed, action}`，
  页面 `POST` 时带 `text`，`status` 是服务说的推送进度，页面不自己编。
  `details` 是「这次是怎么生成的」那几段 `{title, html}`（服务端渲染、全部转义，见[公司侧助理](work-assistant.md)的
  「运行记录」），页面折叠着摆在全文下面、第一段默认展开；里面的 `__SETTINGS_URL__` 占位由页面换成
  `/#<令牌>&settings=<settings_focus>`（同一个服务、同一个令牌）。
- **分区、筛选、勾掉**（2026-11-20 改版）：provider 把渲染好的全文按 `<h3>` 切成 `sections[]`（`reports.split_sections`：每区
  `id / source / title / html` 和顶层条目的计数 `count / p3 / p2 / p1 / bugs / updated`；`source` 只是按标题关键词猜的来源，
  配色用）。页面：顶栏 sticky（标题 · 生成时间 · 用量 · 状态 · 「重新生成」），概要大字；≥ 980px 两栏——左栏 240px 贴着滚：
  每区一块实色磁贴（点了滚过去）、筛选片（`全部 / ★★★ / ★★ / ★ / 🐞 bug / 有更新`，多选取并集）、「隐藏已勾掉」、
  「这次是怎么生成的」锚；右栏每区一张卡（实色磁贴头 + 计数徽章 + 折叠）。窄屏单栏，磁贴变成顶部一行横滚。
  进页面后 `report.js` 给每张卡里**顶层**的每一条打 `data-p / data-bug / data-upd`（`items.classify`：开头的 ★ 类名、
  `li.bug`、行里的 `<strong>`）并插一个勾选框；勾掉只存这个浏览器的 `localStorage`（键 = 报告名 + 生成时间 + 区 + 序号，
  重新生成就是新的一套；第一次在新的上面打勾时，同一份报告以前那几套就清掉），不进肥鱼、不进配置。分类与筛选是纯函数（`items.js`），QJSEngine 里直接测；DOM 接线只在真浏览器核对。
  没有 `<h3>` 的内容（老简报、空内容）退回整段 `article`。
- **数据怎么到页面**：每份报告自己一个 `Feed`。第一次 `GET /api/report/<名字>` 时还没发布过，请求线程经 `on_gui` 让界面线程做一份
  （`publish_report(force=True)`）；之后页面带编号等更新。简报服务 `started` / `finished` 时应用调 `publish_report(name)`——
  **没人打开过页面就什么都不做**（provider 不白跑）。`report_watched(name)` = 有请求挂在那份报告上 = 用户正开着看，
  控制器据此不再为新一份冒提醒。
- **打开**：`open_report(name)` 起本机服务（不采集全景那一轮）、`publish_report(force=True)`、开 `base_url/report/<名字>#令牌`。
  报告没有离线快照：服务起不来就返回 False，调用方冒气泡。
- **Markdown → HTML 在 Python 里**（`markdown.py`）：标题、列表（可嵌套）、段落、粗体、行内代码 → `<code class="chip">`、
  `[文字](http(s)://…)` 和裸地址 → 新标签页的链接（别的协议只是几个字）；列表项开头的 ★ → `<span class="star s1|s2|s3">`，
  bug 记号开头的项 → `<li class="bug">`（它的子列表随它上底色）。这几条就是原来 Qt 窗口 `_decorate` 的上色规则。
  其余一律转义：`<script>` 只是几个字。
- **样式**：`report.css` 用 `tokens.css` 的 `--m-*`（跟「外观」里的主题：provider 给 `theme`，页面设 `data-theme`），顶部那组
  链接色 / 小标签 / bug 底色 / 星色（Qt 简报窗口 2026-11-21 删了之后只剩这一份）。没有圆角。页面上不放明暗切换（偏好只在一处改）。
- **「重新生成」**：`POST /api/actions/generate_report {report}` → `generate_briefing`（按报告名分发）→ `started / busy / failed / unavailable`。
  个人简报页输入区的「记下」：`POST /api/actions/add_capture {report, text, images?}` → `add_capture` → `saved / empty / failed` + 一句推送状态
  （空的页面不发；没接个人助理 503 `unavailable`；报告名不对 400）；「在 Obsidian 打开 AI-Base」：`POST /api/actions/open_obsidian {report}` → `opened`。
  回 `started` 页面不动按钮，等 `started` 信号带来的重画把它变灰、`finished` 再放开。
- **隐私**：内容不进全景图、不落快照、不进日志（服务只记请求行）；只经带令牌的接口给 `127.0.0.1` 上的浏览器。
- 两张页共用 `client.js`（取令牌、`api` / `api.patch` / `api.post`）；`items.js` 是报告页的纯函数；`report.js` 是会自己跑起来的入口，**不在 `MODULES` 里**
  （不能拼进全景的离线快照）。

### 笔记页：看、记、处理工作笔记；Slack 关注的状态与存档（2026-11-20，M4b 第三、四项）

报告类页面的第二种外壳。登记方式和报告页一样（`reports={"work_notes": notes.work_notes(…)}`），不同的只是 provider 函数带属性
`page = "notes"`：服务记在 `_report_pages` 里，`GET /report/work_notes` 发 `notes.html`（`render.report_shell("notes")`），数据里的
`strings` 换成 `render.NOTES_KEYS` 那套。Feed / `publish_report` / `report_watched` / `open_report` 原样复用；`open_report(name, note=)`
把要选中的那条放进片段（`#<令牌>&note=<名字>`，`client.takeToken` 把令牌后面的段原样交给页面）。

- **provider 给什么**（`notes.py` 模块说明有全表）：`notes[]` 每条的字段、`counts`、`repo{ready, dir, status}`、`composer`（有没有输入框）、
  `watch`（Slack 页的检查状态条，笔记页是 null）、`action` / `actions`。顺序在 Python 里排好：未完成的在前（有提醒的按提醒时间，没提醒的
  按记下时间倒序），已完成的在后。要点 `details_html` 由 `markdown.render` 渲染；原文 `original_html` 只转义 + 裸链接变链接
  （`markdown.linkify`），**不当 Markdown 解析**。
- **页面**（`notes.html / notes.css / notes.js`，纯函数在 `notelist.js`）：顶栏 sticky（标题 · 待办 / 有提醒 / 已完成 计数片 · 状态 · 仓库
  状态 + 「再推一次」· 打开文件夹 · 设置）；下面是输入区（多行框 + 「记下」，Ctrl+Enter）；≥ 980px 两栏——左 380px 列表（筛选片
  `全部 / 待办 / 有提醒 / 总结中 / 已完成` 带计数、> 5 条有搜索框、每条左边 4px 类型色条 slack / jira / confluence / link / text），右详情卡
  （类型色磁贴头 + 标题 + 状态徽章、元信息、摘要大字 + 要点、原文、用量小片、动作区：完成为主按钮，打开链接 / Obsidian / 重新总结 /
  稍后 1 小时 · 3 小时 · 明天 9:00 / 删除）。选中的那条记 `sessionStorage`（刷新不丢）。
- **动作**：`POST /api/actions/note {report, op, name, text?, minutes?}` → `note_action` 在界面线程上调服务，回 `{state}`；删除前的
  确认在页面（`confirm()`，同「修复」）。页面拿到回答只在状态栏说一句，**不自己改列表**：服务发 `changed / summarized / synced`，
  应用 `publish_report("work_notes")`，页面等到新数据再重画（选中、筛选、搜索保持）。
- **Qt 侧**：`WorkNotesController(open_report=)`——提醒气泡的「查看」、菜单「工作笔记」都开浏览器到那一条；本机服务起不来时
  冒一句「笔记页打不开」（Qt 的「笔记」页 2026-11-21 随简报窗口一起删了）。
- **Slack 关注页**（`/report/slack_watch`）是同一张页：`composer: false`，顶上多一条**检查状态条**（`watch`：上次检查几点、多久前、
  发现几条、概要、下一次约几点 = 上次 + 间隔、失败原因、忙不忙）和「现在检查」（走报告页的 `generate_report` 动作，分发表里
  `slack_watch → SlackWatchService.check_now`）；下面是存档（仓库 `slack/` 里的笔记，`note` 动作同一个处理器，报告名区分服务）。
  没有 WSL → 整页只说一句；有 WSL 但工作笔记关着 → 只有状态条，列表空、说明写着存档要开工作笔记。检查开始 / 结束、存档变了都
  `publish_report("slack_watch")`。Qt 的 Slack 关注独立窗口 2026-11-21 删了，开不了页只冒一句气泡。
- 隐私同报告页：内容只经带令牌的接口给本机浏览器，不进全景图、不落快照、不进日志。

### 文件查看（只读）

图上能打开看的东西带一个「查看」按钮：`CLAUDE.md`、项目记忆、`settings.json`、大肥鱼这几块磁贴上，和存储磁贴清单里
能看的那些项旁边。
点了之后页面向本机服务要清单（`GET /api/files?store=<存储>`）再要文件（`GET /api/file?store=<存储>&path=<相对路径>`），
在盖住页面的一张面板里按纯文本显示。

- **能读什么由 `files.py` 一处把关，页面说了不算。** 一条路径过四关才会被打开：存储在 `VIEWABLE` 名单里、种类不是
  登录凭据或密钥、根读得到；路径是规矩的相对路径（没有 `..`、反斜杠、盘符、绝对路径、空段）；按存储表的模式它**正好属于
  这一项**（同一个项目目录下的会话原文不属于「项目记忆」）；路径上**不经过任何符号链接或目录联接**，是普通文件——
  解开链接后的真实位置必须正好是「根 + 这条路径」。只查「还在根里面」不够：根里面的一个链接能让一条看着属于
  「项目记忆」的路径，真身落在登录凭据上。
- **WSL 一侧的文件经 `wsl.exe` 读**（`claude_settings_wsl`、`claude_md_wsl`、`claude_memory_wsl`、`claude_skills_wsl`）。
  前三关照旧在这边过，过不了的根本不会起进程；第四关只有在 WSL 里面才守得了，由 `wsl_file_agent` 守。请求（含路径）写成
  喂进去的源码里的一个字符串字面量，不经过 `wsl.exe` 的命令行，空格、引号、中文都不用转义；回答只用 ASCII。
  那边没回话（没装 WSL、超时、回的不是 JSON）是 `unavailable` → 503。一次列或读大约 0.1 秒（发行版醒着时）。
  哪一关没过都只回短代码（`not_viewable` / `bad_path` / `not_found`），不带内容、不说原因。
- **名单里的文件原样给，不脱敏**（2026-11-16 定的：能打开这个页面的只有本人，设置文件、JSON 文件直接看原文）。
  所以这道门守的是**范围**不是内容：名单外的、根目录外的，一个字也拿不到；名单里的，里面有密钥也照给。
- **名单**（`files.VIEWABLE`）：设置（肥鱼的 `config.json` 和分身的、Claude Code 的 `settings.json` 等、`~/.claude.json`）、
  人和 AI 写的文字（`CLAUDE.md`、项目记忆、技能 / 子代理 / 命令、蒸馏条目和提案、聊天记录、待办、消息记录）、
  JSON 簿记（对话列表、配置备份的簿记、蒸馏和各功能的簿记）。
- **永远不给看的**：登录凭据（`.credentials.json`）和钥匙串。`viewable()` 按种类再拦一次，名单里写了也没用——
  看它们的原文没有用处，截图或投屏时却会泄漏。**现在没放进名单的**：图片 / 音效 / 语音缓存（不是文字）、会话原文、日志、
  缓存（量大，要看再加）。家目录不会被走一遍：那个根下只认存储表里写了确切名字的 `.claude.json`。
- 不是文字的文件（开头 8 KB 里有 NUL 字节）不给内容，只说「不是文本文件」。技能目录里夹着图片时会遇到。
- **图只在真有东西可看的地方给按钮**：存储在名单里，并且存储探针刚才数到这台机器上有它的文件（`sources._can_view`）。
  WSL 一侧同理，但要那边的探针数过存储（结果里有 `storage`）才给。
- **文件内容永远当文本**：`viewer.js` 把每一行转义后放进页面，不当标记解析。记忆文件里写了 `<script>` 也只是几个字。
- **受管块**由服务标出行号（`marks`，标记串和 `claude_home_probe.BLOCK_RE` 同源），页面给这几行加底色并说明「手改会被覆盖」。
- 一个文件最多给 512 KB（超了截断并说明），一项最多列 500 个文件。清单里的短名字是模式里通配符对上的那几段加文件名
  （`<项目> / MEMORY.md`），完整路径在悬停提示里。
- **离线快照里按钮是灰的**：没有服务可问。文件内容不进快照、不进 `/api/graph`、不进日志（服务只在调试级别记请求行）。
  不脱敏只发生在这一条路上；图上和快照里的密钥仍然只留「有没有 + 末 4 位」（见下一节）。
- 面板开着的时候数据换了、页面原地重画：面板留着，监听跟着新的那一套重新挂上。

### 只读、秘密、隐私

- **只读**：探针不写任何文件，`Config` 只加载。
- **秘密不落盘**：API key 和 GitHub token 只留「有没有 + 末 4 位」，不超过 12 个字符的连末位也不留（露 4 位就是露了三分之一）；
  凭据文件只看在不在、不读内容；仓库远端地址去掉内嵌凭据。
- **页面不联网**：没有外部脚本、样式、字体；从肥鱼点开的页面只和本机服务说话（内容策略只许同源），
  离线快照是单个 HTML。快照里嵌的数据把 `</` 转义，防 `</script>` 截断页面。
- **不要令牌就能拿到的东西里没有数据**：外壳和静态文件只有结构、代码和界面文字；采到的一切只在 `/api/graph` 里，
  文件内容只在 `/api/file` 里，都要令牌。
- 页面是自用的，**不脱敏**：里面有账号邮箱、组织名、机器名、connector 名，以及两边每条记忆的名字和说明（公司侧的也在）。生成的 `%APPDATA%/big-fat-fish/panorama/panorama.html`
  不要提交或贴出去；测试样例（`tests/panorama_samples.py`）必须全是虚构的事实。

### 两段采集（`PanoramaService.open()`）

- 第一段只采 Windows 一侧（约 0.16 s）就发布、开浏览器；第二段去 WSL 探测（约 6.7 s，几乎全是 `claude mcp list`
  逐个体检 connector）后再发布一次。等全部采完再开，用户点完要干等 7 秒。
- **发布 = 两件事**（`_publish`，在后台线程上）：先写离线快照，再把 `/api/graph` 的正文整个换成新的，`revision` 加一。
  本机服务的线程只读这一个引用，从不原地改。
- **浏览器打开的是本机服务的网址**（`_page_target`，在 GUI 线程上，第一次点才创建并启动服务）；服务起不来
  （端口绑不上之类）就退回打开快照文件。网址里 `#` 后面是令牌，日志里只记 `#` 之前的部分。
- **页面等新数据是「挂一个请求」，不是隔几秒问一次**：拿到第一份之后，`boot.js` 带着它的 `revision` 请求
  `/api/graph?after=<revision>`。服务端（`Feed.wait_newer`）把请求挂住，发布的那一刻就回（实测 0.7 毫秒内）；
  挂满 25 秒还没有新的就回 204，页面隔 1 秒再来。拿到新数据后页面**原地重画**，保留选中的节点、线路筛选和搜索词，
  磁贴不重放入场动画。所以第二段探完、或者页面开着时再点一次「配置全景」，开着的那个标签页会自己换成新的。
- **标签页藏起来时不挂请求**，回到前台才接着等（期间发布过的新数据会立刻拿到）。「有没有页面挂着」= 用户正看着那一页
  （`report_watched` 靠它决定还冒不冒提醒）。服务不靠它判断空闲——服务不空闲自停（ADR 0022）。
- **断了自己重连**（`client.js` 的 `follow`，几张页和右栏里的时间轴共用）：连不上（肥鱼退出、重启中）或服务回 5xx，页面顶上亮出「正在重连」，
  图和选中状态留着，每 3 秒**不带编号**重新要一份——肥鱼重启后编号从头数，带着旧编号会一直等不到；要到了横幅收起、原地重画。
  藏着的标签页不重试，回到前台再试。服务回 4xx（令牌对不上、页面不认识了）才是真断了：横幅换成「接不上了」，按钮灰掉，不再敲门。
- 发布台还认「页面手里的编号比我大」：那是重启之前的编号，马上把现在这份给它（`Feed.wait_newer` 认的是「不是这一份」）。
- 重连上来时发布台是空的（刚重启、还没采过）：`/api/graph` 让服务**安静地采一轮**（`collect_quietly`，经界面线程起，不开浏览器），
  等到第一段发布就回给页面；报告页本来就是「来要的时候现做一份」。
- 报告页带着编号来、这份报告却一次都没做过（`PanoramaService.report`）：也现做一份。重启时藏在后台的页面没有请求断过，
  不会走上面「不带编号重新要」那条；没人开过的报告又不会自己做，光等就是一直 204、页面停在重启前的内容（2026-12-28 会话看板）。
- 令牌从地址栏抹掉后存在 `sessionStorage` 里，所以手动刷新也还拿得到数据。
- `aboutToQuit` 时先 `Feed.close()`：挂着的请求立刻以 204 放回去，服务才停得干净；页面随后那次请求失败，亮出「正在重连」。
- 离线快照自己的等待方式没变：`meta.pending` 为真时每 3 秒重读文件，次数记在 `location.hash`；`render.write`
  先写临时文件（名字带进程号）再替换，浏览器读不到半个文件。
- 同一次运行里再次打开：WSL 一侧先用上一轮结果垫着（`facts["refreshing"]`，也算 `pending`），新的探完再换上。
  垫底结果只在内存里（`_last_wsl`），且必须来自一轮完整跑完的结果——被作废的那一轮不留。
- **不卡界面、线程不碰活的 `Config`**：GUI 线程只做三件事——`deepcopy` 一份配置、起 daemon 线程、收 `_stage` 信号后开浏览器。
- **不点就不跑**：没有定时器、新设置项；从没用过配置全景时，服务对象第一次点时才创建，`pet.panorama` 包也是那时才 import。
  用过之后（数据目录里有 `panorama-session.json`）肥鱼启动 5 秒后 `resume()` 起本机服务，不采集、不开浏览器（约 60 毫秒，ADR 0022）。
- 忙时再点只把现有页面再打开一次。`aboutToQuit` → `stop()` 让 `_generation` 前进并停掉本机服务：在跑的那一轮照常
  写完文件，但不再开浏览器、不报完成。（这里每次 `open()` 也递增 `_generation`，因为有 `_busy` 保证同时只有一轮；和会话记忆蒸馏那种多任务交叠的服务不同。）

### 本机回环服务（`server.py`）

页面今后经它读写肥鱼。「只听本机」不是边界：浏览器里任何网页都能往回环地址发请求，而页面能改的东西里有会交给
带工具的 AI 执行的提示词。所以每个请求按固定顺序过一串检查，任何一步不过就拒，**被拒的响应也带全套加固头**：

| 顺序 | 检查 | 不过时 | 挡的是什么 |
|---|---|---|---|
| 1 | Host 正好是 `127.0.0.1:<端口>`（`localhost:<端口>` 也不行） | 421 | DNS 重绑定 |
| 2 | 方法在 `METHODS` 里；路径整条匹配路由表里的一个模板 | 405 / 404 / 400 | 预检（`OPTIONS` 一律 405）、路径穿越 |
| 3 | 带了 Origin 就必须是自己；写请求必须带 Origin | 403 | 跨站请求 |
| 4 | 浏览器标了 `Sec-Fetch-Site`：接口只认 `same-origin`，静态外壳还认 `none` | 403 | 别的站嵌入、别的站发起的调用 |
| 5 | 非公开路由要自定义请求头 `X-Panorama-Token`（常数时间比较）；放在查询串里不算 | 401 | 没拿到令牌的一切调用方 |
| 6 | 写请求：`Content-Type` 是 JSON、有 `Content-Length`、不超过 17 MiB | 415 / 411 / 413 | 跨站表单提交、超大正文 |

- **只绑 `127.0.0.1`**；Windows 上设 `SO_EXCLUSIVEADDRUSE`，别的进程不能再绑同一个端口顶替。
- **端口和令牌记在 `panorama-session.json`**（`server.load_session` / `save_session`，先写临时文件再替换），下次启动用回同一对：
  肥鱼重启后开着的标签页拿着手里的令牌就能重连。上次的端口被占了就换一个空的，令牌照旧；文件坏了、内容不像样（端口不在
  1024–65535、令牌不是 32–128 位的 urlsafe 字符）就换新的一对。网页读不到磁盘，所以记在那里不放宽任何一道门（ADR 0022）。
  不给 `session` 时（测试、命令行）每次随机端口、新令牌（`secrets.token_urlsafe(32)`）。
- **浏览器不肯打开的端口从不使用**（`server.BLOCKED_PORTS`，Chromium 受限端口表里 1023 以上的 17 个）：用了的话 Chrome、Edge、
  Qt WebEngine 里每张页都只剩 `ERR_UNSAFE_PORT`，服务端什么都收不到、日志里也看不出来。Windows 的动态端口段可以从 1024 起
  （`netsh int ipv4 show dynamicport tcp`），系统随机分端口时就会分到它们：分到了占住不放、再要一个（`_bind_free`）；会话文件里
  记着的是这种端口就扔掉端口、令牌照旧。Chromium 往表里加号时这里要跟着加。
- 令牌放在页面网址的 `#` 片段里交给页面（`page_url()`）：片段不发给服务器、不进 Referer。页面读到后应立刻从地址栏抹掉，之后只放在请求头里。
- **拒掉的请求也要把正文读完**（`_RequestHandler._discard_unread`）：守门在读正文之前就拒绝，带着没读的数据关连接，对端
  收到的是连接重置，状态码和原因一起丢（Windows 上是 `ConnectionAbortedError`，页面上表现成断线而不是「令牌不对」「太大」）。
  所以回完答复先关写端，再读走丢掉，最多 `DRAIN_LIMIT`（正文上限的两倍）、最久 `REQUEST_TIMEOUT`。比这还大的仍可能收到重置。
- **「来自本机」不能当豁免**：服务只绑回环，所有请求本来就来自本机，包括浏览器里任何网页发的；按来源 IP 放行等于拆掉全部守门。
- **不发任何 `Access-Control-*` 头**；响应带只许同源的内容策略（因此页面不能有内联脚本；放开的只有三处：内联 `style`
  属性，页面脚本靠它给磁贴定位；`data:` 图片，随手记粘贴的截图缩略图；`blob:` 音频，朗读的 mp3 带令牌取回来再交给
  `<audio>`——三者都执行不了代码，外部资源又被挡着，带不走数据。`tests/test_panorama_server.py` 钉着整条策略）、
  `Cross-Origin-Resource-Policy: same-origin`（别的源连 no-cors 的不透明响应也拿不到）、`no-store`、`nosniff`、禁止被嵌入。
- **二进制响应只有一种**：`GET /api/audio/<标识>`（`audio/mpeg`，朗读的 mp3）。和别的数据接口同一串检查、同样要令牌头；
  标识在 `ReadingService` 的表里查（界面线程上一次字典查找），文件在请求线程上整个读进来，最多 64 MiB，没有 Range。
  `<audio src>` 带不了令牌头，所以页面是 `fetch` → blob（见[长材料朗读](reading.md)）；**不要为了流式播放把令牌放进网址或 cookie**。
- **路由表不映射文件系统**：路径只按登记的模板整条匹配；路径参数是一段、不含 `/ % \`、不以点开头。
  公开路由（`Router.static`）只放不含用户数据的外壳、脚本、样式，数据一律走要令牌的接口。
- **不空闲自停**，跟着肥鱼起停（2026-11-27 之前是 15 分钟没请求就停，标签页放久了就断，见 ADR 0022）。
- **`stop()` 不等轮询**：服务线程睡在「等下一个连接」里（`POLL_SECONDS` = 2 秒醒一次看停止标志），`stop()` 敲一下门把它叫醒。
  退出应用时它在 GUI 线程上。
- **处理函数的异常不外泄**：页面只拿到 `{"error": "internal_error"}`，细节进日志。日志只记请求行和状态码，不记请求头。

### 入口与体检结论

- 右键菜单动作 `config_panorama`（`pet/context_menus/registry.py`，默认布局 `modern-default-v1.json` 第一组「页」，和四张内容页一起，2026-11-21）；宿主有
  `on_open_config_panorama` 才显示，接到 `AppShell.open_config_panorama`。用户已保存的菜单布局会自动并入新动作。
- 岛的连接面板按钮（`pet/island_connections_ui.py` 的 `panorama_btn`）：单独一行（英文下并排会把面板撑宽），点了先收起面板。
- 设置窗口里已经搬走的那一组原处的按钮：打开配置全景并直接翻到那一组（见「改设置：页面上的入口」）。
- 「使用中的模型服务」那条线通不通，取[灵动岛](island.md)上 API 体检器**最近一次**的结论（`AppShell._panorama_health`），
  不是点击那一刻现查；没开岛或走命令行入口时是 `unknown`。体检器改口时（换了使用中的服务、Key 失效）`PanoramaService.health_changed`
  把新结论换到图上，不重新探测；采集正在路上也一样，每次发布都用最新的那个结论（2026-12-23）。

### 测试

- `tests/test_panorama_page.py` 用 Qt 自带的 JS 引擎（`QJSEngine`）加一个极简假 DOM **真跑页面脚本**：每个节点一块磁贴、
  每条线一条路径、坐标没有 NaN、磁贴不出界不重叠，四种 WSL 状态各跑一遍。脚本里写坏一处正则整页就是空白，靠它拦。
  页面脚本用到新的 DOM / BOM 接口时要给假 DOM 补上。`boot.js` 也在这里跑：假 `fetch` 同步返回、假定时器由测试触发，
  所以 `boot.js` 只用 `.then`，不用 `async` / `await`。同一个文件里还有一条用例让 JS 引擎按真正的模块规则加载 `app.js`
  （`importModule`），并要求它和拼出来的脚本画出同一张图：哪个模块导入了别人没导出的名字，或者两条交付路径分了叉，都在这里红。
  重画也在这里测：按页面的顺序 `capture → dispose → start(新, kept)` 跑两张图，看选中的节点带过去了、不存在了就放下、
  监听摘掉又挂上同样多（只差设置面板那一个整页的监听）。
- `tests/test_panorama_motion.py` 跑动效闸门（假时钟 + 假闹钟：放多久、谁能叫醒它、停了以后有没有定时器、「关」记不记得住），
  两张页面有没有在该叫醒的时候叫醒它，以及样式表里每个无限循环的动画是不是都被 `body.calm` 管住——
  **往 `app.css` / `sessions.css` 加一个循环的动画，这里会要求它停得下来**。闸门的闹钟在假 DOM 里单放一处（`_calm`），
  别的测试数定时器时不用管它。
- `tests/test_panorama_form.py` 跑表单本身；`tests/test_panorama_settings_panel.py` 跑入口：哪块磁贴有按钮、离线快照里是灰的、
  面板和没保存的字跨重画还在、关面板的提醒、网址里带组名就直接翻过去、`api.patch` 的请求长什么样、4xx 原样交给表单。
- `tests/test_panorama_feed.py`、`test_panorama_routes.py` 测「等新数据」：用线程加 `join` 断言结果，不赌先后——
  先发布再等、先等再发布，等的人拿到的都该是同一份。
- `tests/test_panorama_render.py` 守两条：离线快照不向任何地方要东西；外壳和静态文件里没有采到的数据、没有内联脚本。
- 页面文字全部来自 `pet/locale/*.json` 的 `panorama.*`（存储的名字和说明在 `stores.*`）；两种语言 × 四种 WSL 状态下
  建出来的图不许有缺的文字。
- `tests/test_panorama_files.py`：读临时目录里的真文件，接口那一半走真实的本机服务。拒绝矩阵是重点——名单外的存储、
  十几种不规矩的路径、属于别的存储的路径、指到根外面的链接和目录联接，各自回什么代码；密钥字样不许出现在任何回答里。
  这里**不查内容里有没有密钥**（原样给是定下的做法），查的是范围。**往 `VIEWABLE` 加一项，先在这里补它不该读到的邻居。** 查看面板在 `tests/test_panorama_page.py` 里单独跑
  （假的「向服务要东西」同步返回）：问了哪两个网址、内容被转义、受管块的行带标记、读不到时说什么。
- `tests/test_panorama_storage.py`：探针读临时目录里的真文件（归类、不认得的只报名字、封顶、缺目录）；图那一半喂虚构事实
  （三块磁贴怎么分、每一项恰好列一次、配置备份五种状态各自的磁贴和线、没登记的文件、WSL 一侧没核对时怎么画）。
- `tests/test_panorama_reading.py`：朗读页的数据、复习卡上的「朗读」、动作，以及 `GET /api/audio/<标识>` 走真实的本机服务
  （要令牌、不认网址里的令牌、没发过的和像路径的标识一律拿不到、太大回 413）。页面脚本在 `tests/test_panorama_reading_page.py`
  和 `tests/test_panorama_review_page.py` 里跑：假环境里补了 `URL.createObjectURL` / `revokeObjectURL`、`<audio>` 的 `play` / `pause`、
  `confirm()` 和回 `blob()` 的假 `fetch`，看播放器拿到的是不是取回来的那段字节、blob 网址有没有还。**合成一律是假函数，测试不调 MiniMax、不读钥匙串。**
- `tests/test_panorama_server.py` 用真实的回环套接字测服务：`http.client` 能随意改 Host / Origin，正好冒充浏览器里的坏页面。
  上表每一行至少一条用例；会话文件（同端口同令牌、端口被占换端口、坏文件换新）各有一条。往路由表加接口不用重测守门，
  但**改 `_check` 的顺序或条件必须先改这里的拒绝矩阵**。

## 设计取舍

- **设置的版本用值的指纹，不用计数器**：不用落盘，两个进程算出来一样，别的组变了不影响这一组。代价是它挡的是
  「值不一样」，不是「有人动过」——动过又改回去的不算过期。
- **写接口比读配置严**：读的时候不合法的值换成默认值，写的时候同样的值直接拒。两套口径是有意的。
- **界面线程没空就拒，不排队等很久**：一次落盘是毫秒级的，等 10 秒还等不到说明界面卡住了，这时候再悄悄补写更糟。
- **起本机服务，而不是只写文件**（推翻了第一期的取舍，见 [ADR 0014](adr/0014-panorama-becomes-the-console.md)）：
  `file://` 页面不能回传，改不了任何东西。代价是多一个只在用的时候开着的回环端口，和上面那一串守门检查。
- **一份页面代码、两种交付**：离线快照把外壳、样式、脚本和数据内联成一个文件，本机服务把它们分开发。
  不维护两套页面；`boot.js` 靠有没有嵌入的数据分辨自己在哪一种里。
- **用挂起的普通请求等新数据，而不是 `EventSource` 或 WebSocket**：令牌在自定义请求头里，`EventSource` 带不了请求头
  （放进网址就进了日志和历史记录）；WebSocket 要自己实现握手和帧，标准库没有。挂起的 `fetch` 两样都不需要，
  守门检查也原样适用。代价是每个看得见的页面占一条处理线程（挂着时不占 CPU）。
- **重画是整张图重新生成，而不是比对后只改变化的部分**：图小（几十块磁贴），
  换来不需要一套差异算法；要保留的只有「用户正看着什么」这三样。
- **藏起来的标签页不等新数据**：「有页面挂着」要等于「用户正看着」，提醒才知道该不该冒。代价是回到标签页时要多等一个来回。
- **断了重连而不是宣布死亡**：之前连不上就亮红条、不再敲门，因为服务一停令牌就作废了，重连也没用。端口和令牌跨重启保留之后，
  重连能接上，所以只有 4xx 才算真断（ADR 0022）。
- 垫底结果不落盘：肥鱼重启后第一次打开，WSL 一侧显示「正在探测…」。
- 自动走线**不做交叉最小化**，节点明显变多后局部可能变乱。
- **存储按「硬盘没了会怎样」分块，而不是一项一块、也不是按种类分**：这张图要回答的是「哪些东西丢了就没了」，
  按这个分，一眼看得到琥珀色的那块有多大。代价是想找某一项要点开磁贴或用搜索（搜索会搜到清单里每一项的说明）。
- **记忆的重复只按字面判，不叫模型**：便宜、每次打开都能算、不会把两条不相干的记忆说成重复。代价是漏判；
  真要语义去重，是蒸馏那边的事，不是打开一张图时该花的钱。
- **记忆的名字和说明直接放进图里**，没有做成点开再向服务要：面板要一次看全两台机器才能比对。代价是页面数据变大
  （本机实测 41 KB → 129 KB），离线快照里也多了这些内容。
- **WSL 一侧数存储，靠把三个文件的源码拼成一份喂过去**，而不是让那边只报文件清单、这边来归类：那边可能有几万个文件，
  清单要过管道，归类结果只有几十个数。代价是三个文件得守「只用标准库、顶层名字不相撞」这两条，由测试守着。
- **读 WSL 里的文件每次起一个 `wsl.exe`**，没有做常驻的代理：点「查看」是偶尔的事，0.1 秒可以接受，常驻进程要管生命周期。
- 菜单项放根菜单而不是子菜单：一次右键就点得到，代价是根菜单又长一项（「工具与帮助」子菜单 2026-11-18 已删，ADR 0017；2026-11-21 起和
  四张内容页排在第一组）。旧版菜单模板（`pet/context_menus/legacy.py`）有意没加它（四张内容页旧版有）。
- **Google 那一家（来源 `google_tools`）**：Antigravity CLI 的探针 `claude_home_probe.antigravity_cli` 在同一份家目录探针里，
  所以 Windows 和 WSL 两侧用的是同一段代码，哪边装了哪边就有磁贴。账号从 `agy` 自己的运行日志里认，不读登录文件：登录文件在 = 通，
  只有日志提过账号 = 探测不到（可能退出了，也可能登录在系统钥匙串里），都没有 = 断开并进待处理。
  `~/.gemini/google_accounts.json` 是旧的 Gemini CLI 的，不拿来当 Antigravity 的账号。
- **Antigravity 桌面版**（`probes.antigravity_desktop`）：邮箱是它界面设置里的上次登录名；登没登录看语言服务日志末尾 2 MB 里，
  「没登录」的报错和登录后才有的 `loadCodeAssist` 请求谁在最后。登录着且知道是谁 = 通，没登录 = 断开并进待处理，别的 = 探测不到。
- **Gemini 桌面版的账号靠对 ID 认**（`probes.gemini_desktop`）：它自己的明文文件里没有邮箱，只有账号数字 ID（`flags/<ID>.json`）。
  拿 ID 去 Chrome 的 profile 列表里对邮箱，只带出对得上的。登录位说「至少 n 个」、认出来的不够 n 个，就还是「探测不到」并写明差几个。
  不说哪个正在用：实测加第二个账号之后 `active_account.json` 没跟着变。会话存储（Cookie、Local Storage）是凭据，不读。
- 个人账号的 connector 只能画成「探测不到」：它们挂在 claude.ai 账号上，磁盘上只有「连过哪些」，Windows 上
  `claude mcp list` 返回空。如实画成灰点线并写进待处理，不猜。

## 外部格式依赖

「在 VS Code 打开」靠 VS Code 的链接格式（`interact.js` 里拼）：

- Windows 上的路径：`vscode://file/<路径>`。文件和目录都行，VS Code 自己去看它是哪一种。
- WSL 里的路径：`vscode://vscode-remote/wsl+<发行版>/<路径>`，在连着 WSL 的窗口里打开（要装 WSL 扩展）。
  **VS Code 对远程路径分不出文件和目录，默认当文件夹开；结尾带 `:行号` 才当文件。** 所以文件的链接拼成 `…/CLAUDE.md:1`，
  目录（来源里带 `dir`，由 `sources._src(folder=True)` 标）不带。发行版名字没探到时不给链接，只留「复制路径」。
- 两种链接结尾都带 `?windowId=_blank`：VS Code 看到它就**开一个新窗口**，否则文件会开进最近用的那个窗口，
  和手头的项目混在一起。VS Code 打开之前会把这个参数摘掉，不会变成路径的一部分。
- 依据是 VS Code 源码 `src/vs/code/electron-main/app.ts` 里处理协议链接的那两个函数（`handleProtocolUrl`、
  `getWindowOpenableFromProtocolUrl`）；VS Code 改了这些规则就要跟着改。

Antigravity CLI / Antigravity 桌面版 / Gemini 桌面版升级后先核对这些（2026-12-02 按 `agy` 1.5.22、Antigravity 2.37.0、Gemini 1.21.1 实测）：
- 两侧：`~/.gemini/config/config.json` 的 `userSettings.permissionPreset` / `autoExecutionPolicy` / `nonWorkspaceFileAccessPolicy` /
  `enableTerminalSandbox` 和 `plugins.<名字>.enabled`；`config/mcp_config.json` 的 `mcpServers`（实测是空文件）；`config/projects/*.json`（只数）；
  `antigravity/` 和 `antigravity-cli/` 下的 `conversations/`、`brain/`（只数）；`antigravity-cli/settings.json` 的 `trustedWorkspaces`（只数）。
  `~/.gemini/GEMINI.md` 是按 Gemini 系工具的惯例找的，这台机器上没有这个文件，没实测过 Antigravity 读不读它。
- 插件（2026-12-20 按 `agy` 1.6.1 在 WSL 里实测，和 `agy plugin list --json` 对过是同一批）：`~/.gemini/config/plugins/<名字>/` 一个插件一个目录；
  清单是 `plugin.json`（`displayName`、`version`），从别家搬来的在 `.antigravity-plugin/plugin.json`；`skills/<名字>/` 一个技能一个目录（只数）；
  `auth.json` 的 `providers.<服务商>`：`type`、`domains`、`oauth2.scopes`（别的键不读）。来源是 `config.json` 的
  `plugins.<名字>.installedFrom.marketplace`，搬来的看 `config/import_manifest.json` 的 `imports[].source`；停用是 `plugins.<名字>.enabled == false`。
  登录记录在 `~/.config/antigravity/plugin-secrets.json`（日志里叫 file-based secret storage）：条目名 `<用户>/oauth2:<编号>@<n>`（值是令牌字典，不读）、
  `…@<n>_IDENTITY`（值是登录的账号）。Windows 上在凭据管理器里，见上面「登录状态看磁盘记录或系统钥匙串」；哪处都找不到就是「探测不到」。

- `~/.gemini/antigravity-cli/log/cli-<年月日>_<时分秒>.log` 里的 `applyAuthResult: email=…, authMethod=…`（首次登录和之后的静默登录都写）；
  `~/.gemini/bin/agy.version.json` 的 `version`；`~/.gemini/antigravity-cli/antigravity-oauth-token`（只看在不在）。
- Windows：`%LOCALAPPDATA%/Google/Gemini/app-<版本>/`（取最大的版本号）；`%APPDATA%/gemini/settings.json` 的 `lastAccountUrl`（`…/u/<n>/app`，n 从 0 数）；
  同目录 `flags/<账号数字 ID>.json`（只看文件名）；Chrome 的 `%LOCALAPPDATA%/Google/Chrome/User Data/Local State` 里 `profile.info_cache` 的 `gaia_id`、`user_name`。
- Windows：`%LOCALAPPDATA%/Programs/antigravity/Antigravity.exe`（在不在）；`%APPDATA%/Antigravity/app_storage.json` 的 `agy.onboarding.lastLoginUsername`；
  `logs/main.log` 的 `Starting app (v…)`；`logs/language_server.log` 的 `You are not logged into Antigravity` 和 `v1internal:loadCodeAssist`。

Claude Code 升级后先核对 `claude_home_probe.py` 读的这些：

- `~/.claude/settings.json`：`hooks`（事件 → 组 → `hooks` 列表，逐条命令计数，含 `big-fat-fish` 字样的算肥鱼的）、`model`、
  `effortLevel`、`permissions.allow`、`enabledPlugins`。
- `~/.claude.json`：`oauthAccount.emailAddress` / `organizationName`、`mcpServers`、`claudeAiMcpEverConnected`。
- `~/.claude/plugins/installed_plugins.json` 的 `plugins`；`~/.claude/.credentials.json`（只看在不在）。
- `~/.claude/projects/<目录名>/`：目录名 = 项目绝对路径里非字母数字的字符全换成 `-`；里面每个 `*.jsonl` 是一次会话，
  开头几行带 `"cwd"`。`~/.claude.json` 的 `projects.<路径>` 下有 `lastCost`、`lastDuration`（毫秒）、`lastLinesAdded`、
  `lastLinesRemoved`。
- `claude mcp list` 的输出行 `名字: 地址或命令 - 状态`：按首个 `: ` 和末个 ` - ` 切（命令里可以有空格）；状态含 `Connected` = 通，
  含 `authentication` = 待授权，其余 = 坏。中间那一段以 `http://` / `https://` 开头算远程服务，否则算本地命令。
- `~/.claude.json` 的 `mcpServers` 和 `projects.<路径>.mcpServers`：每个服务器的 `type`、`url` 或 `command` + `args`、`env`、`headers`。
- `CLAUDE.md` 受管块的起止标记与 `<!-- 更新：… -->`（由[会话记忆蒸馏](memory-distill.md)写入）。

## 排障

| 症状 | 原因 / 先查什么 |
|---|---|
| 页面整个空白 | 页面脚本有语法错误（跑 `tests/test_panorama_page.py`）；或者有内联脚本 / `on*` 属性被内容策略挡了（看浏览器控制台） |
| 从肥鱼点开是空白、离线快照却正常 | 某个模块没在 `render.MODULES` 里登记（服务发不出去，浏览器控制台有 404），或 import 的名字对不上 |
| 生成页面时报 `uses an import/export form the bundler does not handle` | 模块里用了拼不了的写法（默认导出、改名、`import *`、跨行）；改回整行具名导入 |
| 磁贴全挤在左上角 | 内联 `style` 属性被挡了：内容策略里的 `style-src-attr 'unsafe-inline'` 被改掉了 |
| 随手记粘贴的截图是破图 | `data:` 图片被挡了：内容策略里的 `img-src 'self' data:` 被改掉了 |
| 复习卡 / 朗读页上有播放器却没声音，控制台说拒绝加载 `blob:` 媒体 | `blob:` 音频被挡了：内容策略里的 `media-src 'self' blob:` 被改掉了 |
| 浏览器整页报 `ERR_UNSAFE_PORT` | 端口在浏览器的受限表里。肥鱼自己不会再用这种端口（`server.BLOCKED_PORTS`）；还出现说明浏览器的表比它新：删掉 `panorama-session.json` 重启肥鱼，再把那个号补进表里 |
| 页面顶上红条「正在重连」 | 肥鱼退出了或正在重启；它回来后页面自己接上。一直不消失：上次的端口被别的程序占了（肥鱼换了端口），从肥鱼里再点一次「配置全景」 |
| 页面顶上红条「接不上了」 | 令牌对不上（`panorama-session.json` 被删或坏了，肥鱼换了新令牌）；从肥鱼里再点一次「配置全景」 |
| 点了之后打开的是 `file://` 的页面 | 本机服务没起来，退回了离线快照；看日志里「本机服务起不来」后面的异常 |
| WSL 一侧一直「正在探测…」 | 第二段没发布：看日志里「配置全景：WSL 一侧探完」；发行版冷启动 + connector 多时会更久（上限 150 s）。标签页在后台时不会更新，切回来就换 |
| 数据换了页面没跟着变 | 标签页是藏着的（切回来才接着等）；或页面顶上已有红条「接不上了」（那之后不再问）。浏览器开发者工具的网络面板里应当有一个挂着的 `graph?after=…` |
| 线不流了、点不闪了 | 设计如此：动效只在图刚画出来、数据刚变、或你在页面上动鼠标 / 键盘时放约 12 秒（见「图与版面」）。动一下鼠标还是不动：顶栏是不是「动效：关」（记在这个浏览器里），或系统关了动效（Windows：设置 → 辅助功能 → 视觉效果 → 动画效果） |
| 页面一直在动、停不下来 | 有东西在不停地叫醒闸门：数据是不是一直在变（网络面板里 `/api/graph?after=` 是不是连着回 200）；或某个脚本在页面上合成指针 / 键盘事件 |
| 重画一次，点一下磁贴触发两次 | `interact` 里新加的监听没带中止信号 `on`，旧的那套没被摘掉 |
| WSL 一侧显示失败 | 探针在发行版里退出码非 0 或输出不是 JSON（那边要有 `python3`）；`python -m pet.panorama --no-mcp --no-open` 复现 |
| 模型服务的线一直是灰点线 | 没开岛（没有体检器）或走的命令行入口；正常 |
| hooks 的线是红色断线 | 如实反映：联动开着，但那一侧 `settings.json` 里没有肥鱼的 hook（被卸掉过），去重新安装 hooks |
| 功能明明开了却显示未启用 | 显示的是生效值：看该功能的总开关 |
| 点「在 VS Code 打开」开出一个空白窗口 | WSL 里的文件被当成文件夹开了：链接结尾少了 `:1`（来源被错标成了目录），或 VS Code 改了规则。见「外部格式依赖」 |
| 「在 VS Code 打开」把文件开进了现有的窗口 | 链接结尾少了 `?windowId=_blank`，或 VS Code 改了规则。见「外部格式依赖」 |
| WSL 一侧的磁贴没有「在 VS Code 打开」 | 发行版名字没探到（探针读的是 `WSL_DISTRO_NAME`）；路径仍然可以复制 |
| 「项目与会话」里很多项目的路径是「不知道」 | 那些项目没在 `~/.claude.json` 里登记，会话记录里的目录又和文件夹对不上（常见于在工作区里开的会话）。不猜 |
| 「项目与会话」说有上千个空的项目目录 | 如实反映：`~/.claude/projects` 下攒了很多既没有会话也没有记忆的目录。它们不占多少地方，但会拖慢按目录找东西的工具 |
| 连接器那一行下面没有「连到哪」 | 那是个人账号在 claude.ai 上的连接器（本机只知道连过），或者这一轮没有跑 `claude mcp list` |
| 「上次探测」后面一直挂着「正在重新探测」 | WSL 那一半的新结果还没到：标签页在后台时不更新，切回来就换；一直不换看日志里「WSL 一侧探完」 |
| 连接器的命令行里露出了一段像密钥的东西 | 它是当位置参数写的，没有 `--token` 这样的名字可认。把它挪到环境变量里，或者告诉我加规则 |
| 「记忆一览」里某个项目重复出现、几乎每条都标着「像是全局的」 | 同一个仓库的多个工作区各有一个项目目录，各带一份记忆：如实反映，不是误判 |
| 「记忆一览」里明显重复的两条没被标出来 | 标题和说明的字面都不一样。这里只按字面判 |
| 「记忆一览」里 WSL 那一栏没有 | WSL 那半张图还没探完或探失败了；探完会原地补上 |
| WSL 一侧的文件点「查看」说读不到 | 浏览器网络面板里看 `/api/file` 的回答：503 `unavailable` 是 `wsl.exe` 没回话（发行版没起来、超时）；400 `bad_path` 多半是路径上有符号链接 |
| WSL 一侧的存储磁贴没有数目 | 图上垫着的是肥鱼升级前那一轮的 WSL 结果；等这一轮探完会补上 |
| 生成 WSL 探针源码后那边报语法错或 `NameError` | 三个拼在一起的文件里有人 import 了标准库以外的东西，或者定义了同名的顶层名字；跑 `tests/test_panorama_wsl_side.py` |
| 改设置得到 409 `stale` | 这一组的值在页面读过之后变了（设置窗口、另一个标签页、或者别的写入）。回答里带着现在的值，重读再改 |
| 改设置得到 422 `invalid` | 回答的 `errors` 里是哪几项：`rejected` = 功能自己的校验不认（时间要写成 `HH:MM`，模型名只认字母数字和 `. _ -`）；`out_of_range` = 数字超出设置表里声明的上下限；`not_a_choice` = 不在可选值里；`unknown` = 表里没有这一项 |
| 改设置得到 503 `busy` | 界面线程 10 秒没空。这次写入已经作废，没有存；等肥鱼缓过来再试 |
| 表单里打的字点了保存却没交出去 | 那一项依赖的开关关着（变灰了），或者上一次保存还没回来（整张表单是灰的） |
| 改设置得到 409 `unavailable` | 这一组在这台机器上用不了（工作简报要 WSL） |
| 设置窗口里点「到配置全景里改」，浏览器没打开 | 主进程要在跑（它三秒内取走 `overlay-settings-command.json`）；日志里找「收到设置进程指令 → 打开配置全景」。没有这行就看配置目录里那个文件还在不在、是不是超过两分钟作废了 |
| 页面上改好的工作简报设置又变回去了 | 多半是升级前就开着的设置窗口（旧代码，里面还有这一组）保存了一次。关掉重开；肥鱼启动时发现它开着会弹通知提醒 |
| 磁贴上没有「设置」按钮 | 那项功能的设置还没搬过来（还在设置窗口，磁贴上写着哪一页）；或者这是离线快照，按钮是灰的 |
| 「查看」按钮是灰的 | 打开的是离线快照（地址栏是 `file://`）：没有服务可问。从肥鱼里点「配置全景」打开 |
| 该有「查看」的地方没有按钮 | 存储不在 `files.VIEWABLE` 里（登录凭据、钥匙串永远不在）；或存储探针没数到这台机器上有它的文件 |
| 查看面板说「读不到」 | 文件刚被删了 / 改名了，或服务停了（页面顶上会有红条）；浏览器网络面板里看 `/api/file` 回的代码 |
| 多出一块「没登记的文件」 | 数据目录里有存储表不认得的文件：新功能忘了登记就去 `pet/data_stores.py` 加一项；别的程序或早先版本留下的，确认后删掉文件 |
| 存储磁贴上各项都不显示数目 | 那个地方没逐个文件核对（WSL 一侧），或者 `facts` 里没有 `storage` 这一段（探针抛了异常，看日志） |
| 「有备份机制」是琥珀色 | 如实反映：配置备份没开、没填仓库且没配知识库仓库、没有 GitHub Token、上次失败、或暂停了；点开看是哪一种 |
| 页面调接口得到 421 | Host 不是 `127.0.0.1:<端口>`：用 `localhost` 打开的，或者经过了代理 / 端口转发。只能用 `page_url()` 给的网址 |
| 页面调接口得到 401 | 令牌不对：会话文件丢了或坏了，肥鱼换了新令牌，这个标签页是旧的；重新点一次「配置全景」 |
| 页面调接口得到 403 | 请求不是页面自己发的（Origin 或 `Sec-Fetch-Site` 不对），或写请求没带 Origin（非浏览器的调用方要自己带上） |
| 加了探测目录后全仓库守卫变红 | `TOOL_DIRS` 或样例里的名字撞了 `test_product_copy_has_no_external_brand_reference` 禁用的词 |
