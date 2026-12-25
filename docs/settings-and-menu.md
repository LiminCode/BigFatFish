# 设置窗口与右键菜单

> 「肥鱼设置」是一个独立进程里的 Metro 风格窗口（方角磁贴、上下折叠、朝光标倾斜）；右键菜单是一棵用户可编排的布局树，
> 新版样式自画圆角与阴影。本文还收着**设置变更门禁**（新增 / 改动任何持久设置前必读）和已下线入口的清单。

## 模块

| 文件 | 职责 |
|---|---|
| `pet/__main__.py` | `--settings` 分流：最小 `QApplication` + `Config` + `ModernSettingsDialog`，持有 `settings.lock`；**不导入 `pet.app`** |
| `pet/modern_settings_dialog.py` | 设置窗口本体：侧栏能力域、把各页的行按 `setting_id` 重新分节、保存；有行数预算 |
| `pet/theme_tokens.py` | `METRO_TOKENS`（明 / 暗两张令牌表，**唯一的一份**）；`tokens_css()` 把它变成给[配置全景](config-panorama.md)网页的 CSS 变量。不 import Qt |
| `pet/settings_theme_qss.py` | `metro_stylesheet(dark)`：用令牌表填出设置页的 QSS；仍可从这里 import `METRO_TOKENS` |
| `pet/settings_widgets.py` | 共享控件：`tilt_transform` / `TiltButton` / `TiltItemDelegate`、`ToggleSwitch`、`ModernSelect`、`SettingsTabContainer`（手风琴）、`SETTINGS_DOMAIN_NAV` |
| `pet/settings_<主题>.py` | 各功能自己的设置行（`settings_music.py`、`settings_config_backup.py` …），主文件只留几行接线 |
| `pet/settings_focus.py` | 设置已开着时按锁文件的 pid 找到那扇窗并调到前台 |
| `pet/settings_moved.py` | `moved_row`：搬到配置全景的那一组在原处留的一行跳转；行上带搜索别名（那一组每一项的标题），搜旧名字会落到这一行 |
| `pet/settings_standalone.py` | 设置进程没有肥鱼窗口可读几何：读 runtime 状态文件避让肥鱼。原来的本地试听宿主 2026-12-20 随语音两组搬走删了 |
| `pet/model_services.py` | 每个模型服务一组设置，按配置现生成（见「按配置现生成的组」）；添加和删除怎么改配置也在这里 |
| `pet/tray_icon.py` | 自定义托盘图标的读取与裁剪（托盘、灵动岛头像共用 `fit_icon_pixmap`） |
| `pet/menu_layout.py` | 菜单布局树：校验、把新版默认项并进用户编排、解析成可渲染的节点 |
| `pet/menu_templates/modern-default-v1.json` | 新版菜单的默认布局树；`modern.json` / `legacy.json` 现在只提供模板切换那一项的文字 |
| `pet/context_menus/registry.py` | 动作注册表 `MENU_ACTIONS`：id → 建造器 / 可用性 / 置灰原因，`ACTION_LABELS`、`ACTION_ICONS` |
| `pet/context_menus/shared.py`、`legacy.py` | 各条目的建造器；旧版菜单的写死顺序 |
| `pet/context_menus/menu_styles/modern.py`、`common.py` | 新版样式（圆角、阴影、描边、勾选层）；两版共用的响应与「点了不关」行为 |
| `pet/settings_menu_layout_editor.py` | 设置 → 菜单 里的编排编辑器 |
| `pet/config.py` | `reload()` 键白名单、`_MENU_LAYOUT_DROPPED_ACTIONS` / `_MENU_LAYOUT_DROPPED_SUBMENUS` |

## 机制与不变量

### 设置是独立进程，单实例

- 主进程 `AppShell.open_settings_process` 用 `python -m pet --settings [--settings-page <域名>] [--instance slot-N]` 拉起；
  关窗即退出，内存全部还给系统。`settings_process_isolation` 关掉才退回进程内对话框。
- 单实例靠配置目录下的 `settings.lock`（`QLockFile`，按 pid 存活判陈旧，崩溃残留不会堵住入口）。
  所有肥鱼共用这一个设置进程。
- 设置已开着时再点「肥鱼设置」：先 `focus_settings_process` 把那扇窗调到前台，调不上来（没找到窗、系统拒绝、非 Windows）
  才弹「已经打开」的通知。pid **从锁文件读**（`QLockFile.getLockInfo`），不记拉起时的 pid：设置进程可能是另一只鱼或上次运行拉起的。
  挑窗按标题含「设置 / settings」，都没有就取该 pid 最前面那扇有标题的窗。前台调用复用 [会话跳转](session-jump.md) 的 `focus_window`。
- 拉起后 5 秒内的连点视为「正在启动」，不双开也不提示。
- 保存后生效的链路：设置进程写盘 → 主进程的配置监视器 → `Config.reload()` → `OverlayShell.refresh_settings()`。
  设置进程自己不会就地刷新（例如换语言要重开设置窗口）。
- `--settings` 路径严禁导入 `pet.app`（会连带载入素材库、ffmpeg、托盘、灵动岛）。

### Metro 视觉

- 令牌只在 `METRO_TOKENS`（`pet/theme_tokens.py`）；明、暗是**二选一**的两张表（不是浅色打底再追加深色），断言令牌的测试要两张都认。
  改一个颜色，Qt 这边和配置全景网页上的控件一起变。
  灵动岛、通知弹窗、用量看板、记忆蒸馏窗口也读这张表。
- 口径：圆角一律 0（含弹出面板、滚动条、搜索框）；磁贴没有描边和阴影，靠底色分层；页标题 30px / 300，节标题 15px / 600；
  侧栏项满宽，选中 = 主题色底白字；按钮透明底 2px 描边；主题色只给选中 / 焦点 / 开着的开关 / 展开表头的左缘。
  完整规范在 `.agents/skills/desktop-pet-ui-style/references/visual-system.md`。
