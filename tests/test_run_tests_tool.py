# -*- coding: utf-8 -*-
"""``tools/run_tests.py``：每个文件一个进程、碰不到真的用户目录和外部程序、没过的说得清。"""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(*targets) -> tuple[int, str]:
    done = subprocess.run([sys.executable, str(ROOT / "tools" / "run_tests.py"), "-j", "2", *map(str, targets)],
                          capture_output=True, encoding="utf-8", timeout=120)
    return done.returncode, done.stdout + done.stderr


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def test_tests_cannot_reach_the_real_home_or_start_real_programs(tmp_path):
    real = [os.environ.get("APPDATA", ""), str(Path.home())]
    target = _write(tmp_path / "test_isolated.py", f"""
import os, subprocess, sys
from pathlib import Path
import pytest

def test_home():
    assert os.environ["APPDATA"] not in {real!r} and str(Path.home()) not in {real!r}
    assert Path(os.environ["APPDATA"]).is_dir() and Path.home().is_dir()

@pytest.mark.parametrize("argv", [["wsl.exe", "-e", "true"], "claude --version", [r"C:\\x\\Code.EXE", "."]])
def test_programs(argv):
    with pytest.raises(FileNotFoundError, match="test_guard"):
        subprocess.run(argv)

def test_other_programs_and_the_guard_in_a_child():
    child = "import subprocess; subprocess.run(['gh'])"
    done = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True)
    assert "test_guard" in done.stderr
""")
    code, out = _run(target)
    assert code == 0, out
    assert "5 个用例通过，0 个文件没过" in out


def test_a_failing_or_crashing_file_is_named_and_the_others_still_run(tmp_path):
    good = _write(tmp_path / "test_good.py", "def test_a(): pass\n")
    bad = _write(tmp_path / "test_bad.py", "def test_b(): assert 1 == 2, 'the reason'\n")
    dead = _write(tmp_path / "test_dead.py", "import os\ndef test_c(): os._exit(77)\n")
    code, out = _run(good, bad, dead, tmp_path / "test_missing.py")
    assert code == 1
    assert "the reason" in out and "退出码 0x4d" in out
    assert "4 个文件，1 个用例通过，3 个文件没过" in out
    assert [name for name in ("good", "bad", "dead", "missing") if f"没过： {tmp_path / f'test_{name}.py'}" in out] \
        == ["bad", "dead", "missing"]
