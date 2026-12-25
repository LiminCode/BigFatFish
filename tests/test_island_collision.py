# -*- coding: utf-8 -*-
"""灵动岛碰撞（本进程直连版，同步硬墙）。

30Hz 检测/结算已整体移除（issue #146 实机教训）：岛改为屏幕边界式位置硬墙，
在统一位置出口 move_window_towwards 里同步钳制，杜绝采样间隙导致的抽搐。
"""
from __future__ import annotations



from pet import collision
def _pet(runtime_id="pet", x=100.0, y=100.0, vx=-600.0, flags=0) -> collision.MemberState:
    return collision.MemberState(
        runtime_id=runtime_id, x=x, y=y, radius_x=50.0, radius_y=50.0,
        vx=vx, vy=0.0, flags=collision.FLAG_VISIBLE | collision.FLAG_COLLISION_ENABLED | flags,
    )


def _island_state(flags=collision.FLAG_STATIC) -> collision.MemberState:
    return collision.MemberState(
        runtime_id="island", x=200.0, y=100.0, radius_x=100.0, radius_y=22.0,
        vx=0.0, vy=0.0, is_infinite_mass=True,
        flags=collision.FLAG_VISIBLE | collision.FLAG_COLLISION_ENABLED | flags,
    )


# ------------------------------------------------------------ 弹性规则（通用求解器）
def test_static_wall_boosts_restitution_pet_bounces_off_faster():
    """FLAG_STATIC 静态岛加速弹开（e=1.3）：撞岛比撞墙弹得更快，像撞弹床。"""
    pet = _pet(vx=600.0)  # 肥鱼在岛左侧，向右（+x）撞岛
    island = _island_state()
    # nx=-1：法线从 A(岛) 指向 B(肥鱼)，接近速度 vn = 600*(-1) < 0
    jn, dvx_a, _dvy_a, dvx_b, _dvy_b = collision.solve_collision_impulse(
        island, pet, -1.0, 0.0,
        restitution=0.82, friction=0.08, impulse_cap=9000.0)
    assert jn > 0
    assert dvx_a == 0.0  # 岛无限质量，不动
    # e=1.3 加速反弹：肥鱼末速 = 600 * (-1.3) = -780（比入射更快地弹回）
    assert pet.vx + dvx_b < -600.0


def test_static_wall_low_speed_contact_stays_dead():
    """低速贴上岛不抖动：接近速度低于阈值仍 e=0（只挡不弹）。"""
    pet = _pet(vx=50.0)  # 低于 IMPULSE_MIN_APPROACH_SPEED(80)
    island = _island_state()
    _jn, _dva, _dva2, dvx_b, _dvb = collision.solve_collision_impulse(
        island, pet, -1.0, 0.0,
        restitution=0.82, friction=0.08, impulse_cap=9000.0)
    # e=0：仅消除接近速度，不反转、不加速
    assert abs(pet.vx + dvx_b) < 1e-6


def test_static_flag_in_known_mask():
    # 4.4b：协议层已删，直接断言 FLAG_STATIC 是合法旗标位（岛屿墙口径）
    assert collision.FLAG_STATIC & collision.FLAG_VISIBLE == 0
    assert collision.FLAG_STATIC > 0
