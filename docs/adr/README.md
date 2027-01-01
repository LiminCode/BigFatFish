# 决策记录（ADR）

一份 ADR 记一个**长期有效的决定**：当时面对什么、选了什么、因此要承担什么。它回答的是
「为什么是这样」，不是「怎么用」（怎么用在上一层的主题文档里）。

## 什么时候写

日常 PR 不写 ADR：三份交付证据写在 PR 描述里，机制变了就改对应的主题文档。
PR 满足下面**任意一条**才新增一份 ADR：

1. **新的功能域**：新增一个窗口、一条后台任务、一个外部集成，或者一个新的包 / 一组成套的模块。
2. **架构边界变了**：进程或线程模型、数据落盘的格式或位置、跨进程 / 跨账号的通道、对外协议。
3. **一个将来有人会想推翻的取舍**：两条都走得通的路选了一条，或者有意不做某件看起来该做的事。
4. **下线**：删掉一个功能、入口或一类代码，尤其是有意留下了一部分的时候。

修 bug、打磨界面、改文案、加一个小设置项，都不算。拿不准时问一句：
「半年后有人看到这段代码想改回去，他需要知道什么？」答案超过三句话就写。

## 怎么写

- 文件名 `NNNN-<英文短横线小写>.md`，编号顺延，不复用。
- 三节，标题逐字：`## 背景`、`## 决定`、`## 后果`。整份 60 行以内。
- 写决定当时成立的事实和理由，不写实现细节（那些会变，放主题文档）。
- 决定被推翻时不删旧的：新写一份，在旧的顶部加一行「已被 NNNN 取代」。
- 新增后在下面的表里登记一行（`tests/test_pr_report_discipline.py` 会检查）。

模板：

```markdown
# NNNN：<一句话说出决定>

日期：YYYY-MM-DD

## 背景

当时的问题和约束。

## 决定

选了什么。列出考虑过又没选的路，各一句为什么。

## 后果

因此变容易的事、变难的事、以后改代码时要守住的线。
```

## 索引

