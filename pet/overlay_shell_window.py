# -*- coding: utf-8 -*-
"""产品壳用的合成窗：在 ``OverlayWindow`` 上接壳的右键菜单、单击路由和显隐上报。"""

from __future__ import annotations

from PySide6.QtCore import QPoint, QTimer

from . import catalog
from .context_menus.shared import release_menu_tree
from .overlay_window import OverlayWindow
from .tick_driver import TickDriver


class ShellOverlayWindow(OverlayWindow):
    """产品 overlay：挂进程级驱动器 + 单击/拖拽区分。

    仿真段不再经本类（M-2：驱动器独立持有控制器，tick 顺序协议在
    tick_driver.TickDriver.tick_sim 固化）；overlay 只把 advance+paint 段
    与鼠标路由做完。behavior 属性由壳层挂载，contextMenuEvent（基类）查表
    读它。点击 vs 拖拽的阈值判定口径同 run_overlay_demo.py：按下位移小于
    DRAG_THRESHOLD*scale 视为单击。
    """

    def __init__(self, screen, *, driver: TickDriver | None = None) -> None:
        super().__init__(screen=screen, driver=driver)
        self._press_pos = None
        self.behavior = None  # OverlayShell 挂载；contextMenuEvent 查表读它
        self.edge_probe = None  # OverlayShell 挂载；拖拽/点击事件接线
        # 真拖拽升级（过 DRAG_THRESHOLD）才通知探头取消会话（按下只是点击候选，探头会话的点击拉直因此才有机会生效——按下即
        # 取消会让 on_sprite_clicked 永远遇到 mode==OFF）。
        self._drag_committed_cb = self._on_real_drag_started
        self.setAcceptDrops(True)  # 4.1c 投喂（命中 sprite 才 accept）

    def _on_real_drag_started(self, sprite) -> None:
        if self.edge_probe is not None:
            self.edge_probe.on_sprite_drag_started(sprite)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        self._press_pos = event.position()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        if self.slingshot.aiming:
            # 弹弓瞄准中的左键松手 = 发射（基类已消费），不进单击/拖拽判别
            self._press_pos = None
            super().mouseReleaseEvent(event)
            return
        grab = self._mouse_grab
        committed = self._drag_committed  # super() 的 _finish_grab 会清旗标，先快照
        click_only = self._press_click_only  # 锁定位/SHIFT 门（同样先快照）
        press, self._press_pos = self._press_pos, None
        super().mouseReleaseEvent(event)
        if grab is None or press is None or self.behavior is None:
            return
        threshold = catalog.DRAG_THRESHOLD * getattr(grab, "scale", 1.0)
        # click_only：锁定位/未按 SHIFT 的按下（M5a/M5b）——位移再大也只算点击
        if click_only or (not committed
                          and (event.position() - press).manhattanLength() < threshold):
            # 边缘探头消费点击（PEEKING 拉直/STRAIGHTENED 重置倒计时）时，
            # 抑制点击反应与点击音效——拉直本身就是反馈
            if self.edge_probe is not None and self.edge_probe.on_sprite_clicked(grab):
                return
            # M5e：点击触发黄金回旋。
            # 返回 True = 本次点击被效果层消费（直连模式），不再播点击反应/音效
            route_spin = getattr(self, "_click_route_spin", None)
            if callable(route_spin) and route_spin(grab):
                return
            clicked = self.behavior.on_sprite_clicked(grab)
            squash = getattr(grab, "squash", None)
            if callable(squash):
                squash()  # 4.1c 点击 Q 弹
            # 点击音效 + 点击气泡（自言自语）：回调由壳注入。
            # click_name = 本次点击实际绑定的动画名——只有 on_sprite_clicked 真改绑
            # 了 click clip（返回 True）anim_of 才是点击动画名；无 click 素材时它
            # 读到的是按下前/拖拽名的残留，按契约传 ""（调用方回退全局随机台词）。
            click_cb = getattr(self, "_on_sprite_click", None)
            if callable(click_cb):
                anim_of = getattr(self.behavior, "anim_of", None)
                click_name = anim_of(grab) if (clicked and callable(anim_of)) else None
                click_cb(grab, str(click_name or ""))
        elif self.edge_probe is not None:
            # 真拖拽释放（非单击）：通知探头按 tick 静止判定重新评估进入
            self.edge_probe.on_sprite_drag_released(grab)
            # F1：真拖拽松手切回待机池。点击候选
            # 分支不走这里——它由 on_sprite_clicked 改绑 click clip；无 click
            # 素材时控制器的接管态自愈会在下一 tick 收回待机（不卡悬空动画）。
            self.behavior.on_drag_released(grab)
        else:
            # 无探头世界：真拖拽松手的待机收尾同样要走到（F1）
            self.behavior.on_drag_released(grab)

    def dragEnterEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        feeding = getattr(self, "_feeding", None)
        if feeding is not None:
            feeding.handle_drag_enter(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        self.dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        feeding = getattr(self, "_feeding", None)
        if feeding is not None:
            feeding.handle_drop(event)
        else:
            event.ignore()

    def contextMenuEvent(self, event) -> None:  # noqa: N802 (Qt 命名)
        """4.1c：有全量菜单建造器（产品壳）走 facade 菜单，否则基类最小集。

        D13：把**被点中的 sprite** 透传给建造器——菜单里的设置入口要按它自己的
        config 身份打开（否则右击子肥鱼的「肥鱼设置」会静默打开主宠配置）。

        close_on_trigger 动作在菜单可见时会被 ``connect_action`` 挂起
        （``shared.defer_menu_callback`` → 根菜单 ``_deferred_callbacks``），
        这里在 ``menu.exec()`` 返回后统一派发；漏了这一步，close_on_trigger 条目
        （AI 对话/肥鱼设置/隐藏肥鱼/退出…）点下去就静默无反应。
        """
        builder = getattr(self, "_full_menu_builder", None)
        if builder is None:
            super().contextMenuEvent(event)
            return
        target = self.sprite_at(event.pos())
        if target is None:
            event.ignore()
            return
        menu = builder(target)
        menu.exec(event.globalPos())
        self._dispatch_deferred_menu_callbacks(menu)
        release_menu_tree(menu)
        event.accept()

    def _dispatch_deferred_menu_callbacks(self, menu) -> None:
        """菜单关闭后派发挂起命令。

        定时器 context 绑**本窗**（长寿命）而不是菜单：菜单在事件返回后即无
        Python 引用，绑定菜单会让 0ms 定时器随对象一起消失、命令永远不执行。
        """
        from .context_menus.shared import take_deferred_menu_callbacks

        callbacks = take_deferred_menu_callbacks(menu)
        if not callbacks:
            return

        def dispatch() -> None:
            for callback in callbacks:
                callback()

        QTimer.singleShot(0, self, dispatch)

    def reopen_context_menu(self, menu) -> None:
        """按原位置重开右键菜单。

        QMenu 会把请求点挪到不出屏的位置，沿用用户实际看到的坐标。
        """
        if menu is None:
            return
        global_pos = QPoint(menu.pos())
        menu.close()
        QTimer.singleShot(
            10, self, lambda: self._exec_full_menu_at(global_pos))

    def _exec_full_menu_at(self, global_pos: QPoint) -> None:
        builder = getattr(self, "_full_menu_builder", None)
        if builder is None:
            return
        target = self.sprite_at(self.mapFromGlobal(global_pos))
        if target is None:
            return
        menu = builder(target)
        menu.exec(global_pos)
        self._dispatch_deferred_menu_callbacks(menu)
        release_menu_tree(menu)
