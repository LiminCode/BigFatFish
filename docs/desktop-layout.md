# 桌面布局

> Windows 11 重启后留下虚拟桌面本身、名字和壁纸，却不记得哪个窗口在哪个桌面：重新打开的窗口全落在第一个桌面。
> 肥鱼按用户写的规则把窗口放回去。让 Windows 自己重新打开程序是系统的事（设置 → 帐户 → 登录选项 →「自动保存我的可重启应用」），
> 这个功能只管**放**。决定见 [ADR 0027](adr/0027-desktop-layout-vendors-a-csharp-helper.md)。

## 模块

| 文件 | 职责 |
|---|---|
| `pet/desktop_layout.py` | 纯逻辑：配置归一化、规则匹配、窗口归属、一次恢复的计划、保存布局（起草规则）、提醒、启动后的监视步进 |
| `pet/desktop_layout_backend.py` | Windows 一侧：读窗口 / 桌面（公开接口）、编译并调用帮手（挪 / 钉 / 建桌面 / 改名） |
| `pet/desktop_layout_service.py` | Qt 侧：三件事在后台线程跑、结果排队回界面线程、启动后的监视节拍 |
| `pet/desktop_layout_ui.py` | 控制器（壳上的 `desktop_layout`）：写配置、气泡、开配置全景那一组；配置全景的两个动作处理器 |
| `tools/virtual_desktop/` | 抄来的 MScholtes/VirtualDesktop（MIT）C# 源码、许可证、手动编译脚本 |

入口：右键菜单「桌面布局 ▸ 保存当前布局 / 立即恢复 / 设置…」；配置全景「大肥鱼」框里的「桌面布局」磁贴（详情里同样三个动作、
规则数和提醒、每次恢复的历史条）；设置组 `desktop_layout`（只在配置全景上改，ADR 0014）。

## 配置（`desktop_layout`）

`restore_on_startup`（默认开，没有规则时什么都不做）、`watch_minutes`（1–30，默认 5）、`launch_missing`（默认关）、
`desktops`（名字表，第几行就是第几个桌面）、`rules`（每条五个字符串字段：`desktop` / `process` / `title` / `vscode_uri` / `launch`）。
整份配置随配置备份进私有仓库；帮手的编译结果是缓存（存储表 `desktop_layout_helper`），删了下次重编。

## 机制与不变量

- **匹配**：进程名（不带 `.exe`、不分大小写）+ 标题关键字（空 = 任何标题；小写的 `re:` 开头是正则；否则子串，不分大小写）。
  **第一条认得出的规则说了算**，认不出的窗口不动。桌面写 `*` = 钉在所有桌面。
- **VS Code 按前缀认**：用户的 `window.title` 是 `${rootName}${separator}${activeEditorShort}`，标题以工作区名开头，远程窗口在连上
  WSL 之前就有 `<名字> [WSL: …]`。规则关键字是工作区名，标题等于它、或以 `<名字> [` / `<名字> - ` 开头才算——`acme` 和
  `acme-dev` 不会互认。没有工作区的窗口（`Welcome`）不起草、也不会被认。
- **一模一样的几条规则**（同进程、同关键字、同地址）一条只认一个窗口：已经在某条规则那个桌面上的先归它（两个终端不会对调），
  其余按出现的先后分；多出来的归第一条。
- **保存当前布局**：读此刻的窗口、桌面名字和 VS Code 的 `storage.json`（`windowsState.lastActiveWindow` / `openedWindows[]`：
  `folder` 或 `workspaceIdentifier.configURIPath`，后者标题里叫 `<文件名> (Workspace)`；读法在 `pet/vscode_state.py`，没存过的工作区
  不记地址，关掉就没了）。认得出的窗口只改它那条规则的「放哪」，关键字和启动命令留着；没开着的程序的规则不动，只有它要的桌面在 Windows 里
  改了名时跟着改；认不出的起草一条加在最后。起草：VS Code → 工作区名（先按它自己的清单认）+ 完整地址；浏览器 → 当前标签页标题（去掉 ` - Google Chrome`）；
  钉住的、而且这个进程的窗口全钉住了（Slack）→ 只写进程名；其余 → 整个标题。只写进程名的规则会把这个进程以后的每个窗口都挪走，
  所以只有「全钉住」才这样写（一个 Chrome 用户配置被钉、另一个没有时，钉住的那条带标题）。「从当前窗口添加」只加不改。
