# -*- coding: utf-8 -*-
"""pet/collision.py（纯几何 / 冲量 / 分离）单元测试：圆链与扫掠、质量、三种速度方向、
无限质量、动量守恒、多体分离收敛、重合圆心的稳定方向、合速度软上限。"""

from __future__ import annotations

import math
import pytest

from pet import collision
from pet import physics


def _member(runtime_id, x, y=0.0, radius=50.0, **kw) -> collision.MemberState:
    """圆形成员。"""
    return collision.MemberState(runtime_id=runtime_id, x=x, y=y, radius_x=radius,
                                 radius_y=radius, circles=[[x, y, radius]], **kw)


class TestCollisionCircleChain:
    def test_circle_chain_horizontal_vertical_and_square(self):
        assert collision.circles_from_rect(10, 20, 100, 40) == [
            [30.0, 40.0, 20.0], [60.0, 40.0, 20.0], [90.0, 40.0, 20.0]]
        assert collision.circles_from_rect(10, 20, 40, 100) == [
            [30.0, 40.0, 20.0], [30.0, 70.0, 20.0], [30.0, 100.0, 20.0]]
        assert collision.circles_from_rect(10, 20, 50, 50) == [
            [35.0, 45.0, 25.0], [35.0, 45.0, 25.0], [35.0, 45.0, 25.0]]

    def test_circle_pair_tangent_one_pixel_overlap_and_separation(self):
        a = [[0.0, 0.0, 10.0]]
        b = [[20.0, 0.0, 10.0]]
        assert collision.check_collision_circles(a, b)[0] is False
        b[0][0] = 19.0
        result = collision.check_collision_circles(a, b)
        assert result[0] is True and result[3] == pytest.approx(1.0)
        b[0][0] = 21.0
        assert collision.check_collision_circles(a, b)[0] is False

    def test_concentric_circles_use_a_stable_direction(self):
        """圆心完全重合：方向由两 ID 决定，交换顺序恰好反向，重复调用不变。"""
        circle = [[100.0, 100.0, 50.0]]
        hit, nx, ny, overlap, _, _ = collision.check_collision_circles(circle, circle, "a", "b")
        back = collision.check_collision_circles(circle, circle, "b", "a")
        assert hit and overlap == 100.0 and math.hypot(nx, ny) == pytest.approx(1.0)
        assert (back[1], back[2]) == (-nx, -ny)
        assert collision.check_collision_circles(circle, circle, "a", "b")[1:3] == (nx, ny)

    def test_diagonal_chain_collision(self):
        circles_a = collision.circles_from_rect(-50, -20, 100, 40)
        circles_b = collision.circles_from_rect(35, 5, 40, 100)
        assert collision.check_collision_circles(circles_a, circles_b)[0] is True

    def test_swept_circle_chain_detects_fast_crossing(self):
        result = collision.swept_circle_chain_collision(
            [[0.0, 0.0, 30.0]], [[450.0, 0.0, 30.0]],
            [[225.0, 0.0, 30.0]], [[225.0, 0.0, 30.0]],
        )
        assert result[0] is True
        # TOI 语义：首次接触时 A 圆心在 225 − (30+30) = 165
        assert result[4] == pytest.approx(165.0)
        assert result[5] == pytest.approx(0.0)

    def test_swept_circle_chain_low_speed_non_crossing_does_not_trigger(self):
        result = collision.swept_circle_chain_collision(
            [[0.0, 0.0, 10.0]], [[5.0, 0.0, 10.0]],
            [[100.0, 0.0, 10.0]], [[100.0, 0.0, 10.0]],
        )
        assert result is None

    def test_swept_circle_chain_tangent_path_triggers(self):
        result = collision.swept_circle_chain_collision(
            [[0.0, 0.0, 10.0]], [[50.0, 0.0, 10.0]],
            [[30.0, 20.0, 10.0]], [[30.0, 20.0, 10.0]],
        )
        assert result[0] is True
        # 相切也判定接触；扫掠接触的 overlap 固定为小正值 1.0
        assert result[3] == pytest.approx(1.0)
        assert result[4] == pytest.approx(30.0)

    def test_swept_circle_chain_receding_path_does_not_trigger(self):
        result = collision.swept_circle_chain_collision(
            [[0.0, 0.0, 10.0]], [[-100.0, 0.0, 10.0]],
            [[30.0, 0.0, 10.0]], [[30.0, 0.0, 10.0]],
        )
        assert result is None


