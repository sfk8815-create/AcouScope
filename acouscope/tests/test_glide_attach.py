# SPDX-License-Identifier: GPL-3.0-only
"""滑音腔头回挂（v1.0 分段设计规格 10-18）单元测试。通过条件在实现前写定，不得修改。"""

from __future__ import annotations

import numpy as np
import pytest

from acouscope.analysis.glide_attach import (
    GLIDE_ATTACH_MODES,
    GLIDE_ATTACH_PARAMS_V1,
    glide_attach_params,
    reattach_glide_heads,
    segment_from_frames,
)

SR = 44100.0
DT = 256 / SR
P = dict(GLIDE_ATTACH_PARAMS_V1)


def _n(sec):
    return int(round(sec / DT))


def _flat(hz, sec):
    return np.full(_n(sec), float(hz))


def _glide(c_from, c_to, sec, ref=400.0):
    """音分域线性滑音（相对 ref）。"""
    return ref * 2 ** (np.linspace(c_from, c_to, _n(sec), endpoint=False) / 1200.0)


def _gap(sec):
    return np.full(_n(sec), np.nan)


def _build(parts):
    f0 = np.concatenate(parts)
    t = np.arange(f0.size) * DT
    return t, f0


def _seg(t, f0, i, j, state="stable"):
    return segment_from_frames(t, f0, np.ones_like(f0), i, j, [(i, j, 0.0, 0.0, state)])


def _bounds(segs):
    return [(int(s.state_runs[0][0]), int(s.state_runs[-1][1])) for s in segs]


def _cents(a, b):
    return 1200.0 * np.log2(a / b)


