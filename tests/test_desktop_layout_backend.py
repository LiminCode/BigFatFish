# -*- coding: utf-8 -*-
"""桌面布局后端：帮手的编译缓存、命令行的拼法、「数不对就不能挪」的降级。真的 Win32 / COM 读写在实机记录里验，这里只换掉进程边界。"""
from __future__ import annotations

import subprocess
from pathlib import Path

from pet import desktop_layout_backend as b


class _Run:
    def __init__(self, code=0, stdout="", raises=None):
        self.calls, self.code, self.stdout, self.raises = [], code, stdout, raises

    def __call__(self, args, **kwargs):
        self.calls.append(list(args))
        if self.raises:
            raise self.raises
        target = next((str(a)[5:] for a in args if str(a).startswith("-out:")), None)
        if target and self.code == 0:
            Path(target).write_bytes(b"MZ")                 # 假的 csc：编译成功就留下一个文件
        return subprocess.CompletedProcess(args, self.code, self.stdout, "")


def test_build_compiles_once_per_source_and_drops_stale_builds(tmp_path):
    source = tmp_path / "vd.cs"
    source.write_text("class A {}", encoding="utf-8")
    data = tmp_path / "data"
    stale = data / b.HELPER_DIR / b.HELPER_NAME.format("0ld")
    stale.parent.mkdir(parents=True)
    stale.write_bytes(b"old")
    run = _Run()
    exe, reason = b.build_helper(data, source=source, csc=Path("csc.exe"), run=run)
    assert reason == "" and exe == b.helper_path(data, source) and exe.is_file()
    assert run.calls[0][0] == "csc.exe" and str(source) == run.calls[0][-1]
    assert not stale.exists(), "旧指纹的编译结果删掉"
    again, _ = b.build_helper(data, source=source, csc=Path("csc.exe"), run=run)
    assert again == exe and len(run.calls) == 1, "编过了就不再编"
    source.write_text("class B {}", encoding="utf-8")
    assert b.build_helper(data, source=source, csc=Path("csc.exe"), run=run)[0] != exe, "源码一变就换一个指纹重编"


def test_build_reports_a_failed_compile_without_raising(tmp_path):
    source = tmp_path / "vd.cs"
    source.write_text("broken", encoding="utf-8")
    exe, reason = b.build_helper(tmp_path, source=source, csc=Path("csc.exe"), run=_Run(code=1, stdout="error CS1002"))
    assert exe is None and "CS1002" in reason
    exe, reason = b.build_helper(tmp_path, source=source, csc=Path("csc.exe"), run=_Run(raises=OSError("nope")))
    assert exe is None and "nope" in reason


def test_a_compile_that_was_killed_half_way_is_not_taken_for_a_finished_one(tmp_path):
    source = tmp_path / "vd.cs"
    source.write_text("class A {}", encoding="utf-8")

    def killed(args, **_kwargs):
        Path(next(str(a)[5:] for a in args if str(a).startswith("-out:"))).write_bytes(b"MZ half")
        raise subprocess.TimeoutExpired("csc", 120)

    assert b.build_helper(tmp_path, source=source, csc=Path("csc.exe"), run=killed)[0] is None
    run = _Run()
    exe, reason = b.build_helper(tmp_path, source=source, csc=Path("csc.exe"), run=run)
    assert reason == "" and len(run.calls) == 1 and exe.read_bytes() == b"MZ", "半截的不算数：重新编"
    (tmp_path / "file").write_text("x", encoding="utf-8")
    assert b.build_helper(tmp_path / "file", source=source, csc=Path("csc.exe"), run=run)[0] is None, "数据目录建不了：不往外抛"


def test_helper_chains_steps_in_one_call_and_never_raises():
    run = _Run(code=4)
    helper = b.Helper(Path("vd.exe"), run=run)
    assert helper.move([(111, 1), (222, 2)], [333]).ok
    assert run.calls[-1] == ["vd.exe", "/q", "/co", "/gd:1", "/mwh:111", "/gd:2", "/mwh:222", "/pwh:333"]
    helper.create(["Docs", ""])
    assert run.calls[-1][3:] == ["/New", "/Name:Docs", "/New"]
    helper.rename([(0, "主桌面")])
    assert run.calls[-1][3:] == ["/gd:0", "/Name:主桌面"]
    calls = len(run.calls)
    assert helper.move([], []).ok and len(run.calls) == calls, "没事可做就不起进程"
    assert helper.count() == 4
    assert not b.Helper(Path("vd.exe"), run=_Run(raises=subprocess.TimeoutExpired("vd", 1))).move([(1, 0)], []).ok
    assert b.Helper(Path("vd.exe"), run=_Run(code=-532462766)).count() is None, "崩了的退出码不当桌面个数"


def test_probe_degrades_to_read_only_when_the_helper_miscounts(tmp_path, monkeypatch):
    monkeypatch.setattr(b.sys, "platform", "win32")
    four = lambda: [b.Desktop(str(i), "") for i in range(4)]                       # noqa: E731

    class Fake:
        def __init__(self, n):
            self.n = n

        def __call__(self, exe):
            helper = b.Helper(exe, run=_Run())
            helper.count = lambda: self.n
            return helper

    ok = b.probe(tmp_path, build=lambda d: (tmp_path / "vd.exe", ""), read_desktops=four, make=Fake(4))
    assert ok.can_move and ok.reason == ""
    bad = b.probe(tmp_path, build=lambda d: (tmp_path / "vd.exe", ""), read_desktops=four, make=Fake(None))
    assert not bad.can_move and "None" in bad.reason
    nobuild = b.probe(tmp_path, build=lambda d: (None, "csc.exe not found"), read_desktops=four, make=Fake(4))
    assert not nobuild.can_move and nobuild.reason == "csc.exe not found"


def test_vendored_source_is_present_with_its_license():
    assert b.SOURCE.is_file() and (b.SOURCE.parent / "LICENSE").is_file()
    assert "Markus Scholtes" in (b.SOURCE.parent / "LICENSE").read_text(encoding="utf-8")
