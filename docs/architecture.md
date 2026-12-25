# 架构与红线

> 进程里有哪些对象、多屏怎么分工，见 [`AGENTS.md`](../AGENTS.md) 的 Project shape（那是唯一的一份）。
> 本文记的是它没写的部分：分层、由测试守着的红线、Qt 生命周期规则、Windows 关机时的派生闸门。

## 分层与依赖方向

| 层 | 放什么 | 约束 |
|---|---|---|
| 纯逻辑 | 不需要界面就能测的函数与数据：`collision.py`、`physics.py`、`sprite_collision.py`、`voice_chime.py`、各功能的 `*_run.py` / 解析模块 | 不 import Qt（例外：`speech_bubble_text.py` 要按字体量行宽，只用 `QtCore` / `QtGui` 的值类型）；网络库、`edge_tts` 这类重依赖也不进这一层 |
| 服务 | 调度、线程、IO、播放：`voice_chime_service.py`、`agent_link.py`、`todo_reminder.py`、各 `*_service.py` | Qt 惰性导入；不继承 `QObject` 的服务由 `AppShell` 持有引用，否则会被回收 |
| 界面 | 窗口、设置、菜单、气泡、岛：`overlay_shell.py`（外壳；按主题分在 `overlay_fish / _bubbles / _self_talk / _slot_settings / _effects / _tray / _screen_events.py`，都是没有状态的 Mixin）、`modern_settings_dialog.py`、`context_menus/`、`island*.py` | 跨线程只经 queued 信号回 GUI 线程 |

新功能按这三层各放一个模块（参照 `voice_chime.py` / `voice_chime_service.py`；设置不再写 Qt 页面，在
`settings_table.py` 里声明一组，见[设置与右键菜单](settings-and-menu.md)的「设置变更门禁」），纯逻辑层先写先测。

## 红线（`tests/test_architecture.py` 守着）

| 红线 | 违反时怎么办 |
|---|---|
| 纯逻辑模块源码里不出现 `PySide6` | 把 Qt 相关的部分挪到服务层 |
| 已退役的模块（多进程多宠、一鱼一窗）不存在、不被 import | 不要复活；所有肥鱼都是合成窗里的 sprite |
| `app.py` / `agent_link.py` / `context_menus/` 不访问 `win._xxx` | 在 `OverlayShell` 上加公开方法 |
| `modern_settings_dialog.py` 模块顶层不 import `pet.chat.*` | 延迟到函数里 import（为无聊天变体留的，见 [上游](upstream.md)） |
| `settings_widgets.py`、`settings_styles*.qss` 不能存在却没人引用 | 删掉或接上 |
| `modern_settings_dialog.py` 行数只降不涨 | 新设置进配置全景（[ADR 0014](adr/0014-panorama-becomes-the-console.md)），不进这个文件 |

不要靠压行宽、合并语句、删注释把行数塞回预算。预算是**组合性质**：两个各自合规的 PR 合到一起可能越线，合并前先算一遍
（见[开发指南](development.md)的合并一节）。

## 配置键、菜单项、设置行的登记

这几处都是「漏一处测试就红」的刻意设计：

- **新增顶层配置键**要改三处：`pet/config.py` 的默认值字典、`Config.reload()` 的白名单、
  `tests/test_config_schema.py` 的两个快照。白名单里没有的键，保存后读不回来。
  `version` / `agent_link` / `chat` 走各自的合并路径，不进普通白名单。
  详见 [配置与数据](config-and-data.md)。
- **新增右键菜单项**要同步四处：`context_menus/registry.py` 的动作、`menu_templates/modern-default-v1.json`
  的节点、`tests/test_menu_layout.py`、`tests/test_desktop_pet_features.py` 的期望标签。
  详见 [设置与右键菜单](settings-and-menu.md)。
- **新增一种落盘数据**（数据目录里一个新文件或新目录，或者往别处写一个新文件）要在 `pet/data_stores.py` 的 `STORES`
  里登记一项，并回答「硬盘没了它从哪回来」；不是我们的数据（别家程序的文件、随包资源）就加进 `NOT_STORES` 写明是什么。
  `tests/test_data_stores.py` 扫源码里的文件名字面量，漏了就红。两张字表里各补三句话
  （`stores.<id>.name` / `.holds` / `.why`）；用了一个新的根，还要在 `pet/panorama/places.py` 里说它画在配置全景的哪里。
  详见 [配置与数据](config-and-data.md) 的「存储表」。