# ---------------------------------------------------------------- ② 整段并入短段
def _case_fragment():
    """L 300 Hz 0.5 s ｜ 静音 0.1 s ｜ 250 音分滑音 0.25 s ｜ S 400 Hz 0.5 s；
    HMM 式切分：滑音前 0.12 s 为短段 P，其余滑音并入 S。"""
    parts = [_flat(300.0, 0.5), _gap(0.1), _glide(-250, 0, 0.25), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    a = _n(0.5)
    g0 = a + _n(0.1)
    p1 = g0 + _n(0.12)
    end = f0.size - 1
    segs = [_seg(t, f0, 0, a - 1), _seg(t, f0, g0, p1 - 1), _seg(t, f0, p1, end)]
    return t, f0, segs, g0


def test_rule2_short_glide_fragment_attached():
    t, f0, segs, g0 = _case_fragment()
    before = segs[2].head_deviation_cents
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert len(out) == 2
    assert out[0] is segs[0]
    assert _bounds(out)[1] == (g0, f0.size - 1)
    assert out[1].head_deviation_cents < -150.0
    assert out[1].head_deviation_cents < before - 50.0


def test_chain_two_fragments_attached():
    parts = [_flat(300.0, 0.5), _gap(0.1), _glide(-250, 0, 0.25), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    a = _n(0.5)
    g0 = a + _n(0.1)
    p1, p2 = g0 + _n(0.09), g0 + _n(0.18)
    segs = [_seg(t, f0, 0, a - 1), _seg(t, f0, g0, p1 - 1), _seg(t, f0, p1, p2 - 1),
            _seg(t, f0, p2, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert len(out) == 2 and _bounds(out)[1] == (g0, f0.size - 1)


def test_flat_short_note_not_attached():
    """前面紧挨着的是 0.15 s 的平稳短音（高 200 音分）：有平台、无离开段 ⇒ 不变。"""
    parts = [_flat(400.0 * 2 ** (200 / 1200), 0.15), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    a = _n(0.15)
    segs = [_seg(t, f0, 0, a - 1), _seg(t, f0, a, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert all(x is y for x, y in zip(out, segs)) and len(out) == 2


def test_fragment_moving_away_not_attached():
    """短段背离 S 移动（−100 → −200 音分），S 在 0 音分 ⇒ 不变。"""
    parts = [_glide(-100, -200, 0.12), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    a = _n(0.12)
    segs = [_seg(t, f0, 0, a - 1), _seg(t, f0, a, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert all(x is y for x, y in zip(out, segs)) and len(out) == 2


def test_discontinuous_fragment_not_attached():
    """滑音末端与 S 首端相差 150 音分（跳进）⇒ 不变。"""
    parts = [_glide(-300, -150, 0.15), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    a = _n(0.15)
    segs = [_seg(t, f0, 0, a - 1), _seg(t, f0, a, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert all(x is y for x, y in zip(out, segs)) and len(out) == 2


def test_silence_blocks_attachment():
    parts = [_glide(-250, -40, 0.15), _gap(4 * DT), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    a = _n(0.15)
    segs = [_seg(t, f0, 0, a - 1), _seg(t, f0, a + 4, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert all(x is y for x, y in zip(out, segs)) and len(out) == 2


# ---------------------------------------------------------------- ① 未归段帧
def test_rule1_unassigned_glide_frames_attached():
    parts = [_gap(0.1), _glide(-250, 0, 0.20), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    g0 = _n(0.1)
    s0 = g0 + _n(0.20)
    segs = [_seg(t, f0, s0, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert len(out) == 1 and _bounds(out)[0] == (g0, f0.size - 1)
    assert out[0].head_deviation_cents < -150.0
    assert out[0].state_runs[0][4] == "inter"


def test_head_max_cap():
    parts = [_gap(0.1), _glide(-400, 0, 0.80), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    s0 = _n(0.1) + _n(0.80)
    out = reattach_glide_heads([_seg(t, f0, s0, f0.size - 1)], t, f0, params=P)
    i0 = _bounds(out)[0][0]
    assert (s0 - i0) * DT <= P["head_max_s"] + DT
    assert (s0 - i0) * DT >= P["head_max_s"] - 2 * DT


# ---------------------------------------------------------------- ③ 切前音段尾
def _case_tail(span, jump=0.0):
    """L：−300 音分平稳 0.6 s，末尾 0.15 s 滑音上行 span 音分（仍在 L 内）；S 紧接，
    音高 = 滑音终点 + 20 音分 + jump。"""
    c_s = 300.0
    parts = [np.full(_n(0.6), 400.0 * 2 ** (-c_s / 1200)),
             _glide(-c_s, -c_s + span, 0.15),
             np.full(_n(0.5), 400.0 * 2 ** ((-c_s + span + jump + 20) / 1200))]
    t, f0 = _build(parts)
    a = _n(0.6) + _n(0.15)
    segs = [_seg(t, f0, 0, a - 1), _seg(t, f0, a, f0.size - 1)]
    return t, f0, segs, _n(0.6)


def test_rule3_cut_previous_tail():
    t, f0, segs, g0 = _case_tail(280.0)
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert len(out) == 2
    (l0, l1), (s0, s1) = _bounds(out)
    assert l0 == 0 and s1 == f0.size - 1 and l1 + 1 == s0
    assert g0 - 2 <= s0 <= g0 + _n(0.03)
    assert abs(out[0].tail_deviation_cents) < 10.0
    assert out[1].head_deviation_cents < -100.0


def test_rule3_small_span_not_cut():
    """尾部滑音 90 音分：离开段跨度约 65 音分 < 100 ⇒ 不切（连续性与总移动量都满足）。"""
    t, f0, segs, g0 = _case_tail(90.0)
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert all(x is y for x, y in zip(out, segs))


def test_rule3_discontinuous_not_cut():
    t, f0, segs, g0 = _case_tail(200.0, jump=150.0)
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert all(x is y for x, y in zip(out, segs))


def test_vibrato_tail_then_jump_not_cut():
    tt = np.arange(_n(0.8)) * DT
    l = 300.0 * 2 ** (30.0 * np.sin(2 * np.pi * 6.0 * tt) / 1200.0)
    t, f0 = _build([l, _flat(300.0 * 2 ** (200 / 1200), 0.5)])
    a = l.size
    segs = [_seg(t, f0, 0, a - 1), _seg(t, f0, a, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert all(x is y for x, y in zip(out, segs))


# ---------------------------------------------------------------- 通用性质
def test_off_identity_and_inputs_not_mutated():
    t, f0, segs, g0 = _case_fragment()
    f0c, tc = f0.copy(), t.copy()
    snap = [(s.start_s, s.end_s, s.f0_hz, s.state_runs, s.head_deviation_cents) for s in segs]
    off = reattach_glide_heads(segs, t, f0, params=None)
    assert off == segs and all(x is y for x, y in zip(off, segs))
    reattach_glide_heads(segs, t, f0, params=P)
    assert np.array_equal(f0, f0c, equal_nan=True) and np.array_equal(t, tc)
    assert snap == [(s.start_s, s.end_s, s.f0_hz, s.state_runs, s.head_deviation_cents) for s in segs]


@pytest.mark.parametrize("shift", [-37.0, 23.0, 50.0])
def test_invariant_to_global_pitch_shift(shift):
    t, f0, segs, g0 = _case_fragment()
    k = 2 ** (shift / 1200.0)
    segs_k = [segment_from_frames(t, f0 * k, np.ones_like(f0), *b, [(b[0], b[1], 0, 0, "stable")])
              for b in _bounds(segs)]
    a = reattach_glide_heads(segs, t, f0, params=P)
    b = reattach_glide_heads(segs_k, t, f0 * k, params=P)
    assert _bounds(a) == _bounds(b)
    for x, y in zip(a, b):
        assert x.head_deviation_cents == pytest.approx(y.head_deviation_cents, abs=1e-6)


def test_modes_and_params():
    assert GLIDE_ATTACH_MODES == ("off", "v1")
    assert glide_attach_params("off") is None
    assert glide_attach_params("v1") == GLIDE_ATTACH_PARAMS_V1
    assert glide_attach_params("v1") is not GLIDE_ATTACH_PARAMS_V1
    with pytest.raises(ValueError):
        glide_attach_params("v2")


def test_integration_note_hmm_large_glide():
    """真实 NoteHMM：250 音分滑音被切出；回挂后目标音段头偏离 < −120 音分。"""
    from acouscope.analysis.note_hmm import NoteHMM
    from acouscope.analysis.pitch_grid import build_pitch_grid

    rng = np.random.default_rng(1)
    parts = [_flat(300.0, 0.5), _gap(0.1), _glide(-250, 0, 0.25), _flat(400.0, 0.6)]
    t, f0 = _build(parts)
    f0 = f0 * 2 ** (rng.normal(0.0, 3.0, f0.size) / 1200.0)
    base = NoteHMM().segment(t, f0, None)
    got = reattach_glide_heads(base, t, f0, params=P)
    g0 = _n(0.6)
    tgt = [s for s in got if s.end_s >= t[-1] - 0.05][-1]
    assert int(tgt.state_runs[0][0]) <= g0 + _n(0.03)
    assert tgt.head_deviation_cents < -120.0
    old = [s for s in base if s.end_s >= t[-1] - 0.05][-1]
    assert tgt.head_deviation_cents < (old.head_deviation_cents or 0.0) - 50.0
    # build_pitch_grid：默认与 NoteHMM 原样一致；给参数则等于回挂结果
    m0 = build_pitch_grid(t, f0, None, segmenter="hmm")
    assert [(n.start_s, n.end_s, n.head_deviation_cents) for n in m0.notes] == \
        [(s.start_s, s.end_s, s.head_deviation_cents) for s in base]
    m1 = build_pitch_grid(t, f0, None, segmenter="hmm", glide_attach=P)
    assert [(n.start_s, n.end_s, n.head_deviation_cents) for n in m1.notes] == \
        [(s.start_s, s.end_s, s.head_deviation_cents) for s in got]


def test_short_fragment_with_plateau_only_its_glide_is_cut():
    """0.2 s 短段 = 0.1 s 平稳（−200 音分）＋ 0.1 s 上行滑音：有平台 ⇒ 只切滑音部分，短音保留。"""
    parts = [_gap(0.1), _glide(-200, -200, 0.10), _glide(-200, 0, 0.10), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    p0 = _n(0.1)
    g0 = p0 + _n(0.10)
    s0 = g0 + _n(0.10)
    segs = [_seg(t, f0, p0, s0 - 1), _seg(t, f0, s0, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert len(out) == 2
    (a0, a1), (b0, b1) = _bounds(out)
    assert a0 == p0 and a1 >= p0 + _n(0.08) - 1
    assert g0 <= b0 <= g0 + _n(0.04) and b1 == f0.size - 1


def test_unassigned_frames_with_reversal_only_monotone_suffix():
    """未归段帧先起伏（−200 → −100 → −200）再滑入 S：只挂最后的单向段。"""
    parts = [_gap(0.1), _glide(-200, -100, 0.10), _glide(-100, -200, 0.10), _glide(-200, 0, 0.15),
             _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    g0 = _n(0.1) + _n(0.20)
    s0 = g0 + _n(0.15)
    out = reattach_glide_heads([_seg(t, f0, s0, f0.size - 1)], t, f0, params=P)
    i0 = _bounds(out)[0][0]
    assert g0 - _n(0.03) <= i0 <= g0 + 2


def test_flat_short_fragment_before_target_blocks_chain():
    """S 前紧挨 0.07 s 平稳短段（−45 音分）、再前是上行滑音段：短段自身不朝 S 移动 ⇒ S 不变；
    该短段本身作目标时吸收前面的滑音段。"""
    parts = [_gap(0.1), _glide(-250, -60, 0.12), _flat(400.0 * 2 ** (-45 / 1200), 0.07), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    a = _n(0.1)
    b = a + _n(0.12)
    c = b + _n(0.07)
    segs = [_seg(t, f0, a, b - 1), _seg(t, f0, b, c - 1), _seg(t, f0, c, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert len(out) == 2
    assert out[-1] is segs[-1]
    assert _bounds(out)[0] == (a, c - 1)


def test_silence_blocks_unassigned_frames():
    """滑音末端与 S 连续（≤ 50 音分），但中间隔 4 帧无效（静音）⇒ 不挂。"""
    parts = [_gap(0.1), _glide(-250, -15, 0.15), _gap(4 * DT), _flat(400.0, 0.5)]
    t, f0 = _build(parts)
    s0 = _n(0.1) + _n(0.15) + 4
    segs = [_seg(t, f0, s0, f0.size - 1)]
    out = reattach_glide_heads(segs, t, f0, params=P)
    assert out[0] is segs[0]
