# -*- coding: utf-8 -*-
"""产品壳的托盘：图标（跟着主肥鱼的首帧）和右键菜单。"""

from __future__ import annotations

import logging

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from . import autostart as autostart_mod
from . import catalog
from . import tray_icon as tray_icon_mod
from .i18n import t

# 托盘首帧取图轮询：sprite 没有「首帧就绪」信号，只能用短轮询。
# 预算内 500ms（首帧通常几百毫秒内到），超预算降频到 5s **继续等**——首帧晚于
# 预算（首跑帧序列转码/慢启动/内存压力）时必须还能自愈，绝不永久停在占位图标。
_TRAY_ICON_POLL_MS = 500
_TRAY_ICON_POLL_BUDGET = 20
_TRAY_ICON_SLOW_POLL_MS = 5000


def _sprite_current_pixmap(sprite):
    """sprite 已渲染帧 → 当前 clip 的 ``currentImage()`` → ``None``（帧未就绪）。

    取图链与 ``sprite_menu_facade.icon_pixmap`` 同口径：先读 sprite 上已渲染的
    ``_pixmap``，没有才回退当前 clip 的当前帧；两处都空 = 真的没有帧。
    """
    pm = getattr(sprite, "_pixmap", None)
    if pm is not None and not pm.isNull():
        return QPixmap(pm)
    clip = getattr(sprite, "_clip", None)
    current = getattr(clip, "currentImage", None)
    image = current() if callable(current) else None
    if image is None or image.isNull():
        return None
    return QPixmap.fromImage(image)


def _crop_icon_pixmap(pm: QPixmap, size: int) -> QPixmap:
    """裁掉帧的透明留白后等比缩放到 ``size``。

    动画帧是整张视频画布，直接缩放会把角色缩成几个像素（``context_menus/icons``
    记录了同一个坑）；托盘与灵动岛头像共用这一份裁剪语义，不另造第二套。
    """
    return tray_icon_mod.fit_icon_pixmap(pm, size)


