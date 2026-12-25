# -*- coding: utf-8 -*-
"""_warm_landing_idles 回归测试：起飞预热绝不在 GUI 线程同步解码。

实机教训（肥鱼互撞超级卡）：该方法曾在 GUI 线程同步执行
clip.warm_first_frame() —— 碰撞风暴下每次撞飞进 throw 都同步拉起
ffmpeg（~100ms/只），多鱼互撞时 GUI 看门狗连续抓 200ms+ 卡顿。
修复后预热在 daemon 线程执行；这些测试锁定该语义（改回同步即判红）。
"""
from __future__ import annotations

import threading

# ------------------------------------------------------------ 飞行期 pin 保护
# 实测定案：多鱼同进程 8MB 预算下，起飞暖好的落地首帧会在飞行窗口内被预热
# 浪涌逐出（风暴期仍有 105~399ms 落地冷解码卡顿）。pin 只活起飞→落地窗口。
# 两类 pin 必须分标志：library 常驻（clicks/turns/drag 的 _ffr_pinned）永不
# 来摘，而 idle 池可与它在同一 clip 上重叠（catalog 允许同一文件多分类）。

def test_ffr_evict_respects_late_pin():
    """_ffr_evict 复查 pin：选型后才打上的 clip 不得清空（两类标志都查）。

    窗口期：_ffr_touch 选型（跳过 pinned）与 _ffr_evict 清空分两处，
    常驻/飞行期 pin 可能落在两者之间——不复查的话"绝不逐出"语义形同虚设。
    """
    import threading
    from pet import webm_clip

    class _Victim:
        def __init__(self, **flags):
            self._first_frame_lock = threading.Lock()
            self._ffr_evict_token = 7
            self._first_image = object()
            for key, value in flags.items():
                setattr(self, key, value)

    for flag in ("_ffr_pinned", "_ffr_landing_pinned"):
        pinned_victim = _Victim(**{flag: True})
        plain_victim = _Victim()
        webm_clip._ffr_evict([(pinned_victim, 7), (plain_victim, 7)])
        assert pinned_victim._first_image is not None, \
            f"被 {flag} 保护的首帧绝不可逐出"
        assert plain_victim._first_image is None, "未 pin 的照常逐出（防回归放水）"


def test_landing_pin_skips_lru_selection(monkeypatch):
    """飞行期 pin 与常驻 pin 同权参与逐出选型：LRU 从头跳过它，逐出下一个。

    突变判别：_ffr_touch 的选型失去落地标志 → 被 pin 的 a 被选中/摘表，
    victims 变成 [a] 且账面错位 → 断言红。
    """
    from pet import webm_clip

    class _Img:
        def width(self):
            return 5

        def height(self):
            return 5

    class _Clip:
        def __init__(self):
            self._first_frame_lock = threading.Lock()
            self._first_image = _Img()
            self._ffr_evict_token = None

    monkeypatch.setattr(webm_clip, "_first_frame_reg", [])
    monkeypatch.setattr(webm_clip, "_first_frame_bytes", 0)
    monkeypatch.setattr(webm_clip, "_first_frame_budget_bytes", 250)

    a, b, c = _Clip(), _Clip(), _Clip()
    a._ffr_landing_pinned = True
    webm_clip._ffr_touch(a, 100)
    webm_clip._ffr_touch(b, 100)
    victims = webm_clip._ffr_touch(c, 100)  # 300 > 250 → a 被跳过，逐出 b
    assert [v for v, _t in victims] == [b]
    assert a._first_image is not None, "被飞行期 pin 的首帧不得进逐出选型"
    assert webm_clip._first_frame_bytes == 200