- **立即恢复**：先补齐桌面（少了的建、名字不同的改；名字表里写「桌面 N」这种默认名的不改名），再按计划挪、钉，最后用公开接口
  再读一遍核对，没挪成的报「挪不动」。只挪窗口，**不启动程序**。
- **启动后恢复**：肥鱼起来 5 秒后开始，每 3 秒读一次窗口，看 `watch_minutes` 分钟。窗口冒出来一个放一个；一个窗口认过一次就不再管，
  之后用户自己挪走不会被抢回来；认不出的下一轮再看（标题可能还没定）。`launch_missing` 开着时，启动 90 秒后还一个窗口都没认到的规则，
  有 `vscode_uri` 的用 `code --folder-uri`（`.code-workspace` 用 `--file-uri`）打开，有 `launch` 的跑它，各一次。整段记一行运行记录。
- **线程**：读窗口、起帮手、起程序都在 daemon 线程；Qt 对象只在界面线程上，结果经 `_done` 排队信号回来。同一时刻只做一件事，
  监视的一拍撞上就跳过。Windows 正在关机 / 注销时不起帮手（「会话结束冻结」）。

## 读和写分开

- **读全走公开接口**：`EnumWindows`（可见、没有所有者、不是工具窗口、有标题；被系统因「在别的桌面」而藏起来的照样要，
  `DWMWA_CLOAKED` 只容许 `DWM_CLOAKED_SHELL`）；公开 COM `IVirtualDesktopManager::GetWindowDesktopId`（ctypes 调虚表第 4 项，
  每次读在自己的线程上建、用完释放）；注册表 `HKCU\…\Explorer\VirtualDesktops` 的 `VirtualDesktopIDs` 和 `Desktops\{GUID}\Name`。
  钉住的窗口 `GetWindowDesktopId` 回 `bb64d5b7-…`（按程序钉）或 `c2ddea68-…`（按窗口钉）。
- **写靠帮手**：公开的 `MoveWindowToDesktop` 只能挪自己进程的窗口。帮手第一次用时由系统自带的 .NET Framework `csc.exe` 编译到
  `%APPDATA%\big-fat-fish\desktop-layout\VirtualDesktop-<源码指纹>.exe`，一次调用串好几步（`/q /co /gd:2 /mwh:<句柄> …`）。
  它的退出码是「最后一步的结果」，不当成功与否，成没成一律事后用公开接口核对。
- **降级**：帮手数出来的桌面个数和注册表对不上（内部 COM 的 GUID 随 Windows 版本变，对不上时它会崩或数错）= 这台 Windows 挪不了：
  恢复停着、冒一句「这个 Windows 版本还不支持挪窗口」（手点的每次都说，启动后的监视一次运行只说一回）、运行记录记 `skipped`；保存照常。
  没试成的不记着，下一次恢复时再试（刚登录时系统可能还没就绪）。编译先落在 `.partial.exe`，成了才改成正式的名字。任何失败都不往外抛。

## 已知的弱点

- Chrome 标题跟着当前标签页变：换了标签页就认不出，留在第一个桌面。磁贴上有提醒；办法是不同用途用不同的 Chrome 用户，或固定第一个标签页。
- 两个都叫 `Ubuntu-24.04` 的终端按出现的先后分；给标签页起不同的标题更稳。
- 两个同名工作区（不同路径的 `api`）标题里分不出来：磁贴上有提醒；把 VS Code 的 `window.title` 改成带 `${folderPath}`，关键字写 `re:` 加完整路径。

## 排障

- 「挪不了」：看 `pet-<pid>.log` 里「桌面布局：这台 Windows 上挪不了窗口（helper counted …）」。手动编译 `tools/virtual_desktop/build.bat`，
  跑 `VirtualDesktop.exe /List`：报错就是内部接口变了，等上游出新版本的源码再换（换源码 = 换指纹，自动重编）。
- 某个窗口总认不出：配置全景的规则表里看关键字，对照任务栏上那个窗口此刻的完整标题；VS Code 看标题是不是以工作区名开头。
- 实测（2026-11-30，Win11 Insider 26300，4 个桌面、21 个窗口）：读一次窗口 40 ms；编译 + 探测 0.3 秒；一次挪 70 ms。
