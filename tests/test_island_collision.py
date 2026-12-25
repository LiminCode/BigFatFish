# -*- coding: utf-8 -*-
"""撞灵动岛（FLAG_STATIC 静态成员）的弹性规则。"""
from __future__ import annotations

from pet import collision


def _pet(vx=-600.0) -> collision.MemberState:
    return collision.MemberState(
        runtime_id="pet", x=100.0, y=100.0, radius_x=50.0, radius_y=50.0,
        circles=[[100.0, 100.0, 50.0]], vx=vx)


def _island_state() -> collision.MemberState:
    return collision.MemberState(
        runtime_id="island", x=200.0, y=100.0, radius_x=100.0, radius_y=22.0,
        circles=collision.circles_from_rect(100.0, 78.0, 200.0, 44.0),
        is_infinite_mass=True, flags=collision.FLAG_STATIC)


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