- 页内同级任务用上下折叠的手风琴 `SettingsTabContainer`，不用左右标签。它的类名、`objectName`（`settingsTaskTabs`）和
  `addTab / keys / labels / currentKey / setCurrentKey / key_for_descendant / activate_for_descendant / stack` 不能改：搜索深链和截图脚本按它取页。
  一次只开一页，收起的页只是 `hide`；点开着的那块不收；表头响应 `toggled` 而不是 `clicked`（程序里 `setChecked` 也要能切页）。
- 倾斜：`tilt_transform` 按光标到中心的相对位置做带透视的旋转（悬停 ±4°、按下 ±8° 并缩 1.5%，视距 900px）。
  `TiltButton` 把 QSS 外观原样画在倾斜的画布上，附件走 `_paint_overlay`；列表项用 `TiltItemDelegate`。
  纯视觉：命中、布局、几何不变，没有定时器。设置页里新加按钮用 `TiltButton`，不用裸 `QPushButton`。
- 开关 `ToggleSwitch` 是 44×20 方角；下拉用自绘的 `ModernSelect`（文字放不下时右侧省略），不用 `QComboBox`。

### 行的归属

- 设置窗口建好各页后，`_rebuild_domain_navigation` 按 `setting_id`（`settingRow_<id>`）把所有行搬进侧栏的能力域。
  **没被认领的行会掉进「自动化与联动 → 待分类（开发期）」**，新增一行要同时在目标域里 `claim`。
- 行会被搬家，所以页面代码要持有行对象的引用，不能在自己的页面下 `findChild`。
- 侧栏域名的中文是内部标识（测试、`select_page`、`--settings-page` 都按它认），显示时才翻译；`select_page` 中英文域名都认。
- `modern_settings_dialog.py` 超行数预算时把新内容拆到 `settings_<主题>.py`，不要压行。

### `Config.reload()` 是键白名单

- `reload()` 不是把磁盘上的键全读进来，而是按写死的键列表逐个取。**新增顶层键必须同时加进默认值表和白名单**；
  漏了的表现是 `set` + `save` 都成功、磁盘上也有，下一个 `Config()` 读出来却是默认值。`tests/test_config_schema.py` 的快照守着两处。
- 反过来，把键移出白名单就是迁移：旧值下次加载时丢掉、保存后从文件里消失（`music_player_paths` 就是这样删的）。
- 设置页保存只写自己管的键；已下线入口对应的键（`balance_*` 等）留在用户配置里不会被覆盖。
- 其余读写、备份、损坏恢复见 [配置读写](config-and-data.md)。

### 模型服务列表与 API Key

- 每个服务的名称、模型、Key、思考力度、「使用中」、地址、超时……在配置全景里改：点那个服务的磁贴 →「设置」。菜单 / 托盘的「AI 设置」和
  聊天里鉴权失败的提醒经 `PetInstance.open_chat_settings` 直接翻到**使用中**的那一个。机制见下面「按配置现生成的组」。
- 「照这个添加」和「删除」是磁贴详情里的两个按钮（动作 `add_service` / `delete_service`，`settings_api.add_service` / `delete_service`），
  点了马上生效。和改设置同一套规矩：先重读盘上的配置、存不上就退回内存里的值、记审计（`setting: "service"`，只有名字）。
- 「照这个添加」抄那一个的全部设置（同一家服务商换模型最常见），**Key 不抄**；加完页面直接打开新的那组设置。
- 「删除」先在页面上问，写明是哪一个。**它自己的 Key 一起从钥匙串删掉**：页面上没有别的办法删 Key，留着就成了没主的。先删 Key 再存配置，
  Key 删不掉就停，配置存不上就把 Key 放回去——要么都删，要么都不动。别的服务也指着同一条 Key 时那条留着。
- 使用中的那个不能删（按钮灰着，悬停说为什么；服务端重读配置后再查一次）。总有一个在用，所以最后一个也删不掉。
- 新的 id 跳过钥匙串里还有 Key 的编号：以前在设置窗口里删服务不删 Key，不能让新服务接过别人的。
- 设置窗口「AI 与对话」只剩四行跳转，保存时一个字不碰 `chat`。
- Key 存系统钥匙串，条目名 `provider/<id>`；存不进就明说没存上（[ADR 0034](adr/0034-secrets-go-in-through-the-page.md)）。旧版本留在内存里的
  明文写盘前仍会剔除，`reload()` 也不会把它冲成空。
- 以前每个服务商还有一组「视觉模型 / 视觉地址 / 视觉 Key」，只给看屏幕用；2026-11-18 随看屏幕删掉（ADR 0016）。
  旧配置里的这几项加载时丢掉，下次保存从文件里消失。钥匙串里以前存过的 `provider/<id>/vision` 条目没人再读，也没有自动删。

### 托盘图标自定义

- 配置键 `tray_icon` 存图片的绝对路径（不复制文件）。没填、文件不在、不是图片都静默回到角色头像，设置行的说明会变成「这个文件用不了」。
- 图片只裁透明留白、等比缩放，不拉伸、不裁内容；动图取第一帧。
- `_refresh_tray_icon_once()` 必须先问自定义图片：托盘建造时角色首帧还没解码，有一个轮询等首帧，
  只在建造时用自定义图的话，几百毫秒后会被轮询换回角色头像。
- 改设置即时生效（`refresh_settings()` → `_apply_tray_icon_setting()`）；清空而角色帧未就绪时重新进入轮询。
- 只做了单合成窗拓扑；`PetWindow` 的旧托盘不读这个键。灵动岛头像不受影响。

### 右键菜单：布局树

- 新版菜单每次弹出都重建：`resolve_menu_layout(cfg["context_menu_layout"], …)` → `MENU_ACTIONS.populate`。
  `context_menu_layout` 为 `None` = 用默认树 `modern-default-v1.json`；用户编排是 `layout_id: "user"`、`schema_version: 1` 的同构树。
- 节点三种：`action`（`id` 是注册表里的动作）、`submenu`（`id` / `label` / `children`，**只允许一层**）、`separator`。
  节点在列表里的先后就是顺序；`visible: false` 是隐藏。
- 每个节点可带 `alias`（改名，截到 40 字）和 `icon`（内置图标名、`"none"`，或 `{"kind": "file", "path", "display": "cover" | "contain"}`；
  文件读不出来回到默认图标）。