- **给一个已经搬到配置全景的功能加设置项**（登记在案的组见该文件的 `GROUPS`）要在 `pet/settings_table.py` 那一组里声明一个
  `Setting`，或者写进那一组的 `not_editable` 说明为什么不给改。`tests/test_settings_table.py` 拿功能的 `normalize({})`
  对表，漏了就红。详见 [设置与右键菜单](settings-and-menu.md) 的「准入记录」。
- **设置页控件必须包在 `SettingRow` 里**。域聚合用 `findChildren(SettingRow)` 收集再搬进共享卡片，
  页面自己布局里的普通控件（包括按钮）搬不过去，会直接消失。行的键在 `objectName`（`settingRow_<key>`）。

## Qt 生命周期

- **跨线程只发 queued 信号**，接收者是 GUI 线程的 `QObject`。后台线程里不碰任何 `QWidget` / `QMediaPlayer`；
  跨线程 `QTimer.singleShot(0, app, callable)` 是 PySide6 的已知危险用法，不要用。
- **`destroyed` 的清理回调用不带接收者的 lambda**。对象在 C++ 侧被删时，它自己 bound-method 形式的
  `destroyed` 槽不会被调用。
- **`PetSpeechBubble` 没有 Qt 父对象**，是独立的 Tool 窗口，由创建它的宿主负责断开信号、`dismiss()` / `close()`，
  并在 GUI 线程用 `shiboken6.delete()` 同步销毁。留给 `DeferredDelete` 队列的话，会在不相干的时刻被冲刷出来。
- **右键菜单**生产路径用真实的 `QMenu.exec()`；测试替换 `_exec_context_menu()` 这个 Python 层 seam，
  不去 monkeypatch PySide 的 C++ 方法。
- 无界面（offscreen）测试发现不了线程和时序类回归。动了线程或生命周期的改动要在真机上跑一遍。

## 一个 tick 与一次重绘

全部肥鱼共用一个 `TickDriver`（`pet/tick_driver.py`）。每个 tick 的顺序固定：行为（掷骰、走动）→ 碰撞 → 抛掷物理 →
附加控制器（边缘探头等）→ 每个窗口逐只 `advance()` 并上报脏区。

tick 的间隔按有没有事可做分四档（`pet/tick_governor.py`）：

| 档 | 什么时候 | 间隔 |
|---|---|---|
| T0 | 有看得见的鱼在动、被拖、被抛，或刚有过输入 | 按屏幕刷新率（144 Hz 是 7 ms） |
| T1 | 没有鱼在动，但动画在播 | 接电源时同 T0，用电池时 42 ms |
| T2 | 什么都没在动 | 250 ms |
| T3 | 窗口或全部肥鱼看不见 | 1000 ms，不跑仿真 |

升档立刻生效，降档要连续安静 800 ms。藏起来的鱼照常走动，但不会让 tick 留在 T0。

- **动画换帧不等 tick**：素材到了新一帧就直接报脏重绘，所以降档不掉动画帧率。tick 只管位置。
- **在 tick 之外移动一条鱼**要走 `PetSprite.set_pos()`：它会报旧位置和新位置两块脏区，并把 tick 叫回 T0（藏起来的鱼除外）。
- **一帧的成品图**（缩放、镜像、按屏幕 DPR）只在换帧、换大小、换朝向或换 DPR 时重做；画和点击命中用同一份。
- **暂停播放有两个互不相干的原因**：藏起 / 锁屏（`pause_clip` / `resume_clip`）和会话鱼冻结（`set_frozen`）。两个都解除了才接着播。

## 后台可选服务的写法

工作简报、Slack 关注、工作笔记、个人助理、知识库同步、记忆蒸馏、配置备份都是同一个模子：

- GUI 线程里一个 `QTimer` 定期 `check()`，**每次重新读配置**。所以设置保存后最迟一个周期生效，不需要「设置改了」的通知。
- 真要干活时起 daemon 线程，结果经信号排队回 GUI 线程落盘。
- 一个代数计数器（`_generation`）只在 `stop()` 时加一，晚到的结果作废；「忙」按任务各自记。一个服务里多种任务共用
  「每次启动就加一」的计数器，两个任务一交叠，先起的结果会被当成过期丢掉、忙标记永远不清。
- 阻塞函数、线程、时钟、「人在不在」都可注入，测试里换成同步的假函数。
- 启动后的第一次检查是错开的（简报 20 秒、个人助理 25 秒、笔记 30 秒、蒸馏 40 秒、配置备份 60 秒、
  Slack 关注 90 秒）。新加的服务别挤在同一秒。
- 接线失败不阻断启动：`AppShell._start_*` 一律兜住异常、记日志后继续。

## Windows 上几条通用的坑

