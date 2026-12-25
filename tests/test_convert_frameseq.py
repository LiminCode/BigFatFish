# -*- coding: utf-8 -*-
"""tools/convert_frameseq.py 端到端单测（offscreen 可跑）。

链路：Qt 生成 3 帧 → ffmpeg 现场压一个 3 帧 webm → convert_clip 转成
WebP 帧序列 → 断言帧数/fps/meta/幂等跳过。真实 ffmpeg（本机 winget 安装），
验证的正是 bgra 直通那组防 chroma 下采样的参数。

跑的是**完整管线**：阶段一真 ffmpeg 抓无损帧 → 阶段二 Pillow 逐帧白底反解 + 无损
重编码。盯两件事：真实素材上 alpha 逐像素存活，以及产物**逐帧都是无损**（RIFF 容器
里全是 ``VP8L``）。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from tools.convert_frameseq import clip_out_dir, convert_clip
from pet.frameseq_provision import ENCODER_DESC, UNBLEND_MARK, source_sha256

app = QApplication.instance() or QApplication([])

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None,
                                reason="本机无 ffmpeg")

# 仓库内真实 yuva420p 素材：stream copy 裁 6 帧做夹具——ffmpeg 现场从
# PNG 压 VP9 会丢 alpha（8.1 实测），必须用真素材。用 idle 而非 random：
# random/工作状态-垂头叹气冒汗.webm 实测整帧不透明，验不了 alpha
REAL_WEBM = (Path(__file__).resolve().parent.parent
             / "assets" / "characters" / "shenshen" / "videos"
             / "idle" / "待机呼吸休闲.webm")


def _make_tiny_webm(tmp_path: Path, frames: int = 6) -> Path:
    """真素材 stream copy 裁帧 → 带 alpha 的小 webm（秒级）。"""
    webm = tmp_path / "tiny.webm"
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y",
         "-i", str(REAL_WEBM), "-frames:v", str(frames),
         "-c:v", "copy", str(webm)],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    return webm


def test_convert_clip_produces_stamped_lossless_frames(tmp_path):
    """真素材 6 帧端到端：帧数/fps/身份戳照旧，产物逐帧无损。"""
    webm = _make_tiny_webm(tmp_path)
    out_dir = clip_out_dir(webm, tmp_path, tmp_path / "frameseq")
    converted, err = convert_clip(webm, out_dir)
    assert err == ""
    assert converted is True

    frames = sorted(out_dir.glob("f_*.webp"))
    assert len(frames) == 6
    meta = json.loads((out_dir / "meta.json").read_text(encoding="utf-8"))
    assert meta["fps"] == 24.0
    assert meta["frames"] == 6
    assert meta["source"] == "tiny.webm"
    assert meta["encoder"] == ENCODER_DESC
    assert meta["unblend"] == UNBLEND_MARK
    # 源身份戳：目录名 = sha256 前 12 位，meta 带全量 sha256
    assert meta["source_sha256"] == source_sha256(webm)
    assert out_dir.name.endswith("." + "g" + meta["source_sha256"][:12])
    # 每一帧都是无损容器（v6 起阶段二输出无损；VP8L = 无损的标志）
    assert all(frame.read_bytes()[12:16] == b"VP8L" for frame in frames)

    # alpha 存活：真素材有透明区（bgra 直通，不 chroma 下采样）
    img = QImage(str(frames[0]))
    assert not img.isNull()
    alphas = {(img.pixel(x, y) >> 24) & 0xFF
              for x in range(0, img.width(), 17) for y in range(0, img.height(), 17)}
    assert 0 in alphas and 0xFF in alphas


def test_convert_clip_idempotent_skip(tmp_path):
    webm = _make_tiny_webm(tmp_path)
    out_dir = clip_out_dir(webm, tmp_path, tmp_path / "frameseq")
    convert_clip(webm, out_dir)
    converted, err = convert_clip(webm, out_dir)
    assert err == ""
    assert converted is False               # 当前源已有可用世代 → 跳过
    converted, err = convert_clip(webm, out_dir, force=True)
    assert converted is True                # force 重转（构建期/维修）
