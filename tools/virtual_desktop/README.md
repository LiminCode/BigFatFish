# tools/virtual_desktop

桌面布局（`docs/desktop-layout.md`）用来**挪别的程序的窗口**的小帮手。Windows 公开的 `MoveWindowToDesktop` 只能挪自己进程的窗口，
挪别人的要用 Explorer 的内部 COM 接口，它的 GUID 随 Windows 版本变；这里不在 Python 里追这些，而是用现成的开源实现。

| 文件 | 来源 |
|---|---|
| `VirtualDesktop11-24H2.cs` | [MScholtes/VirtualDesktop](https://github.com/MScholtes/VirtualDesktop) 提交 `a725cbd3cd`（V1.21，2025-08-12），原样未改；sha256 `726d5703b0e7ebb628e4e618728a6ddd474df25dddfe974259d7bc40f937c1b8` |
| `LICENSE` | 同一提交的 MIT 许可证（Copyright (c) 2017 Markus Scholtes），sha256 `a0547f0441f09c99b31efd055d0f5adb53cbbaea064a69c02180cddbdb6b0e47` |
| `build.bat` | 本仓库写的：手动编译到这个目录下的 `bin\VirtualDesktop.exe`（已被 git 忽略），排障用 |

**仓库里不放编译结果。** 肥鱼第一次要挪窗口时，`pet/desktop_layout_backend.py` 用系统自带的
`%WINDIR%\Microsoft.NET\Framework64\v4.0.30319\csc.exe` 把源码编译到 `%APPDATA%\big-fat-fish\desktop-layout\VirtualDesktop-<源码指纹>.exe`，
再起它数一次桌面：数对了才用，数错或崩了就当这台 Windows 不支持（恢复停着，保存照常）。

换上游新版本：把新的 `.cs` 换进来（文件名变了就改 `desktop_layout_backend.SOURCE`），更新上表的提交号和 sha256，
跑 `build.bat` 再 `bin\VirtualDesktop.exe /List` 看一眼；源码指纹变了，肥鱼下次用时会自己重编。