def test_mass_follows_the_square_of_the_scale_within_limits():
    assert collision.calculate_mass(0.72) == pytest.approx(1.0)      # 基准
    assert collision.calculate_mass(1.44) == 2.5                     # 2² = 4 → 上限
    assert collision.calculate_mass(0.36) == 0.5                     # 0.5² = 0.25 → 下限
    assert collision.calculate_mass(0.72, 1.5) == pytest.approx(1.5)  # 用户的全局倍率


class TestCollisionImpulseAndMomentum:
    """冲量求解、3 种相对速度方向、动量守恒及无限质量测试。"""

    def test_three_velocity_directions(self):
        """测试 3 种速度方向：正碰、斜碰擦边、相背分离。"""
        # 1. 正碰 (Head-on)
        m1 = _member("p1", 0.0, 0.0, vx=200.0, vy=0.0, mass=1.0)
        m2 = _member("p2", 80.0, 0.0, vx=-200.0, vy=0.0, mass=1.0)
        nx, ny = 1.0, 0.0  # p1 指向 p2
        j1, dvx_a1, dvy_a1, dvx_b1, dvy_b1 = collision.solve_collision_impulse(m1, m2, nx, ny, restitution=0.82)
        assert j1 > 0.0
        assert dvx_a1 < 0.0  # p1 向左反弹
        assert dvx_b1 > 0.0  # p2 向右反弹

        # 2. 斜碰擦边 (Glancing with friction)
        m3 = _member("p3", 0.0, 0.0, vx=200.0, vy=150.0, mass=1.0)
        m4 = _member("p4", 80.0, 0.0, vx=-200.0, vy=-50.0, mass=1.0)
        j2, dvx_a2, dvy_a2, dvx_b2, dvy_b2 = collision.solve_collision_impulse(m3, m4, nx, ny, restitution=0.82, friction=0.08)
        assert j2 > 0.0
        assert dvy_a2 != 0.0  # 摩擦导致 y 轴速度产生反向调整
        assert dvy_b2 != 0.0

        # 3. 相背分离 (Moving apart) -> 不施加冲量
        m5 = _member("p5", 0.0, 0.0, vx=-200.0, vy=0.0, mass=1.0)
        m6 = _member("p6", 80.0, 0.0, vx=200.0, vy=0.0, mass=1.0)
        j3, dvx_a3, dvy_a3, dvx_b3, dvy_b3 = collision.solve_collision_impulse(m5, m6, nx, ny, restitution=0.82)
        assert j3 == 0.0
        assert dvx_a3 == 0.0 and dvy_a3 == 0.0
        assert dvx_b3 == 0.0 and dvy_b3 == 0.0

    def test_momentum_conservation_error_less_than_1e_6(self):
        """验证弹性+摩擦碰撞下系统的总动量严格守恒（误差 < 1e-6）。"""
        m_a_val = 1.25
        m_b_val = 2.40
        m1 = _member("p1", 0.0, 0.0, vx=350.0, vy=-120.0, mass=m_a_val)
        m2 = _member("p2", 70.0, 30.0, vx=-180.0, vy=260.0, mass=m_b_val)

        # 计算法线
        dist = math.hypot(70.0, 30.0)
        nx = 70.0 / dist
        ny = 30.0 / dist

        # 碰撞前动量
        p_x_before = m1.mass * m1.vx + m2.mass * m2.vx
        p_y_before = m1.mass * m1.vy + m2.mass * m2.vy

        j, dvx_a, dvy_a, dvx_b, dvy_b = collision.solve_collision_impulse(
            m1, m2, nx, ny, restitution=0.82, friction=0.08,
        )
        assert j > 0

        # 碰撞后速度
        v1_x_after = m1.vx + dvx_a
        v1_y_after = m1.vy + dvy_a
        v2_x_after = m2.vx + dvx_b
        v2_y_after = m2.vy + dvy_b

        # 碰撞后动量
        p_x_after = m1.mass * v1_x_after + m2.mass * v2_x_after
        p_y_after = m1.mass * v1_y_after + m2.mass * v2_y_after

        assert abs(p_x_after - p_x_before) < 1e-6
        assert abs(p_y_after - p_y_before) < 1e-6

    def test_zero_and_infinite_mass_interactions(self):
        """测试零质量与无限质量（如拖拽、锁定状态）。"""
        # Case A: 一个无限质量 (如被锁定的肥鱼)，一个普通质量
        m_fixed = _member("fixed", 100.0, 0.0, vx=0.0, vy=0.0, mass=1.0, is_infinite_mass=True)
        m_dynamic = _member("dyn", 20.0, 0.0, vx=400.0, vy=0.0, mass=1.5)

        _, dvx_dyn, dvy_dyn, dvx_fix, dvy_fix = collision.solve_collision_impulse(
            m_dynamic, m_fixed, 1.0, 0.0, restitution=0.82,
        )
        # 固定体速度不受任何影响
        assert dvx_fix == 0.0 and dvy_fix == 0.0
        # 任一方无限质量时 e=0，动态体只消除接近速度，不被放大反弹
        assert dvx_dyn == pytest.approx(-400.0, abs=1e-3)

        # Case B: 两个都无限质量 -> 无速度冲量
        m_fixed2 = _member("fixed2", 60.0, 0.0, vx=100.0, vy=0.0, is_infinite_mass=True)
        j, dvx_a, dvy_a, dvx_b, dvy_b = collision.solve_collision_impulse(
            m_fixed, m_fixed2, 1.0, 0.0,
        )
        assert j == 0.0
        assert dvx_a == 0.0 and dvx_b == 0.0

    def test_infinite_mass_pushes_target_at_drag_speed_without_amplification(self):
        dragging = _member("drag", 0.0, 0.0, vx=500.0, vy=0.0, is_infinite_mass=True)
        target = _member("target", 80.0, 0.0, vx=0.0, vy=0.0, mass=1.0)
        _, dvx_drag, _, dvx_target, _ = collision.solve_collision_impulse(
            dragging, target, 1.0, 0.0, restitution=0.82,
        )
        assert dvx_drag == 0.0
        assert dvx_target == pytest.approx(500.0)

    def test_finite_mass_collision_keeps_configured_restitution(self):
        moving = _member("moving", 0.0, 0.0, vx=500.0, vy=0.0, mass=1.0)
        target = _member("target", 80.0, 0.0, vx=0.0, vy=0.0, mass=1.0)
        _, dvx_moving, _, dvx_target, _ = collision.solve_collision_impulse(
            moving, target, 1.0, 0.0, restitution=0.82,
        )
        assert dvx_moving == pytest.approx(-455.0)
        assert dvx_target == pytest.approx(455.0)

    def test_low_speed_contact_uses_inelastic_impulse(self):
        """低于 80px/s 的接近用 e=0 非弹性冲量：只挡不弹，低速接触有实体感。"""
        slow_a = _member("slow-a", 0.0, 0.0, vx=0.0, vy=0.0)
        slow_b = _member("slow-b", 80.0, 0.0, vx=-50.0, vy=0.0)
        j, dvx_a, dvy_a, dvx_b, dvy_b = collision.solve_collision_impulse(
            slow_a, slow_b, 1.0, 0.0,
        )
        # e=0：法向接近速度恰好抵消（等质量各半），无反弹放大
        assert j > 0.0
        assert dvx_a == pytest.approx(-25.0)
        assert dvx_b == pytest.approx(25.0)
        vn_after = ((-50.0 + dvx_b) - (0.0 + dvx_a)) * 1.0
        assert vn_after == pytest.approx(0.0)  # 完全非弹性，接近速度归零

        fast_b = _member("fast-b", 80.0, 0.0, vx=-500.0, vy=0.0)
        j, dvx_a, dvy_a, dvx_b, dvy_b = collision.solve_collision_impulse(
            slow_a, fast_b, 1.0, 0.0,
        )
        assert j > 0.0
        assert dvx_a < 0.0 and dvx_b > 0.0
        assert dvy_a == 0.0 and dvy_b == 0.0


