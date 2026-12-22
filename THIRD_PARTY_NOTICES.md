# Third-Party Software Notices and Information

This project includes third-party software and assets subject to their respective licenses.

---

## 1. DeepSeek Balance Whale Widget Sound Assets

- **Files**:
  - `assets/sounds/duck/Ya1.mp3`
  - `assets/sounds/duck/Ya2.mp3`
- **Origin / Source Repository**: [MeteorNOX/DeepSeek-Balance-Whale-Widget](https://github.com/MeteorNOX/DeepSeek-Balance-Whale-Widget)
- **License**: MIT License

---

## 2. Character Animation Assets（深深 / 小鲸鱼 webm 素材）

- **Files**: `assets/characters/**`（640×360 / 24fps / VP9-alpha 透明 webm）
- **Origin / Source Repository**: [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)（动作素材做法与素材来源；本项目经整理搬运）
- **Notes**: 角色 OC「溟月」出自画师上善无形，素材由社区成员整理制作。
  此类同人素材按 CC BY-NC-SA 类条款发布，**仅限个人非商业使用**，
  使用须保留署名与来源，不得用于任何商业/盈利场景。

### MIT License Text

```text
MIT License

Copyright (c) 2025 MeteorNOX

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

---

## 2a. 提示词配方与素材生成链（取自 PC2005-cloud/dsh-pet）

- **Files**:
  - `prompts/桌面宠物 10 秒动作提示词.md`、`prompts/系统通知图标 AI 生成提示词.md`（原样）
  - `tools/asset_pipeline/` 下的 `watermark_step01.py`、`fill_nn.py`、`make_mask_black.py`、
    `chroma_step02.py`、`pr_import_step02.py`、`normalize_step03.py`、`encode_thumbs.py`、
    `preview.html`、`watermark_mask_v5.mkv`（按本仓库整理过，改动见该目录 README）
- **Origin / Source Repository**: [PC2005-cloud/dsh-pet](https://github.com/PC2005-cloud/dsh-pet)
  （提交 `9266219`，2026-10-10；`prompts/`、`scripts/`、`tools/preview.html`、`video/watermark_mask_v5.mkv`）
- **License**:
  - 代码（脚本 / 预览页）：MIT License，Copyright (c) 2026 PC2005-cloud（许可全文同下方
    MIT License Text，版权行以此处为准）。
  - 素材（提示词、动画、源视频）：上游声明「允许开源使用，**禁止商用**」。
  - 二次创作约定：基于上游的衍生 / 改版作品，在任何介绍、展示、分发该作品的地方，须附上
    原作者地址 <https://github.com/PC2005-cloud/dsh-pet>。

## 2b. 角色包 `claude`（按 2a 的提示词配方生成）

- **Files**: `assets/characters/claude/`（目前只有「待机呼吸休闲」一段动画）
- **Origin**: 本仓库维护者用豆包（AI 视频生成）按 2a 的提示词配方生成绿幕视频，再经
  `tools/asset_pipeline/` 的五步处理成角色包（2026-10-11）。
- **License**: 所用的提示词配方受 2a 的约定约束（**禁止商用**、须附上游地址），这个角色包
  同样只作非商业使用。生成工具自身的服务条款另行适用，未逐条核实。

---

## 3. lunar-python（中国法定放假日）

- **Package**: [`lunar-python`](https://pypi.org/project/lunar-python/)（import 名 `lunar_python`）
- **Author**: 6tail
- **License**: MIT License
- **Used by**: `pet/statutory_holidays.py`（DeepSeek 峰谷计价要知道今天是不是法定放假日）
- **为何选它**：流传更广的 `lunardate` / `zhdate` 均为 **GPL-3.0-or-later**
  （同源于 1988 年 Fung F. Lee / Ricky Yeung 的 GPLv2 `lunar` 项目），与本项目
  的 MIT 许可不兼容，**不可引入**。`lunar-python` 为 MIT、纯 Python、无数据
  文件、无传递依赖。

---

## 3a. VirtualDesktop（挪别的程序的窗口）

- **Source**: [MScholtes/VirtualDesktop](https://github.com/MScholtes/VirtualDesktop)，提交 `a725cbd3cd`（V1.21）的 `VirtualDesktop11-24H2.cs`，原样未改
- **Author**: Markus Scholtes
- **License**: MIT License（全文在 `tools/virtual_desktop/LICENSE`）
- **Used by**: `pet/desktop_layout_backend.py`（桌面布局：挪窗口、钉窗口、建桌面、改桌面名）
- **怎么用**：只放源码，不放二进制；第一次用时由 Windows 自带的 .NET Framework `csc.exe` 编译到用户的数据目录。见 `tools/virtual_desktop/README.md`、ADR 0027。

---

## 4、5.（已删除）节日提醒的内置文案

节日提醒 2026-12-21 整个下线（ADR 0030），它内置的公有领域诗文和受版权保护的电影 / 游戏 / 歌词台词一起删了。
后面各节的编号不变，别处按编号引用。

---

## 6. ⚠️ 配图池与原始素材里的网络图片

> **重要披露**：本节所列图片由维护者从网络收集（文件名里带 `@270w_360h_1s` 这类后缀的
> 是某视频站图床的缩略图地址残留），**出处与授权未逐张核实，版权归各自的原作者**。
> 维护者已知情并决定入库，仅作个人、非商业的桌宠配图使用。若你计划再分发本仓库
> 或其打包产物，请自行评估，或先把这些文件删掉；原作者如有异议请提 issue，会立即移除。

- **Files（2026-10-11 入库）**：
  - `assets/big_blue_fat_fish/` 下 13 个以哈希串命名的文件（4 张 JPG、1 张 PNG、6 张 GIF、
    2 张 AVIF）。该目录是彩蛋弹窗与自言自语气泡的配图池，会随安装包分发。两张 AVIF
    程序读不了（Qt 无对应解码插件，配图清单也不收这个后缀），只是存档。
  - `raw-material/`：尚未整理的原始素材（`meme/` 下 3 张 JPG、`claude-suit.png`），
    程序不读取，也不进安装包。
- 同目录下此前就有的 24 张图片（`ojingjing.jpg` 等）不在本节范围内。