| 编号 | 决定 |
|---|---|
| [0001](0001-run-from-source-only.md) | 只从源码运行，不打包、不发版 |
| [0002](0002-cherry-pick-from-upstream.md) | 上游的改动只挑拣，不整体合并 |
| [0003](0003-two-accounts-two-channels.md) | 两个账号各走各的通道，内容不互通 |
| [0004](0004-launch-claude-do-not-forward.md) | 外部的 Claude 只一键拉起，不转发对话 |
| [0005](0005-a-fish-is-an-open-conversation.md) | 一只会话小鱼就是一个开着的对话 |
| [0006](0006-writing-hooks-needs-consent.md) | 往 Claude Code 的设置里写 hooks，每次都要用户同意 |
| [0007](0007-read-foreign-formats-read-only.md) | 读别家程序的内部格式时只读，读不到就少一条线索 |
| [0008](0008-durable-config-and-private-backup.md) | 配置写盘要刷盘并留一份完好副本；备份只进用户自己的私有仓库 |
| [0009](0009-memory-distill-entries-are-the-truth.md) | 记忆蒸馏以条目库为唯一真相，每条都由人审核 |
| [0010](0010-wsl-through-wsl-exe.md) | WSL 里的东西经 `wsl.exe` 探测和写，不吵醒没在运行的发行版 |
| [0011](0011-settings-is-a-separate-process.md) | 设置窗口是独立的单实例进程 |
| [0012](0012-retire-the-entry-keep-the-code.md) | 下线一个功能时只摘入口，能力代码和配置键留着 |
| [0013](0013-evidence-in-pr-decisions-in-adr.md) | 交付证据写在 PR 描述里，仓库里只留主题文档、变更记录和 ADR |
| [0014](0014-panorama-becomes-the-console.md) | 配置全景长成主控制台，设置逐步从 Qt 窗口搬到网页，经本机回环服务读写 |
| [0015](0015-private-repos-are-home.md) | 私有仓库是数据的家，本机磁盘只是缓存；每种落盘数据都要登记从哪恢复 |
| [0016](0016-drop-screen-watching-and-file-interpret.md) | 看屏幕和拖文件解读整个删掉，不按 0012 只摘入口 |
| [0017](0017-drop-quick-launch-and-tools-help.md) | 右键菜单的「快捷启动」和「工具与帮助」整个删掉 |
| [0018](0018-content-pages-move-to-the-browser.md) | 生成出来的内容也在浏览器里读，从工作简报开始；Qt 的简报窗口等别的页搬完再删 |
| [0019](0019-run-journal-and-git-are-the-timeline.md) | 时间轴有两本账：肥鱼做的事记运行记录，仓库里的事问 git，靠提交号对上 |
| [0020](0020-vault-sync-never-picks-a-side.md) | 知识库同步不自动选边，没人点头不提交大动作 |
| [0021](0021-captures-land-one-file-each.md) | 随手记一条一个文件；整理的规矩只有一份，在私有库里 |
| [0022](0022-panorama-service-stays-up.md) | 配置全景的本机服务跟着肥鱼起停，端口和令牌跨重启保留；页面断了自己重连 |
| [0023](0023-the-board-lists-conversations-not-processes.md) | 会话看板按对话记录列，不按进程列；清点的记号只存在肥鱼这边，对话又被用了就自己作废 |
| [0024](0024-speech-has-a-paid-source-and-a-free-fallback.md) | 语音合成可以选付费来源（MiniMax），免费的 edge-tts 留作退路；密钥只在系统钥匙串里 |
| [0025](0025-long-form-reading.md) | 长材料朗读：肥鱼自己生成的音频（复习笔记）它自己管容量，用户特意生成的（朗读库）永远不自动删；每次合成都由用户点 |
| [0026](0026-waiting-for-a-reply-is-read-from-the-record.md) | 「等你回复」到用户回话为止（看过不算回了），重启后按对话记录认；恢复出来的不念，只当「下一个」的候选 |
| [0027](0027-desktop-layout-vendors-a-csharp-helper.md) | 桌面布局读窗口走公开接口，挪别的程序的窗口靠抄进仓库的 C# 源码、本机编译 |
| [0028](0028-flat-settings-groups-no-config-migration.md) | 设置表直接读写顶层配置键（平铺的组），搬设置不做配置迁移 |
| [0029](0029-other-clients-read-only-no-hooks.md) | 别家 AI 客户端（Antigravity 这类）的对话只读地看，不往它们里面装东西，也不碰凭据 |
| [0030](0030-drop-festival-reminders.md) | 节日提醒连代码一起删；放假日查询（峰谷计价用）单独留下 |
| [0031](0031-one-chat-window-widescreen-only.md) | 聊天窗只留宽屏一种；背景固定铺满，去掉填充方式和裁切取景 |
| [0032](0032-chat-reads-the-vault-clone.md) | 聊天直接读个人知识库的 git 克隆，不再另外下载 zip 副本；登录 / 密码类和 `4-Work/` 读不到 |
| [0033](0033-the-board-replaces-the-islands-chat-list.md) | 灵动岛不再列对话，会话看板是唯一的列表；背后的那份记录留着，冻结鱼和消息跳转要用 |
| [0034](0034-secrets-go-in-through-the-page.md) | 密钥从配置全景的页面存进系统钥匙串，只进不出：页面只见末 4 位，审计只记「改过」 |
| [0035](0035-drop-dsh-harness-and-balance.md) | 下线就连代码一起删；DSH 联动、Harness 启动器、DeepSeek 余额整个删掉（推翻 0012） |
| [0036](0036-one-overlay-window-only.md) | 只留单合成窗渲染；一鱼一窗的旧渲染、直播捕获兼容和共享解码整个删掉 |
| [0037](0037-work-distill-weekly-window.md) | 公司侧蒸馏每周一次、看最近 30 天全部原话、只要全局的规矩；依据由程序数；个人侧仍每天 |
| [0038](0038-ticket-page-asks-jira-from-wsl.md) | 工单页在 WSL 里直接问 Jira（REST，只读），不经模型；凭据不出 WSL，数据不落盘，页面只展示 |
| [0039](0039-instruction-files-are-read-the-way-they-load.md) | 指令清单照 Claude Code 的加载规则读文件（跟着 `@` 引用和软链接），带正文、可全文搜索；页面指不了路径，只读文字页 |