- **编辑器没有删除，只有隐藏**。所以用户树里「没有」某个动作只可能是「存的时候它还不存在」：解析时把默认树里新出现的动作
  插到模板里最近的兄弟旁边（先找前一个，再找后一个，都没有就追加），不动用户已有的顺序；默认树里 `visible: false` 的新项并进去也是隐藏的。
- 首尾和连续的分隔线在解析后归一；能力不可用的动作不渲染，可用但未启用的置灰并带原因提示。
- 「肥鱼设置」「退出」永远在：被藏掉或丢了会补到末尾。树里有重复动作、子菜单超过一层或 `schema_version` 不是 1 时，
  整棵退回只有这两项的兜底菜单。
- 模板自带的子菜单名（「肥鱼控制」；「工具与帮助」2026-11-18 删了，见 ADR 0017）会被复制进用户编排；显示时走 `default_label`，名字还是模板原文才翻译，见 [界面语言](i18n.md)。
- 默认树（2026-11-21 起）：**第一层 = 每天要打开看的东西，子菜单 = 调教肥鱼和很少碰的开关**。顺序：彩蛋 ｜ 护驾 / 列队 ｜ 六张页（工作简报 / 个人简报 /
  工作笔记 / Slack 关注 / 配置全景 / 会话看板，`section: pages`）｜ AI 对话 / 待办提醒 / 会话记忆蒸馏 ｜ 四个应用入口 ｜ 肥鱼控制 ▸ ｜ Agent 联动 ▸ / 桌面布局 ▸（2026-11-30，只在 Windows 上）｜
  设置 / 退出。六张页一项一件事——开页（表在 `context_menus/shared.py` 的 `PAGE_ENTRIES`，壳上没挂控制器的整项不渲染；旧版菜单、
  托盘菜单共用这张表）；工作简报 / Slack 关注原来的子菜单（现在生成 / 开关 / 间隔 / 设置…）删了，页上都有（ADR 0014）。
  护驾 / 列队 11-21 收进过「肥鱼控制」最前（理由是没小肥鱼时是灰的），11-25 用户说这两个天天用，又搬回根菜单紧跟彩蛋，
  自成一组；没小肥鱼时照样是灰的，子菜单里不留第二份。2026-11-18 那版是：根菜单只放常用的（彩蛋、护驾 / 列队 / AI 对话、应用入口、Agent 联动 / 待办 / 配置全景、设置 / 退出）；
  「播放动画」「切换角色」「播放速率」「大小」这些控制角色动画、不常用的，收在「肥鱼控制」最上面一组，分隔线下面才是原来的控制项。
  因为子菜单只许一层，是并进去而不是再套一层。**改默认树只影响没存过编排的人**：存过编排的，已有动作照用户自己的位置，不会被搬走。
- `context_menu_template` 只有 `modern` / `legacy`，非法值回 `modern`。旧版是 `legacy.py` 里写死的扁平菜单，不读布局树，无图标。

### 右键菜单：增删条目

- **加一项**：`registry.py` 里 `_specs`、`ACTION_LABELS`、`ACTION_ICONS` 各一条；两张语言表加 `menu.action.<id>`；
  `modern-default-v1.json` 放到想要的位置；旧版要有就在 `legacy.py` 里加一行。用户已保存的编排会按上面的规则自动补上。
- **删一项**：注册表、建造器（`shared.py`）、`legacy.py`、`modern-default-v1.json`、托盘菜单同时删，
  **再把 id 写进 `_MENU_LAYOUT_DROPPED_ACTIONS`**（整组子菜单写进 `_MENU_LAYOUT_DROPPED_SUBMENUS`，连壳清掉）。
  不写的话用户旧编排里残留的节点会被菜单编辑器一直回存成「此平台不可用」。同名 id 将来重新引入时从集合里删掉即可。
- 按固定下标插入的条目（「Agent 联动」里的 `Claude Code (WSL)`）在删掉前面的项后会错位，删条目时顺手查。

### 右键菜单：圆角、阴影与交互

- 新版菜单窗口必须带 `WA_TranslucentBackground` + `FramelessWindowHint` + `NoDropShadowWindowHint`，
  子菜单经 `inherit_menu_style` 走同一个函数。原因见「外部格式依赖」。
- 阴影自画：菜单四周留 `SHADOW_MARGIN = 10px` 透明边距（QSS `margin`），`ModernShadowLayer` 只在边距里画跟着圆角走的软阴影；
  描边 `ModernHairlineBorder` 和勾选层 `ModernCheckLayer` 都按 `menu_body_rect()` 定位。
  代价：菜单矩形每边大 10px，本体比 `exec(pos)` 的点偏 10px，点在边距里不会关菜单。
- 半透明只给 QSS 背景色写 alpha，不设整窗 opacity（否则文字、图标一起变淡）。
- 勾选状态由**一个菜单级绘制层**按 `QAction.isChecked()` 画在右侧固定槽位，不给每个动作挂子控件。
- 两版共用 `ResponsiveMenuStyle`（长菜单可滚动、同级子菜单切换不卡）和「点叶子项不关菜单」的过滤器；
  要点了就关的条目建造时传 `close_on_trigger=True`。
- 子菜单用 `add_submenu` 建（显式带父对象并由父菜单持有引用）：PySide 里 `addMenu()` 返回的包装对象和之后取到的不一定是同一个。
- 菜单内容永远 LTR；弹在肥鱼左边还是右边只改坐标，不改布局方向。

### 已下线的入口与有意留下的代码

口径：**只摘入口，不删能力**；用户配置里已有的值原样留着。