class TestPositionSeparationAndMultiBody:
    """位置分离算法、多体/三体碰撞与迭代分离测试。"""

    def test_position_separation_clamping_and_slop(self):
        """测试 60% 分离、min 1px / max 12px、0.5px slop 容差。"""
        inv_ma = 1.0
        inv_mb = 1.0

        # 重叠小于等于 slop (0.5px) -> 不分离
        sep0, dxa0, _, _, _ = collision.calculate_position_separation(0.4, 1.0, 0.0, inv_ma, inv_mb)
        assert sep0 == 0.0 and dxa0 == 0.0

        # 重叠 1.5px: eff_overlap = 1.0, target = 0.6 -> 下限 1.0px
        sep1, dxa1, _, dxb1, _ = collision.calculate_position_separation(1.5, 1.0, 0.0, inv_ma, inv_mb)
        assert sep1 == 1.0
        assert dxa1 == -0.5 and dxb1 == 0.5

        # 重叠 10.5px: eff_overlap = 10.0, target = 6.0 -> 6.0px
        sep2, dxa2, _, dxb2, _ = collision.calculate_position_separation(10.5, 1.0, 0.0, inv_ma, inv_mb)
        assert sep2 == 6.0
        assert dxa2 == -3.0 and dxb2 == 3.0

        # 重叠 40.5px: eff_overlap = 40.0, target = 24.0 -> 上限 12.0px
        sep3, dxa3, _, dxb3, _ = collision.calculate_position_separation(40.5, 1.0, 0.0, inv_ma, inv_mb)
        assert sep3 == 12.0
        assert dxa3 == -6.0 and dxb3 == 6.0

        # 连续 3 tick 强制分离单次最多 4 倍 max_sep
        sep_full, dxa_f, _, dxb_f, _ = collision.calculate_position_separation(
            40.0, 1.0, 0.0, inv_ma, inv_mb, force_full=True,
        )
        assert sep_full == 40.0
        assert dxa_f == -20.0 and dxb_f == 20.0
        sep_capped, _, _, _, _ = collision.calculate_position_separation(
            100.0, 1.0, 0.0, inv_ma, inv_mb, force_full=True,
        )
        assert sep_capped <= 48.0

    def test_multi_body_three_bodies_collision(self):
        """测试三体同时重叠：向量合并与迭代分离后跨 tick 收敛（plan4 §6.4：
        单 tick 最多 4 轮迭代，残余重叠由后续 tick 继续修正，绝不死循环）。"""
        # 构造三只肥鱼紧密排列在一条线上 (A, B, C)
        # 半径均为 50px，A 在 x=0, B 在 x=70 (与 A 重叠 30), C 在 x=140 (与 B 重叠 30)
        mA = _member("A", 0.0, 0.0, vx=100.0, vy=0.0)
        mB = _member("B", 70.0, 0.0, vx=0.0, vy=0.0)
        mC = _member("C", 140.0, 0.0, vx=-100.0, vy=0.0)

        # 连续重叠历史，让其触发 force_full 以彻底推开
        history = {"A|B": 3, "B|C": 3}

        impulses, combined, new_history = collision.solve_multi_body_collision(
            [mA, mB, mC], tick=1, overlap_history=history, max_separation_iterations=4,
        )

        assert len(impulses) == 2  # A|B 和 B|C 两个 pair
        assert "A" in combined and "B" in combined and "C" in combined

        # 中间体 B 被两侧对称拉扯时单 tick 4 轮迭代只能几何级收敛（残余可非零），
        # 按 plan4 约定跨 tick 继续修正：模拟后续 tick 直至收敛，验证不死循环且最终 < 0.5px
        members = {"A": mA, "B": mB, "C": mC}
        pos = {k: [m.x + combined[k][2], m.y + combined[k][3]] for k, m in members.items()}

        def overlap_of(id1, id2):
            return max(0.0, 100.0 - math.dist(pos[id1], pos[id2]))

        # 首 tick 后必须有实质进展（重叠显著下降）
        assert overlap_of("A", "B") < 30.0
        assert overlap_of("B", "C") < 30.0

        # 模拟后续 tick：速度清零只测分离收敛（静止堆叠场景）
        for tick in range(2, 9):
            cur = [
                _member(k, pos[k][0], pos[k][1], vx=0.0, vy=0.0)
                for k in ("A", "B", "C")
            ]
            _, combined, history = collision.solve_multi_body_collision(
                cur, tick=tick, overlap_history=history, max_separation_iterations=4,
            )
            for k in ("A", "B", "C"):
                pos[k][0] += combined[k][2]
                pos[k][1] += combined[k][3]
            if overlap_of("A", "B") < 0.5 and overlap_of("B", "C") < 0.5:
                break

        assert overlap_of("A", "B") < 0.5
        assert overlap_of("B", "C") < 0.5

    def test_force_full_clears_normal_approach_velocity(self):
        """连续重叠第 3 tick（force_full）：完整分离并把法向接近速度置零，不再反弹抖动。

        plan4 §4.2：连续 3 个 tick 仍重叠时强制完整分离一次并把法向接近速度置零。
        只清相向分量、不动切向：分离后下一 tick 不再产生反弹冲量。
        """
        m1 = _member("A", 0.0, 0.0, vx=80.0, vy=30.0, mass=1.0)
        m2 = _member("B", 60.0, 0.0, vx=-80.0, vy=-10.0, mass=1.0)
        history = {"A|B": 2}  # 前两 tick 已连续重叠，本次为第 3 tick
        impulses, combined, new_history = collision.solve_multi_body_collision(
            [m1, m2], tick=3, overlap_history=history, restitution=0.82,
        )

        assert new_history["A|B"] == 0
        assert len(impulses) == 1
        res = impulses[0]
        # force_full：40px 重叠一次完整修正（无 min/max 截断）
        assert res.sep == pytest.approx(40.0, abs=1e-6)
        # 法向接近速度置零：施加冲量后相对法向速度 == 0
        # （若走正常恢复系数 0.82 会反弹为 vn_after ≈ +131.2）
        vn_after = ((m2.vx + res.dvx_b) - (m1.vx + res.dvx_a)) * res.nx + \
                   ((m2.vy + res.dvy_b) - (m1.vy + res.dvy_a)) * res.ny
        assert vn_after == pytest.approx(0.0, abs=1e-6)
        # 只清相向分量：切向速度分量不被改动（dvy 增量为 0）
        assert res.dvy_a == pytest.approx(0.0, abs=1e-9)
        assert res.dvy_b == pytest.approx(0.0, abs=1e-9)
        # 分离后中心距 == 半径和，下一 tick 不再碰撞/产生冲量（不反弹抖动）
        pos_a = m1.x + combined["A"][2]
        pos_b = m2.x + combined["B"][2]
        assert pos_b - pos_a == pytest.approx(100.0, abs=1e-6)
        settled_a = _member("A", pos_a, 0.0, vx=0.0, vy=30.0, mass=1.0)
        settled_b = _member("B", pos_b, 0.0, vx=0.0, vy=-10.0, mass=1.0)
        impulses4, _, _ = collision.solve_multi_body_collision(
            [settled_a, settled_b], tick=4, overlap_history=new_history,
        )
        assert impulses4 == []

    def test_persistent_low_speed_contact_only_separates(self):
        """低速重叠连续 10 tick：分离最终完成，非弹性冲量无反弹放大、不抖动。"""
        a_x, b_x = 0.0, 80.0
        history = {}
        max_dv = 0.0
        for tick in range(10):
            a = _member("A", a_x, 0.0, vx=0.0, vy=0.0)
            b = _member("B", b_x, 0.0, vx=-1.0, vy=0.0)
            impulses, combined, history = collision.solve_multi_body_collision(
                [a, b], tick=tick, overlap_history=history,
            )
            # 非弹性接触：速度增量只抵消接近速度（-1px/s），绝不放大成反弹
            for item in impulses:
                max_dv = max(max_dv, abs(item.dvx_a), abs(item.dvx_b))
            a_x += combined["A"][2]
            b_x += combined["B"][2]

        assert max_dv <= 1.0 + 1e-6  # 只挡不弹
        assert 100.0 - (b_x - a_x) < 0.5


