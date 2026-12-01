# SPDX-License-Identifier: GPL-3.0-only
"""v1.0 分段设计规格 10-13：反转计数器方向对称性（通过条件在实现前写定，不得修改）。

v0.99 的迟滞计数在首段上行时少计 1 次反转（C4′ dev 生成器自检发现）。本测试：
- 记录该缺陷（v0.99 计数器对 x 与 −x 给出不同结果），作为既有行为的回归守卫；
- 守卫 symmetric 计数器：turns(x) == turns(−x)；首段下行时与 v0.99 逐位相同；
  首段上行且有反转时恰多 1；平台台阶序列的反转数 = 方向改变次数。
"""

from __future__ import annotations

import numpy as np
import pytest

from acouscope.analysis.cavity_type import (
    TURNS_COUNTER_SYMMETRIC,
    TURNS_COUNTER_V099,
    TURNS_COUNTERS,
    _hysteretic_turns_pos,
    _hysteretic_turns_pos_sym,
    hysteretic_turns,
    repeat_degree_v2,
)

THR = 10.0


def _steps(levels, n=20, ramp=4):
    """台阶序列：每级 n 帧，级间 ramp 帧线性过渡。"""
    out = [np.full(n, float(levels[0]))]
    for a, b in zip(levels[:-1], levels[1:]):
        out.append(np.linspace(a, b, ramp + 2)[1:-1])
        out.append(np.full(n, float(b)))
    return np.concatenate(out)


def test_v099_defect_documented():
    assert _hysteretic_turns_pos(np.array([0.0, 20.0, 0.0]), THR)[0] == 0
    assert _hysteretic_turns_pos(np.array([0.0, -20.0, 0.0]), THR)[0] == 1


@pytest.mark.parametrize("levels, expected", [
    ([0, 20, 0], 1),
    ([0, 20, 0, 20], 2),
    ([0, 20, 0, 20, 0], 3),
    ([0, 20, 0, 20, 0, 20], 4),
    ([0, 15, 0], 1),
    ([0, 9, 0], 0),
    ([0, 20, 40, 60], 0),
    ([60, 0, 15, 0, 15], 3),
])
def test_symmetric_counts_direction_changes(levels, expected):
    x = _steps(levels)
    assert _hysteretic_turns_pos_sym(x, THR)[0] == expected
    assert _hysteretic_turns_pos_sym(-x, THR)[0] == expected


@pytest.mark.parametrize("seed", range(20))
def test_symmetric_sign_invariant_and_matches_v099_when_first_move_down(seed):
    rng = np.random.default_rng(seed)
    x = np.cumsum(rng.normal(0.0, 4.0, 400))
    s_pos = _hysteretic_turns_pos_sym(x, THR)
    s_neg = _hysteretic_turns_pos_sym(-x, THR)
    assert s_pos[0] == s_neg[0] and s_pos[1] == s_neg[1]
    # 首段方向：自起点累计位移先达 thr 的方向
    up_first = None
    hi = lo = float(x[0])
    for v in x[1:]:
        hi, lo = max(hi, v), min(lo, v)
        if v - lo >= THR:
            up_first = True
            break
        if hi - v >= THR:
            up_first = False
            break
    v99 = _hysteretic_turns_pos(x, THR)[0]
    if up_first is False:
        assert v99 == s_pos[0]
    elif up_first is True and s_pos[0] >= 1:
        assert v99 == s_pos[0] - 1


def test_public_entry_and_bad_name():
    x = _steps([0, 20, 0, 20])
    assert hysteretic_turns(x, THR) == _hysteretic_turns_pos(x, THR)[0]
    assert hysteretic_turns(x, THR, counter=TURNS_COUNTER_SYMMETRIC) == 2
    assert TURNS_COUNTERS == (TURNS_COUNTER_V099, TURNS_COUNTER_SYMMETRIC)
    with pytest.raises(ValueError):
        hysteretic_turns(x, THR, counter="v1")


class _Note:
    def __init__(self, n, fps):
        self.start_s, self.end_s = 0.0, n / fps
        self.state_runs = ((0, n - 1, 0.0, n / fps, "stable"),)


class _Model:
    def __init__(self, notes):
        self.notes = notes


@pytest.mark.parametrize("phase", [0.0, np.pi])
def test_repeat_degree_v2_counter_param(phase):
    fps = 44100.0 / 256.0
    t = np.arange(int(1.0 * fps)) / fps
    cents = 25.0 * np.sin(2 * np.pi * 3.0 * t + phase)
    f0 = 440.0 * 2.0 ** (cents / 1200.0)
    m = _Model([_Note(f0.size, fps)])
    legacy = repeat_degree_v2(m, f0)[0]["turns"]
    assert repeat_degree_v2(m, f0, counter=TURNS_COUNTER_V099)[0]["turns"] == legacy
    sym = repeat_degree_v2(m, f0, counter=TURNS_COUNTER_SYMMETRIC)[0]["turns"]
    sym_flip = repeat_degree_v2(m, 440.0 * 440.0 / f0, counter=TURNS_COUNTER_SYMMETRIC)[0]["turns"]
    assert sym == sym_flip
    if phase == 0.0:  # 先上行：v0.99 少计 1
        assert legacy == sym - 1
    else:
        assert legacy == sym
    with pytest.raises(ValueError):
        repeat_degree_v2(m, f0, counter="nope")