| 下线的入口 | 留下的（有意） |
|---|---|
| 右键 / 托盘的「DeepSeek 余额」「DeepSeek Harness」「打开网页版 DeepSeek」；设置页「余额与服务状态」一节、「点击显示余额」、「随肥鱼启动 dsh 服务 / 自启目标」；灵动岛「卡片内容」里的余额选项 | `pet/balance.py`、`pet/harness_launcher.py`、`AppShell._maybe_autostart_harness`（读 `harness_autostart`，默认关）、`click_show_balance` 的点击路径、`balance_*` / `harness_*` 配置键；`dynamic_island.card_source` 的 `balance` 值仍认，`auto` 在没开 Claude Code 联动时仍回落到余额卡片 |
| 「Agent 联动」里的 DSH 开关 | `DshMonitor` 与 `agent_link.dsh`：已经开着的人监视器照跑，要关只能改配置文件；配置全景也有意不给开（`settings_table` 里是 `not_editable`：从页面打开只会起一个没有桥接插件的监视器）。彻底删 DSH 联动是另一件事 |
| 「Agent 联动」里的会话小鱼 / 最近的对话选值子菜单（上限、保留天数、配色、字号、桂冠；2026-11-19） | 在配置全景「会话小鱼」「最近的对话」两组里改；菜单只剩开关和「会话小鱼设置…」。`SpriteMenuFacade` 里对应的 `set_*` 方法一起删了，别处改了由 `OverlayShell._sync_session_settings` 生效 |
| 托盘菜单里逐只会话小鱼的子菜单（2026-12-24） | 会话小鱼自己的右键菜单、会话看板；手动生的小肥鱼照旧逐只列（`OverlayShell._pet_entries`） |
| 灵动岛卡片里的「最近的对话」列表和它的「显示行数」设置（2026-12-23，会话看板替掉） | 记录本身（`pet/claude_session_history.py`、`pet/session_history_service.py`）和「记录最近的对话」开关、保留天数、条数：冻结的小鱼、消息记录的跳转、看板的工作区都靠它。旧配置里的 `agent_link.session_history_rows` 读入即丢 |
| 「音乐」子菜单、网易云 / QQ 音乐播放器（找程序的模块、启动扫盘、设置页三行、`music_player_paths`） | 歌词气泡与唱歌联动（读系统媒体会话）；`pet/music_lyric.py` 仍查 QQ 音乐 / lrclib / 网易云三个公开接口（那是查词来源，与播放器无关）；`shared.py` 里的 `add_music_pause / next / prev / quit / lyric_align` 已不在任何菜单里但没删 |
| 「显示本轮消费」「检查更新」「夸克网盘下载」「鼠标穿透」菜单项，设置页左下角版本号 | `__version__` 还在；鼠标穿透的入口在设置页和托盘 |

- 聊天窗只有宽屏一种，外观只有背景、图片不透明度、消息卡片不透明度（配置键 `modern_chat_*`）；小手机风格、填充方式、
  裁切取景连代码一起删了，见 [ADR 0031](adr/0031-one-chat-window-widescreen-only.md)。
- 「YouTube Music」是主菜单单独一项（没有恢复「音乐」子菜单）：用默认浏览器打开首页，**不自动播放**——用户不要，
  而且只打开首页时浏览器还没有媒体会话，没有对象可以发「播放」。要显示歌词得打开「浏览器媒体会话参与歌词」（`music_browser_media_enabled`）。

## 设置变更门禁

适用于新增、移动、重命名、删除或改变任何持久设置，以及改设置页布局、保存语义、平台可见性和依赖关系。
满足全部适用条目才可交付；不适用项要在变更记录里说明原因。

### 准入：什么时候值得进入设置页

候选项必须同时满足：

1. **它是偏好**：表达用户希望以后持续采用的行为，不是一次性命令、当前状态或诊断信息。
2. **低频且跨任务**：不需要在主要交互中频繁切换；高频命令留在右键菜单或任务现场。
3. **有可靠默认值**：未配置时仍能安全、可预测地工作；默认值适合多数用户。
4. **归属唯一**：能归入一个稳定的 `domain_id/group_id`；其他入口只提供搜索别名或深链，不复制开关。
5. **值得让用户决策**：产品无法可靠自动推断，操作系统也没有更合适的全局控制。
6. **契约完整**：已定义支持能力、平台差异、依赖项、保存时机、迁移和恢复策略。

默认不准入：「播放一次」「立即隐藏」「检查更新」这类命令；应用能稳定推断的实现参数；只为暴露内部调试状态的开关；
操作系统已统一管理的 DPI、系统字体、全局辅助功能；没有稳定默认值、迁移方式或失败恢复路径的实验参数。

确需暴露的专家参数进一层 `advanced` 披露并说明风险 / 效果。实验功能必须有明确生命周期、默认关闭、兼容策略和移除条件。

### 准入记录

每个设置至少声明：`setting_id`、`domain_id / group_id`、`title / description / search_aliases`、`default`、
`capability_requirement / platform_availability`、`disclosure_level`（`primary` | `advanced`）、`dependency`、`preview_target`、
`commit_policy`（`immediate` | `on_finish` | `confirm`）、`migration`、`recovery`。

**搬到配置全景页面上的设置，这份记录写在代码里**：`pet/settings_table.py` 的 `GROUPS`（决定见
[ADR 0014](adr/0014-panorama-becomes-the-console.md)）。一个 `Group` 是配置里一个顶层键下的一组设置，绑着那个功能自己的
`normalize`；一个 `Setting` 声明它的 `id`（点号表示字典的下一层）、控件（开关 / 下拉 / 可自填的下拉 / 数字 / 文本 / 长文本）、
可选值、保存时机、披露层级、依赖。读、默认值、校验都不另写：一律走 `normalize`，所以表里的默认值就是 `normalize({})` 的结果。

- 这张表只有声明和纯函数，不碰 Qt（连 `pet.config` 都不能在导入时拉：它经 `speech_bubble_text` 带进 Qt，所以 `agent_link` 的
  清洗函数是惰性取的）。登记在表里的组只能在配置全景上改（入口和写入链路见[配置全景](config-panorama.md)的「改设置」）。
- **搬一组 = 一个 PR 里做三件事**：在 `GROUPS` 里声明；从设置窗口删掉这一组的控件和保存代码（设置窗口保存时就不再碰这个键，
  页面改的值不会被它盖回去）；原处换成 `settings_moved.moved_row(dialog, "<组 id>")`——一行「搬到配置全景了」加一个按钮，
  点了经指令通道（`overlay_settings_command` 的 `open_panorama`）请主进程打开配置全景并翻到这一组。
  这一组的「这个功能怎么运作」说明写进 `Group.help`（文案键），表单上默认收着；窗口原处不留。右键菜单里的就地开关（工作简报的「工作日自动生成 / 生成时间」）由主进程直接写，
  不会和页面互相覆盖，暂时留着。