class TrayMixin:
    """``OverlayShell`` 的托盘部分。"""

    # ---------------------------------------------------------------- 托盘（多宠聚合）
    def _build_tray(self) -> None:
        """建单托盘 + 双击显隐；菜单本体交给 ``_refresh_tray_menu`` 聚合重建。

        进程级**单**托盘，多宠时逐只子菜单；
        图标/双击接线只做一次，菜单随生灭刷新（托盘菜单是快照，不重建会把已
        退出的身份留在菜单里）。

        ``try`` 只包托盘构造本身（疑似缺口 C）：建菜单阶段任何异常都只记日志，
        已建好的托盘照常 ``show()``——菜单失败不该让用户「托盘里完全没有条目」。
        """
        try:
            tray = QSystemTrayIcon(self._tray_icon(), self)
        except Exception:
            logging.exception("overlay: 创建托盘失败")
            self.tray = None
            return
        tray.activated.connect(
            lambda reason: self.toggle_pet_visible()
            if reason == QSystemTrayIcon.ActivationReason.DoubleClick
            else None)
        tray.setToolTip("大肥鱼")
        # 菜单本体强引用保活（app.py F5 教训：PySide6 wrapper 回收后
        # contextMenu 会命中失效 wrapper）
        self.tray = tray
        try:
            self._refresh_tray_menu()
        except Exception:
            logging.exception("overlay: 重建托盘菜单失败（托盘保留）")

    def refresh_page_entries(self) -> None:
        """页面那一组的入口有增减（应用在运行中挂上 / 摘下了一个控制器，比如设置里开关了工单页）：托盘菜单重建一遍。
        右键菜单每次现建，不用管。"""
        self._refresh_tray_menu()

    def _refresh_tray_menu(self) -> None:
        """重建聚合托盘菜单：进程级动作 + 逐只子菜单。

        - 顶层「显示 / 隐藏」「回到右下角」（显隐覆盖全部 sprite）；
        - 「生小肥鱼 / 收起子肥鱼」；
        - 多宠时逐只子菜单「主肥鱼 / 小肥鱼 [slot-N]」，
          含「回到右下角」「显示这只」（per-sprite visible，M14）「退出这只」；
          顶层「显示 / 隐藏」仍是整窗语义（overlay 单窗，全显全隐）；
          会话小鱼不列（2026-12-24，见 ``_pet_entries``）；
        - 「肥鱼设置」按主身份路由（D13）、「退出」= app.quit；
        - 「鼠标穿透」「开机自启」（穿透只有托盘/设置页能取消；
          自启勾选态按系统登录项实况，弹出前同步）。
        """
        if self.tray is None:
            return
        menu = QMenu()
        # 气泡是置顶 Tool 窗口（层级高于菜单）：弹出前先隐藏
        menu.aboutToShow.connect(self._hide_all_bubbles)
        # 弹出前同步逐只勾选态（外部改过 sprite.visible 也能反映）
        menu.aboutToShow.connect(self._sync_tray_pet_visibility)
        menu.addAction(t("menu.tray.show_hide"), self.toggle_pet_visible)
        menu.addAction(t("menu.tray.back_to_corner"), lambda: self._go_default_corner(self.sprite))
        menu.addSeparator()
        menu.addAction(t("menu.tray.spawn"), self.spawn_pet)
        menu.addAction(t("menu.tray.close_little_fish"), self.clear_spawned_pets)
        if self.can_recall_pets:
            menu.addAction(t("menu.tray.recall_little_fish"), self.recall_pets)
        visible_actions: list = []
        entries = self._pet_entries()
        if entries:
            menu.addSeparator()
            for sprite, label in entries:
                sub = menu.addMenu(label)
                sub.addAction(t("menu.tray.back_to_corner"),
                              lambda s=sprite: self._go_default_corner(s))
                toggle = sub.addAction(
                    t("menu.tray.show_this_one"), lambda s=sprite: self.toggle_sprite_visible(s))
                toggle.setCheckable(True)
                toggle.setChecked(self._sprite_visible(sprite))
                visible_actions.append((sprite, toggle))
                sub.addAction(t("menu.tray.close_this_one"),
                              lambda s=sprite: self.exit_pet(s))
        self._pet_visible_actions = visible_actions
        menu.addSeparator()
        # 浏览器里的页 + 会话记忆蒸馏（2026-11-21）：和右键菜单第一组同一张表；没挂控制器的不出现。
        # 笔记的控制器开页叫 open_notes（带选中哪条），别的叫 open_window。
        from .context_menus.shared import PAGE_ENTRIES
        for action_id, attr, _method, _icon in PAGE_ENTRIES:
            controller = getattr(self, attr, None)
            if controller is not None:
                opener = getattr(controller, "open_notes", None) or controller.open_window
                menu.addAction(t(f"menu.action.{action_id}"), lambda open_page=opener: open_page())
        menu.addSeparator()
        menu.addAction(t("menu.tray.settings"), lambda: self.open_settings_for(self.sprite))
        # 鼠标穿透的取消入口只有托盘/设置页，
        # 开着时肥鱼点不动；开机自启此前只有右键菜单有勾选项。
        mouse_through = menu.addAction(t("menu.tray.click_through"))
        mouse_through.setCheckable(True)
        mouse_through.setChecked(bool(self._config.get("mouse_through", False)))
        # triggered = 用户点的；toggled 连弹出前的同步勾选也算，会把读到的状态又写回去
        mouse_through.triggered.connect(self._on_user_through_changed)
        menu.addSeparator()
        autostart = menu.addAction(t("menu.tray.autostart"))
        autostart.setCheckable(True)
        autostart.setChecked(bool(self._autostart_enabled()))
        autostart.triggered.connect(self._set_autostart_from_tray)
        # 弹出前同步勾选态
        menu.aboutToShow.connect(
            lambda: self._sync_tray_toggle_checks(mouse_through, autostart))
        menu.addSeparator()
        menu.addAction(t("menu.tray.quit"), self.app.quit)
        old = self._tray_menu
        self.tray.setContextMenu(menu)  # 新菜单先接管，旧菜单才允许释放（F5）
        self._tray_menu = menu
        # QAction wrapper 一并保活：子菜单的 menuAction 挂在父菜单 actions 里，
        # wrapper 被回收会让整棵菜单被 PySide6 判为已删除
        snapshot = list(menu.actions())
        for act in list(snapshot):
            sub = act.menu()
            if sub is not None:
                snapshot.extend(sub.actions())
        self._tray_actions = snapshot
        if old is not None and old is not menu:
            old.deleteLater()

    def _autostart_enabled(self) -> bool | None:
        """系统当前是否已注册开机自启；读不到返回 ``None``。"""
        try:
            return bool(autostart_mod.is_enabled())
        except Exception:
            logging.debug("overlay: 读取开机自启状态失败", exc_info=True)
            return None

    def _set_autostart_from_tray(self, enabled: bool) -> None:
        """托盘「开机自启」→ 实例的 ``_set_autostart(enabled, 壳)``。

        写系统登录项的实现在 AppShell（``app.py:_set_autostart``，覆盖三平台），
        壳只做转发：失败时它用 ``win.show_bubble`` 提示，overlay 下 ``win`` 就是
        本壳（具 ``show_bubble`` 宿主面）。取不到该方法（测试替身/精简装配）时
        静默降级，绝不因托盘一项拖垮菜单。
        """
        setter = getattr(self._instance, "_set_autostart", None)
        if not callable(setter):
            logging.debug("overlay: 实例无 _set_autostart，托盘项跳过")
            return
        try:
            setter(bool(enabled), self)
        except Exception:
            logging.exception("overlay: 托盘写入开机自启失败")

    def _sync_tray_toggle_checks(self, mouse_through, autostart) -> None:
        """托盘弹出前同步两个勾选项。

        设置页/右键菜单改过的开关若不刷新，托盘里的勾选态会过期（用户会以为
        「点了没反应」）。读不到自启状态时保持原来的勾。
        """
        pairs = ((mouse_through, bool(self._config.get("mouse_through", False))),
                 (autostart, self._autostart_enabled()))
        for action, value in pairs:
            if value is None:
                continue
            try:
                action.setChecked(bool(value))
            except RuntimeError:
                continue  # 菜单已销毁（wrapper 失效）：跳过

    def _pet_entries(self) -> list:
        """托盘逐只条目：(sprite, 标签)。主宠在前 = 活跃清单列表头口径。

        会话小鱼不进托盘：开着的对话一多，菜单被它们占满（2026-12-24）；看对话用会话看板，
        退某一只用它自己的右键菜单。没有手动生的小肥鱼时连主宠也不列（顶层两项就是它的），
        除非它被单独藏起来了——「显示这只」是唯一的恢复入口。
        """
        manual = [s for s in self._spawned if s not in self._session_pets]
        if not manual and self._sprite_visible(self.sprite):
            return []
        entries = [(self.sprite, t("menu.tray.main_fish"))]
        for sprite in manual:
            slot = self._spawned_slots.get(sprite)
            label = t("menu.tray.little_fish_slot", slot=slot) if slot is not None else t("menu.tray.little_fish")
            entries.append((sprite, label))
        return entries

    def _tray_placeholder_icon(self):
        """首帧未就绪时的托盘占位图标：宠物爪印。

        不用系统 ``SP_ComputerIcon``：首帧未就绪期间（首跑转码/慢启动）用户在
        托盘里看到的会是「电脑」图标而不是肥鱼图标，观感等同「托盘栏里没有
        肥鱼图标」。刻意不传本壳当主题色宿主——托盘观感与窗口 QSS 无关。
        """
        from .context_menus.icons import vector_menu_icon
        return vector_menu_icon(QWidget(), "pet", 64)

    def _tray_icon(self):
        """托盘图标：用户指定的图片优先；否则取鱼本体当前帧（idle 首帧兜底），
        再取不到回退爪印占位图标。"""
        pm = self._custom_tray_pixmap() or self.icon_pixmap(64)
        if pm is not None:
            return QIcon(pm)
        return self._tray_placeholder_icon()

    def _arm_tray_icon_refresh(self) -> None:
        """首帧就绪后把托盘图标从占位换成角色头像。

        sprite 没有 frame_ready 信号，用 500ms 短轮询。
        必须有这一步：托盘图标只在建造时取一次，而 ``_build_tray`` 跑在
        ``overlay.show()`` 之前，此刻 sprite 首帧尚未上屏、clip 也未起播，
        ``icon_pixmap`` 只能回退系统占位图标，不刷新就永远显示不出鱼。
        """
        if self.tray is None:
            return
        if self._refresh_tray_icon_once():
            return
        self._tray_icon_retries = 0
        self._stop_tray_icon_poll()      # 换图标设置会再来一次：上一个表不停就永远转下去
        timer = QTimer(self)
        timer.setInterval(_TRAY_ICON_POLL_MS)
        timer.timeout.connect(self._poll_tray_icon)
        self._tray_icon_timer = timer
        timer.start()

    def _poll_tray_icon(self) -> None:
        """轮询槽：拿到帧即换头像并停表；超预算只降频（5s）继续等，绝不放弃。

        若在 20 拍（10s）后永久停表，首帧晚于
        10s（首跑帧序列转码、慢启动、内存压力）就会让托盘**整个进程生命期**
        停在占位图标——正是用户报的「托盘栏里没有肥鱼图标」。降频而非保频是
        为了不常驻 500ms 高频表。
        """
        self._tray_icon_retries += 1
        if self._refresh_tray_icon_once():
            self._stop_tray_icon_poll()
            return
        if (self._tray_icon_retries >= _TRAY_ICON_POLL_BUDGET
                and self._tray_icon_timer.interval() != _TRAY_ICON_SLOW_POLL_MS):
            self._tray_icon_timer.setInterval(_TRAY_ICON_SLOW_POLL_MS)

    def _stop_tray_icon_poll(self) -> None:
        timer = getattr(self, "_tray_icon_timer", None)
        if timer is not None:
            timer.stop()

    def _refresh_tray_icon_once(self) -> bool:
        """能拿到图就把托盘图标换成它；返回是否已换。

        自定义图片不依赖角色帧：有它就直接算换好了，轮询随之停表，之后也不会被
        角色头像顶掉。"""
        pm = self._custom_tray_pixmap() or self.icon_pixmap(64)
        if pm is None or self.tray is None:
            return False
        self.tray.setIcon(QIcon(pm))
        return True

    def _custom_tray_pixmap(self):
        """设置项 ``tray_icon`` 指定的图片；没填或用不了返回 ``None``（见 ``pet/tray_icon.py``）。"""
        return tray_icon_mod.load_custom_pixmap(self._config.get(tray_icon_mod.CONFIG_KEY, ""), 64)

    def _apply_tray_icon_setting(self) -> None:
        """设置改了之后把托盘图标换成当前该用的那张（自定义 / 角色头像）。"""
        if self.tray is None:
            return
        if not self._refresh_tray_icon_once():
            self._arm_tray_icon_refresh()   # 清空了自定义而角色帧还没就绪：回到轮询等首帧

    # ---------------------------------------------------------------- 图标面
    def _idle_first_frame_pixmap(self):
        """idle 首帧位图（``_tray_icon`` 原有取图链）；取不到返回 ``None``。

        ``lib.movie()`` 惰性建 clip：未起播的 clip ``currentPixmap()`` 为空 →
        ``None``，由调用方决定兜底（托盘回退爪印占位图标 / 岛稍后重试）。
        """
        try:
            cats = catalog.build_categories(
                self.lib.names(), self.lib.manifest,
                self.lib.folder_map, self.lib.folder_files)
            idle = cats["idles"][0] if cats["idles"] else None
            pm = self.lib.movie(idle).currentPixmap() if idle else None
        except Exception:
            return None
        if pm is None or pm.isNull():
            return None
        return QPixmap(pm)

    def icon_pixmap(self, size: int = 64):
        """主 sprite 当前帧图标（裁透明留白 + 缩放）；帧未就绪返回 ``None``。

        两个消费方共用：

        - 灵动岛头像 provider（app.py ``_island_icon_pixmap``）：``None`` = 帧未
          就绪，岛侧按 ``dynamic_island._icon_pixmap`` 的契约稍后重试（不缓存 None）；
        - 托盘图标 ``_tray_icon``：拿不到才回退爪印占位图标。

        取图顺序：sprite 当前帧 → idle 首帧（``_tray_icon`` 旧逻辑原样保留）。
        """
        pm = _sprite_current_pixmap(self.sprite)
        if pm is None:
            pm = self._idle_first_frame_pixmap()
        if pm is None:
            return None
        return _crop_icon_pixmap(pm, size)

    def _sync_tray_pet_visibility(self) -> None:
        """托盘弹出前/显隐变更后同步逐只勾选态（外部也可能改过 sprite.visible）。"""
        for sprite, action in list(getattr(self, "_pet_visible_actions", [])):
            try:
                action.setChecked(self._sprite_visible(sprite))
            except RuntimeError:
                continue  # 菜单已销毁（wrapper 失效）：跳过
