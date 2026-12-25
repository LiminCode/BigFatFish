# -*- coding: utf-8 -*-
"""跑测试：一个文件一个进程，几个文件同时跑，每个进程都有自己的配置目录和用户目录。

    .venv\\Scripts\\python.exe tools/run_tests.py                          # 全量
    .venv\\Scripts\\python.exe tools/run_tests.py tests/test_config.py     # 只跑几个（也认 文件::用例）
    .venv\\Scripts\\python.exe tools/run_tests.py -j 4                     # 同时跑几个，缺省约为核数的 2/5

- 测试读写不到真的 ``%APPDATA%`` 和 ``~/.claude``；真的 ``wsl`` / ``claude`` / ``gh`` / ``code`` 起不来（``test_guard``）。
- 一个文件里的原生崩溃只算这个文件失败，别的照跑。
- 全过退出码 0。没过的文件把输出的末尾打出来，完整输出留在临时目录里（路径也会打出来）。

文件之间互相影响的问题这里看不到，那要在一个进程里跑：``python -m pytest -q``（CI 就是这样跑的）。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT_S = 900
TAIL_LINES = 40


def _environment(home: Path) -> dict[str, str]:
    for name in ("appdata", "local", "user"):
        (home / name).mkdir(parents=True)
    env = dict(os.environ)
    env.pop("PYTHONDONTWRITEBYTECODE", None)            # 几百个进程都要导入同一批模块：不写字节码就得各编译一遍
    guard = str(ROOT / "tools" / "test_guard")
    env.update(
        APPDATA=str(home / "appdata"), LOCALAPPDATA=str(home / "local"),
        USERPROFILE=str(home / "user"), HOME=str(home / "user"),
        PYTHONPATH=os.pathsep.join(filter(None, (guard, env.get("PYTHONPATH")))),
        PYTHONUTF8="1", PYTHONFAULTHANDLER="1", QT_QPA_PLATFORM="offscreen",
    )
    return env


def _run_one(target: str, home: Path) -> tuple[str | None, int, Path]:
    """跑一个文件：（没过的原因，过了就是 None；通过的用例数；输出文件）。"""
    env = _environment(home)
    log = home / "output.txt"
    argv = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=short", "-rfE",
            f"--basetemp={home / 't'}", target]
    # 输出写文件、不走管道：超时后还活着的孙进程会一直占着管道，读管道就等不完
    with log.open("wb") as out:
        try:
            code = subprocess.run(argv, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                  stdout=out, stderr=subprocess.STDOUT, timeout=TIMEOUT_S).returncode
        except subprocess.TimeoutExpired:
            return f"超过 {TIMEOUT_S} 秒，已停掉", 0, log
    passed = re.search(r"(\d+) passed", log.read_text(encoding="utf-8", errors="replace"))
    reason = {0: None, 1: "有用例没过", 5: "一个用例也没有"}.get(code, f"没跑完，退出码 {code & 0xFFFFFFFF:#x}")
    return reason, int(passed[1]) if passed else 0, log


def _size(target: str) -> int:
    path = ROOT / target.split("::")[0]
    return path.stat().st_size if path.is_file() else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-j", "--jobs", type=int, default=max(2, (os.cpu_count() or 4) * 2 // 5))
    parser.add_argument("targets", nargs="*", help="测试文件或 文件::用例，相对仓库根目录；不写就是全部")
    args = parser.parse_args()
    targets = args.targets or [path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").glob("test_*.py")]
    targets.sort(key=_size, reverse=True)               # 大的先跑，免得最后只剩一个慢的

    started = time.monotonic()
    work = Path(tempfile.mkdtemp(prefix="bff-"))        # 名字要短：Windows 路径上限 260
    failed: list[str] = []
    total = 0
    pool = ThreadPoolExecutor(max(1, args.jobs))
    try:
        jobs = {pool.submit(_run_one, target, work / str(i)): (target, work / str(i))
                for i, target in enumerate(targets)}
        for job in as_completed(jobs):
            target, home = jobs[job]
            reason, passed, log = job.result()
            total += passed
            if reason is None:
                shutil.rmtree(home, ignore_errors=True)
                continue
            failed.append(target)
            lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
            print(f"\n===== {target}：{reason}\n完整输出：{log}", *lines[-TAIL_LINES:], sep="\n", flush=True)
    finally:
        pool.shutdown(cancel_futures=True)              # Ctrl+C：排着队的不再跑
    if not failed:
        shutil.rmtree(work, ignore_errors=True)
    print(f"\n{len(targets)} 个文件，{total} 个用例通过，{len(failed)} 个文件没过，{time.monotonic() - started:.0f} 秒")
    for target in sorted(failed):
        print("  没过：", target)
    return 1 if failed else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