- `settings_table.check_changes` 是写入时的校验：哪一项、什么类型、在不在可选值里，以及**功能自己的 `normalize` 认不认**
  （提交的值被它改掉了就拒）。给已登记的功能加设置项时，`normalize` 对不合法值的处理就是这一项的写入校验。
  功能把数字夹在一个范围里的，把那一对范围写进 `Setting.bounds`（单位写 `unit`）：页面画出范围，超了明说 `out_of_range`，
  而不是笼统的「不认」。可选值本身看不懂的（空串、英文档位），用 `Setting.labels` 给它配上文字。
  值是字符串列表的用 `lines` 控件（一行一个）；值是「几个字段组成的字典」的列表的用 `records` 控件（`Setting.fields` 声明列：
  `((字段 id, 文案键), …)`，页面画成一张小表，可加行 / 删行，整张表一个「保存」；存的时候每个字段去首尾空白、全空的行不要，
  其余差别——大小写、缺字段补默认——都是功能 `normalize` 的事，被它改了就是 `rejected`，页面那一行标红）。
  一个配置键下的设置分给两块磁贴的，就声明成两组，各自在 `not_editable` 里说明另一半去哪改。
  已搬的组：工作简报、Slack 关注、工作笔记、个人助理、会话记忆蒸馏（个人侧、公司侧两组），`agent_link` 的五组（本机联动、WSL 联动、
  会话小鱼、最近的对话；2026-11-19。会话提示音 `link_sounds`，2026-11-21 从「互动 · Agent 联动音效」搬来，设置窗口从此不再写 `agent_link`）。
  `agent_link` 分组是按配置全景的账号带和磁贴分的，不是按旧菜单：WSL 那条在公司带、要有 WSL 才可用。
  **生来就在页面上的组**（设置窗口里从来没有过，没有东西要搬）：知识库定时同步 `vault_sync`（2026-11-22）——开关（默认关：
  它会替用户提交和推送）、做到哪一步（`auto` / `ask` / `watch`）、每隔多久、停笔多久后；后三项在开关关着时变灰。
  克隆在哪不在这一组里：那是「GitHub 与知识库」那一组的克隆目录，一项设置只有一个地方改。机制见[知识库同步](vault-sync.md)。
  随手记的整理 `capture`（2026-11-25）——开关（默认开，只管自动的几种）、记下后等几分钟、一次最多几条、模型 / 思考强度（空 = 跟
  AI 对话）、提示词模板（高级）；克隆同样用「GitHub 与知识库」那一组的目录。机制见[个人助理](personal-assistant.md)「随手记的整理」。
  2026-11-26 同一组加了复习的四项（还是 `capture` 键，标题改成「随手记：整理与复习」）：每天定点提醒（默认开）、几点（挂在它下面）、
  一轮几条、白天随机一条（默认开）。机制见同一篇「随手记的复习」。
  桌面布局 `desktop_layout`（2026-11-30，只在 Windows 上可用）——启动后恢复（默认开，没有规则时什么都不做）、看几分钟（挂在它下面）、
  启动一直没出现的（默认关）、桌面名字（`lines`，第几行就是第几个桌面）、规则（`records`：桌面 / 进程 / 关键字 / VS Code 地址 / 启动命令）。
  「保存当前布局」「立即恢复」是右键菜单「桌面布局 ▸」和磁贴上的动作，不是设置。机制见[桌面布局](desktop-layout.md)。
  语音 `tts`（2026-12-13，12-19 改名）——来源（Edge / MiniMax）、两边的声音参数、MiniMax 默认音色 / 模型 / 区域。机制见
  [台词、人设与语音](persona-and-voice.md)。
  朗读 `reading`（2026-12-22 从上一组分出来，存的还是 `tts` 这个键；`group_for_config_key("tts")` 仍指上一组，所以它要排在前面）——
  朗读目录与两个容量数字。朗读的两张页上按次选的音色不是设置。机制见[长材料朗读](reading.md)。
  语音报时 `voice_chime`（2026-12-20 从设置窗口「语音」搬来，那一页从此只有跳转行）——见下面「平铺的组」。
  语言、窗口与系统 `general`（2026-12-20 从「常规」搬来：界面语言、置顶、全屏时隐藏、光标隐藏时穿透、直播捕获兼容、Dock 图标、
  托盘图标；「常规」页还剩开机自启和配置备份）——见下面「这台机器上没有的项」。
  通知 `notifications`（2026-12-22 从设置窗口「通知」搬来，整个域；存在一个字典键里，不是平铺的）——读取（开关、间隔、认哪些应用）、
  Slack / Chrome / 其他应用怎么叠、弹窗（开关、哪个角、哪块屏、停多久、最多几条）。没有 WinRT 通知包的机器上整组灰着并写明原因。
  灵动岛 `island`（2026-12-22 从设置窗口「桌面组件」搬来，整个域；存在 `dynamic_island` 一个字典键里）——开关、显示哪几样、图标、名字、
  信息槽和卡片内容、单击行为、外观、动效、靠边半隐藏、果冻墙、隐藏时提醒。位置和停靠边是拖岛时自己记的，写在 `not_editable`。
  GitHub 与知识库 `vault`（2026-12-23，两处合成一组：克隆目录从个人助理那组挪来，GitHub Token 从设置窗口「AI 与对话 → 连接器」搬来）——
  和个人助理同一个 `personal` 键，各自在 `not_editable` 里写明另一半；它要排在个人助理后面（`group_for_config_key("personal")` 仍指那一组）。
  人设与我 `chat_persona`（2026-12-23 从设置窗口「AI 与对话」搬来）——人设（清空 = 内置的那一段）、关于我、聊天时能不能查知识库 / GitHub。
  和模型服务同在 `chat` 键下，见下面「和别人共用一个键的组」。