class TestPhysicsSoftClampSpeedIntegration:
    """验证冲量加到速度后与 physics.soft_clamp_speed 的总速度钳制集成。"""

    def test_combined_speed_9000_plus_9000_does_not_exceed_cap(self):
        """输入极限分量 9000 + 9000，经 soft_clamp_speed 钳制后严格不超过 cap。"""
        # 测试所有力度档位
        for strength, cap in physics.THROW_STRENGTH_CAPS.items():
            # 客户端初始速度 vx=9000, vy=9000，又收到 impulse 增量 dvx=9000, dvy=9000
            init_vx, init_vy = 9000.0, 9000.0
            dvx, dvy = 9000.0, 9000.0

            raw_vx = init_vx + dvx
            raw_vy = init_vy + dvy
            raw_speed = math.hypot(raw_vx, raw_vy)
            assert raw_speed > 25000.0  # 极大速度

            # 客户端应用 soft_clamp_speed
            clamped_speed = physics.soft_clamp_speed(raw_speed, cap=cap)
            assert clamped_speed <= cap
            # 软膝曲线渐近保证严格小于 cap
            assert clamped_speed < cap
            # 输入约 2.8~7 倍 cap（随档位不同）时软膝输出应已吃满 90% 以上
            assert clamped_speed > cap * 0.9

            # 还原分量
            ratio = clamped_speed / raw_speed
            final_vx = raw_vx * ratio
            final_vy = raw_vy * ratio
            final_speed = math.hypot(final_vx, final_vy)

            assert final_speed == pytest.approx(clamped_speed, abs=1e-5)
            assert final_speed < cap