- **从不激活的置顶窗口被盖住后不会自己回来。** 灵动岛、通知卡片都靠周期性重申置顶。新做任何不抢焦点的置顶窗口都要带上，
  并把自家窗口排除在「被盖住」之外，否则两扇窗会轮流把对方压下去。
- **`SHQueryUserNotificationState` 的 2（忙）不能当全屏用**：最大化的 Electron 窗口、本进程自己的 overlay 合成窗都会让它报 2。
  只认 3（D3D 全屏）和 4（演示模式）。它也不反映「勿扰」。
- **样式表的 `font-family` 只写一个覆盖中文的字体族。** 多族列表或覆盖不了中文的族，会让 Qt 为了回退枚举整个字体库，
  常驻内存多几十到一百多 MB。首次画 emoji 同理（加载彩色字体栈约 +33 MB），小图标自己画线条。
- **不要改进程共享的 `ctypes.windll.user32` 的 `argtypes` / `restype`**，别处按 int 用它。需要按指针收窗口句柄时另起一份
  `ctypes.WinDLL("user32")`。
- **半透明的层叠窗口不要逐帧 `setGeometry` 做动画**：DWM 会先拿旧位图在新位置合成一帧。窗口一次到位，用遮罩揭示。
- **没有选择器的样式表会继承给子控件上建的 `QMenu`**。透明容器里弹的菜单要自己套样式。
- **菜单图标的线程规则**：后台线程只解码成 `QImage`，`QPixmap` 和 `QAction` 的更新回 GUI 线程；不要对正在显示的可滚动菜单
  连续 `setIcon()`。

## 会话结束冻结（Windows 关机 / 注销）

**问题**：Windows 关机时先发 `WM_QUERYENDSESSION`，随后拆登录会话。这之后再 `CreateProcess` 出来的进程
DLL 初始化失败，系统弹「应用程序无法正常启动 (0xc0000142)」并卡住关机。肥鱼的动画链随时可能起一个
ffmpeg 取帧进程，撞上的概率接近 100%。

**规则**：收到会话结束通知后，**不再派生任何 ffmpeg 进程**，已有的 reader 停掉。

**关机可以被取消**：`WM_QUERYENDSESSION` 只是询问；别的程序拦下时，随后的 `WM_ENDSESSION` 带 `wParam=0`。
这时放开闸门、把停掉的动画和 tick 接回来、重排被打断的帧序列转换、把单实例锁拿回来（2026-12-24 起；以前会一直冻到重启肥鱼）。

| 部件 | 位置 | 要点 |
|---|---|---|
| 闸门 | `pet/webm_clip.py`：`session_ending()` / `set_session_ending()` | 派生路径全部先查它：播放 reader、首帧预解码、元数据探测、ffmpeg 可执行文件探测、菜单缩略图取帧、帧序列供给。`start()` 返回 `False`，复用「启动被拒」的既有降级 |
| 预热 | `pet/library.py`：`stop_all_clips()` | 关机时只 `stop()`，不 join、不登记孤儿 |
| 探测 | `pet/session_watcher.py` | 应用级原生事件过滤器抓 `WM_QUERYENDSESSION` / `WM_ENDSESSION`，Qt 的 `commitDataRequest` 兜底（普通退出不走这条路）。只读 `MSG` 的 `message` 字段，命中才解引用。全进程只装一个，由 `OverlayShell` 持有。恒返回 `(False, 0)`：只观测，不拦关机。同一个过滤器还处理锁屏 / 解锁和挂起 / 恢复 |
| 肥鱼 | `OverlayShell._on_session_end()` / `_on_session_resumed()` | 停掉主库和每只肥鱼自己那份素材库的全部 clip，停 tick，发 `session_ending`；取消时反过来，发 `session_resumed` |
| 应用外壳 | `AppShell._on_session_end()` / `_on_session_resumed()` | 放开 / 收回单实例锁 |

- 关机时**不做**会话保存、写盘、解锁：既不必要，又拖长清理窗口。
- **新增任何 ffmpeg 派生点必须放在闸门里。** `tests/test_session_end_ffmpeg_guard.py` 按源码检查
  `webm_clip.py` 和 `animation_thumbnail.py`；写在别的文件里的它看不到，要把那个文件加进清单。
- 闸门只管 ffmpeg。别处派生的进程（联动、启动器）理论上有同样的问题，出现同类报告时按同一个闸门收编。
- 真机验收：起肥鱼后运行 `python scripts/verify_session_end_shutdown.py`（投递与系统关机同号的消息，
  断言日志里出现停止记录、之后没有新的 ffmpeg 进程），再真的注销一次。