- **按配置现生成的组（2026-12-23，模型服务）**：有几个服务要看配置，写不进静态的 `GROUPS`。`settings_table.resolve(config, id)` 先查表，
  查不到再问 `pet/model_services.py`；id 是 `model_service.<服务 id>`（用点号：本机服务的路径参数不收 `%`，冒号会被浏览器编码）。
  不缓存，每次按此刻的配置生成；写入时重读配置之后再生成一次（服务可能刚在别处删了，回 404 `unknown_group`，页面说「已经不在了」），
  存完再生成一次（改了地址，有哪几项会跟着变）。凡是手里只有组 id 的地方都用 `resolve`，不要用 `group`。
  - 存在哪：`Group(..., within=("providers", id))`——`config_key` 下更深的一层，和 `shared` 一样只换改了的那几个键。
  - 标题后面带上是哪一个：`Group.name`。磁贴上的东西靠探针，所以 `reprobe="win"`。
  - 只有 Claude 有「思考力度」，只有别家有 Temperature 和最大输出：用 `Setting.available`，走不走 Claude 通道由 `uses_anthropic` 判断。
  - 「使用中」是 `outside`（存在 `chat.active_provider`）加 `one_way`：只能打开，开着时灰着，硬关报 `one_way`。版本里有它，
    所以换过使用中的之后，另一扇还开着的面板先回 409。
  - 历史长度、接口路径、接口格式不放出来，留在配置文件里。
  - 守卫：`tests/test_settings_model_service_group.py`。
- **数字可以有小数（`Setting.step`）、存之前再问一句（`Setting.check`）**：上下限都是整数的数字页面上只收整数，要收小数就写 `step`
  （Temperature 是 0.1）。`check(值) -> 错误代码` 给「功能的 `normalize` 什么都收、但存下去功能就坏了」的项用：空的模型名 `empty_text`、
  不完整的地址 `bad_url`；代码对应页面文字 `form_err_<代码>`，要登记进 `render.PAGE_KEYS`。
- **和别人共用一个键的组（`Group(..., shared=True)`，2026-12-23）**：`chat` 键下还有模型服务（可能含旧版本留在内存里的明文 Key）。这一组的
  `normalize` 只给出自己那几项，所以邻居不进版本、不进审计、不从接口漏出去；`store` 只换改了的那几个键，邻居（连这个版本不认识的键）原样留着，
  存不上时把原来没有的键删回去。`not_editable` 的做法（`agent_link`、`memory_distill`）是整块换掉，只适合键下全是设置表认识的东西的时候。
  项的 `id` 不能带点号。守卫：`tests/test_settings_chat_persona_group.py`。
- **交流方式 `chat_look`（2026-12-23 从设置窗口「AI 与对话」和「外观」搬来，平铺的组）**：对话背景、图片不透明度、消息卡片不透明度、
  系统通知，四个顶层键（`pet/chat_background.py`）。磁贴收在「聊天」里（`Feature.inside="chat"`）。背景的值沿用原来的三种：
  空 / `builtin:<主题>` / 图片绝对路径；图片从页面上的「选图片…」来，副本在 `chat-backgrounds/`（最长边 2560，没有透明部分的存 JPEG），
  设置窗口时代手填的路径不搬、照用。纯色时两个不透明度变灰，因为消息卡片的透明度只在有背景图时才用得到。
  `system_notifications_enabled` 除了对话窗口，还管肥鱼藏起来时的待办提醒和「设置窗口已经开着」那几句，说明里写明了。
  守卫：`tests/test_settings_chat_look_group.py`。
- **密钥（`secret` 控件，2026-12-23，[ADR 0034](adr/0034-secrets-go-in-through-the-page.md)）**：`Setting(id, "secret", secret="<钥匙串条目>")`。
  值在系统钥匙串，不在配置里，所以 `normalize` 不给出它，`values` / `defaults` / `version` / `check_changes` 里都没有它；页面拿到的只有
  `secret: {present, tail}`。校验是 `settings_table.check_secret`（去掉首尾空白之后只许看得见的 ASCII）。守卫：`tests/test_settings_vault_group.py`。
- **磁贴上写的是探针读来的东西时（`Group(..., reprobe="win")`）**：改完一组设置默认只重画功能磁贴，不重新探测。这一组改的东西要靠探针才看得见
  （Token 的末 4 位、克隆在不在），声明 `reprobe` 就在改完之后重探那一侧。有一轮采集正在路上时不另起，图上会晚到下次打开才变。
- **存在别的键里的一项（`Setting(..., outside=(读, 写))`，2026-12-22）**：岛上的「名字」其实是当前角色的显示名（`character_aliases`），
  和右键菜单改名是同一个值，但用户要在岛这一组里找到它。`读(config)` 给值，`写(config, 值)` 只 `config.set`、不落盘；`stored` 把它凑进
  `raw`，`store` 把它摘出来、改了才写，`normalize` 照样要给出它。校验、版本、审计、存不上退回和别的项一样。只给字典存法的组用。
  守卫：`tests/test_settings_island_group.py`。
- **可选值要现问这台机器的下拉（`Setting(..., live_choices=函数)`，2026-12-22）**：「弹在哪块屏」列的是此刻接着的屏幕，声明时写不死。
  函数收这一项现在的值、返回 `((值, 显示文字), …)`，接在固定的 `choices` 后面；读和写入校验问的是同一个函数。存着的值问不到时
  （屏幕拔掉了、函数出错）仍单列一项，改别的项不会把它换掉。只给 `choice` 用，默认值必须是固定的那几个之一；函数在界面线程上跑，别做慢事。
- **功能自己会理顺写法的项（`Setting(..., tidy=函数)`，2026-12-22）**：`normalize` 把应用名存成小写、去重，提交「Slack」存下「slack」
  会被当成「被改掉了」而拒。给出 `normalize` 用的同一个理顺函数，校验就拿理顺后的值去比。只用在意思没变的改写上，
  不要拿它盖住「不合法的值换成了默认值」。守卫：`tests/test_settings_notifications.py`。
- **这台机器上没有的项（`Setting(..., available=函数)`，2026-12-20）**：同一组里有的项只在某种机器上有——全屏时隐藏、光标隐藏时
  穿透只有 Windows 有，Dock 图标只有 macOS 有，直播捕获兼容只有 Windows 的 legacy 拓扑有人读（单窗口渲染下没有消费者）。
  给那一项声明 `available`（不带参数的函数，出错按没有算）：`settings_table.shown(group)` 是这台机器上有的那些，页面只画它们，
  设置窗口跳转行的搜索别名也只收它们；硬写一个没有的项报 `unavailable`，整次不存。**值、默认值、版本仍按整组算**
  （`normalize` 给出所有键），所以同一份配置换个平台看，版本不变，不会因为少画两项就判页面过期。
  它和 `Group.available` 不是一回事：整组用不了时整组都在，灰着并写明原因；单项没有就是不画。守卫：`tests/test_settings_general_group.py`。
  - 路径类的设置（托盘图标）在页面上是文本框，填完整路径（要系统对话框的，照灵动岛图标的 `pick_island_icon` 做）。设置表不碰文件，路径用不了不拒，
    运行时自己回落（托盘回到角色头像），说明里写明。
  - 子宠的设置页（`config-slot-N.json`）上也不再有置顶、全屏时隐藏、光标隐藏时穿透：单窗口渲染下这三项读的本来就是主配置，
    跳转行带去的也是主配置那一组。
- **平铺的组（`Group(..., flat=True)`，2026-12-20）**：一组设置不在某个顶层键下的字典里，而是每一项就是 config.json 的一个
  顶层键（`id` = 键名，`config_key` 留空）。设置窗口里余下的域（常规、桌面组件、互动、肥鱼）几乎全是这种键（桌面组件除外）；
  有了它，搬一个域**不用先做配置迁移**——键名不变，读这些键的功能代码一行不动，旧配置原样可用。
  - 读：`settings_table.stored(group, config)` 把这一组自己的顶层键凑成一个字典交给 `normalize`（键的名单 = `normalize({})` 给出的那些）；
    写：`settings_table.store(group, config, 新值, 改了的项)` 只 `config.set` 改了的那几个顶层键——同组里没改的、别的顶层键一个字不碰
    （设置窗口是另一个进程，它刚存的别的键不会被盖掉）。别处不用知道一组是哪种存法：`settings_api` 和动作只调这两个函数。
  - 它的 `normalize` 收、给的都是「顶层键 → 存下去的值」，要单独写一个（`voice_chime.normalize_settings`、`general_settings.normalize_settings`），不要拿运行时那个把值解析成集合 / 元组的读法来充数。
  - 功能磁贴要写明 `Feature.settings_group`（没有「那一个配置键」可以按键找）。
  - 守卫：`tests/test_settings_flat_groups.py`——每个平铺的键都是 `Config` 白名单里的键、表里的默认值等于配置的默认值；
    没有哪个顶层键在两组里都能改；写入只动改了的键。
  - `depends_on` 只能指一个开关，或一个有空串选项的下拉（空串 = 没有，对话背景的「纯色」就是）。别的下拉不行：「自定义时间点只在频率选了自定义时才用」这种依赖下拉的关系表达不了，写在那一项的说明里。
  **一组在设置窗口里本来就没有控件、只在右键菜单里的**（会话小鱼那几项），搬的是菜单：开关留在菜单，选值的子菜单换成一条
  「会话小鱼设置…」跳到页面。`dsh` 在五组里都是 `not_editable`（DSH 菜单项已下线）；
  提示音那一组每个时刻两项——开关、「用哪个声音」（`choice_or_text`：内置几个用 `labels` 配文字，自填就是音频文件路径）——
  「用哪个声音」带 `action="preview_sound"`，页面上多一个「试听」按钮（动作，不是设置；见[配置全景](config-panorama.md)「动作：设置项旁边的「试听」」）。
  搬来的组在图上要有一块磁贴；如果它只通到这组设置、没有连线，`features.FEATURES` 那一行写 `inside="settings"`，收进「大肥鱼设置」。
  一项设置要带动作按钮时，`Setting.action` 写 `settings_table.ACTIONS` 里的名字，处理器在 `pet/panorama/actions.py` 登记；
  `custom_agents`（自定义联动 Agent 的 `{key, name, path}` 列表）2026-11-20 起在「本机联动」组里用 `records` 控件改，存了就
  热生效（`AgentLinkManager.apply_config` → `_sync_custom_agents`：新增的建、删掉的停并移除、改了路径的重建、只改名的换名），
  开不开仍在右键菜单「Agent 联动 → 自定义联动 Agent」。
- `tests/test_settings_table.py` 是守卫：功能的 `normalize` 多给出一个键，却既没在表里声明、也没写进那一组的 `not_editable`
  说明为什么不给改，测试就红；表里的每个可选值存下去再读回来必须还是它；每一项在两张字表里都得有标题。
- 文字不抄第二份：从设置窗口搬过去的项直接沿用原来的文案键（`Setting.text` / `.hint`），只有新出现的才用
  `settings.<组>.<id>` 这个默认的键。
- 版本（`settings_table.version`）是一组**生效值**的指纹，写入链路拿它判断「页面看到的值是不是旧了」。`not_editable` 的键不算进去
  （2026-12-22）：页面上看不到它们，写入又是合进盘上最新的那一份——灵动岛拖一下位置就变，不能因此把用户刚点的那一下判成过期。

新增一级能力域还要证明：它代表长期独立的用户目标，预计至少有两个稳定设置组，且放进现有域会显著降低可发现性。
平台名称、代码模块和短期功能品牌不能单独构成能力域。

### 准出：修改设置页何时可交付

- **§1 契约**
  - 归属、文案、默认值、依赖、能力条件、披露层级和保存语义均已评审。
  - 配置向前 / 向后迁移可解释；**旧 key、旧入口和搜索别名有明确去向**。
  - 失败时有默认值、回滚或安全入口，不会让用户无法重新打开设置或退出应用。
- **§2 TDD**
  - 每个行为切片先有能因缺少该行为而失败的 focused test，再以最小实现转绿。
  - 纯规则从公开领域 seam 测；Qt 行为从设置窗口或实际菜单 seam 测，不断言私有调用顺序。
  - 至少覆盖默认值、持久化 round trip、迁移、依赖、平台 capability matrix、搜索 / 深链、保存策略和恢复路径。
  - 相关测试通过；要不要跑全量按 `AGENTS.md` 的风险门定（动了配置迁移、共享模型、平台分支的要跑）；`git diff --check` 通过。
- **§3 布局与可访问性**
  - `compact / standard / wide` 内容宽度下无裁切、遮挡、不可达控件或错误滚动。
  - 系统字体、放大字体、中英文长文案和 High DPI 下按字体度量增高或换行。
  - Tab 顺序、键盘操作、可见焦点、accessible name / description 和焦点恢复可用。
  - 明暗主题下文字、边界、禁用态、hover / pressed / focus 状态可辨认。
  - 动效有明确用途、可中断并尊重系统 reduced-motion；设置表单不用破坏阅读顺序的瀑布流。
- **§4 跨平台**
  - macOS、Windows、Linux 共享 setting ID、默认值、依赖和保存语义。
  - **永久不支持的能力不创建控件；暂不可用的能力保留并解释原因。**
  - capability fake 覆盖三端组合；至少在当前可用平台完成真实 GUI 验收。
  - 交付说明区分「真实平台已验证」和「模型 / CI 已覆盖」，不推断未执行的平台结果。
- **§5 视觉与文档**
  - 受影响页面和菜单有代表性截图：默认、长文本、窄宽度、平台条件、错误 / 禁用态。
  - 实时预览与最终呈现用同一模型，不维护演示专用副本。
  - 改变 Shared UX Contract、Settings System 或 Menu Action Model 时更新 `CONTEXT.md`；只有长期且非显然的工程约束才进 agent 文档。

## 设计取舍

- **倾斜用 painter 变换，不用 `QGraphicsView`**：要的只是「压一下」的反馈，变换不改布局和命中；真 3D 得把控件搬进场景。
- **换控件不换接口**：手风琴沿用旧标签容器的 API，模型服务列表沿用下拉框的方法名——搜索深链、增删改 / 保存逻辑和既有用例都不用动。
- **托盘图标不做缓存、不复制文件**：配置变更不频繁，缓存要处理「文件被替换」；原文件挪走后回到默认是有意的退路。
- **有意没做**：系统 reduced-motion 探测（Qt 没有现成 API，倾斜只有几度且不自动运动）；Metro 的全大写标题和动态磁贴；
  托盘图标「居中裁成方形」；旧版菜单不画软阴影。

## 外部格式依赖

升级 Qt / PySide 后先核对这几条：

- **Windows 分层窗口的判定**（Qt Windows 平台插件 `setWindowLayered`）：只有「surface 带 alpha 且 `FramelessWindowHint`」或「窗口不透明度 < 1」
  才有 `WS_EX_LAYERED`。`QMenu` 是 `Qt.Popup`，没有 Frameless 位，所以只在菜单淡入（不透明度 0 → 1）期间是分层窗口；
  淡入一结束分层被摘掉，圆角外的透明像素合成成黑色。菜单若换成 OpenGL / RHI 表面，分层路径不同，要重新验证。
- **`CS_DROPSHADOW`**：Windows 给弹窗窗口类加的系统阴影只会按窗口矩形画，跟不了圆角，所以要 `NoDropShadowWindowHint` 后自画。
- **PySide 6.12 的 `setWindowFlag(NoDropShadowWindowHint, True)` 不生效**（`windowFlags()` 里没有这一位），要用
  `setWindowFlags(flags | hint)`；Frameless 位用 `setWindowFlag` 正常。
- **`QLockFile.getLockInfo()` 的返回形状**随绑定版本不同（有的第一项是「成功与否」），`settings_process_pid` 两种都处理了。
- Windows 托盘最终显示多大由系统定（通常 16–32px），自定义图标只能填满那个方格，不能让方格变大。

## 排障

| 症状 | 原因 / 先查什么 |
|---|---|
| 改了设置页代码，窗口还是旧样子 | 旧的设置进程还开着（它跑的是拉起时的代码），关掉重开；重启肥鱼时别顺手杀掉带 `--settings` 的进程，里面可能有没保存的改动。肥鱼启动时发现设置窗口已经开着会弹通知提醒这件事 |
| 设置窗口里有一节只剩「到配置全景里改」 | 那一组搬到配置全景了（ADR 0014），只在页面上改；按钮打开配置全景并翻到那一组 |
| 新设置项存得进、读不回 | 键没进 `Config.reload()` 白名单；跑 `tests/test_config_schema.py` |
| 新加的行出现在「自动化与联动 → 待分类」 | `_rebuild_domain_navigation` 里没 `claim` |
| 用户说「API Key 没存上」 | 先查钥匙串条目 `provider/<id>` 在不在：Key 不进配置文件，清空输入框也不会删它 |
| 菜单圆角外四个黑角 | 窗口在淡入后不是分层窗口了：查 `windowFlags()` 有没有 `FramelessWindowHint`。**要等淡入结束（≥ 200ms）再抓屏**，刚弹出时永远看不到；关淡入动画、DWM 圆角偏好都没用 |
| 圆角外一圈直角阴影 | 系统阴影没关掉：查 `NoDropShadowWindowHint`（注意上面 PySide 的坑） |
| 再点「肥鱼设置」只弹通知、窗没上来 | 前置失败的退路：前台是权限更高的窗、非 Windows，或没找到带标题的窗；日志里有「设置窗口没能调到前台」 |
| 自定义托盘图标一闪又变回角色头像 | 首帧轮询把它顶掉了：`_refresh_tray_icon_once()` 没先问自定义图片 |
| 托盘图标看着太小 | 角色不是方的，等比缩进方格后只占 29%～52% 面积；换一张接近方形的自定义图 |
| 删掉的菜单项在编辑器里显示「此平台不可用」 | id 没进 `_MENU_LAYOUT_DROPPED_ACTIONS` |
| 英文界面里某个子菜单名还是中文 | 用户旧编排里存的是更早的模板原名：把那个旧名加进 `SUBMENU_LABEL_KEYS` 的原名元组 |
| 离屏截图里文字全是方块 | 离屏平台没有中文字体，只能核布局与配色；要看字用 `QT_QPA_PLATFORM=windows` 跑 `scripts/capture_settings_pages.py` / `capture_context_menu.py` |
| 歌词提示让用户去「音乐 → 歌词对齐」 | 那个菜单已下线，提示文案（`lyrics.ui.player_doesn_t_report_playback`）没跟着改；只在播放器不上报进度时出现 |
