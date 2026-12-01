# SPDX-License-Identifier: GPL-3.0-only
"""v1.0 分段设计规格 L2 音腔段层单元测试（10-3、10-5；通过条件在实现前写定，不得修改）。

判型、分母一律调用平台既有函数（classify_cavity_type、classify_segment），本测试
同时守卫"L2 段行可被平台机制直接消费"。
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from acouscope.analysis.cavity_type import classify_cavity_type
from acouscope.analysis.denominator import classify_segment
from acouscope.analysis.qiang_layer import (
    ATTACHES,
    BOUNDARIES,
    CORES,
    MAIN_COMBO,
    QIANG_PARAMS_V1,
    build_qiang_segments,
    combo_key,
    qiang_params_snapshot,
    qiang_rows,
)

SR = 44100.0
HOP = 256
DT = HOP / SR
CRIT = 17  # 判据窗 0.10 s 在本帧移下的帧数（平台 criterion_window_frames 口径）
TAU = 15.0


def _t(n, t0=0.0):
    return t0 + np.arange(n) * DT


def _n(sec):
    return int(round(sec / DT))


def _note(t, i, j):
    return SimpleNamespace(start_s=float(t[i]), end_s=float(t[j]),
                           state_runs=((i, j, float(t[i]), float(t[j]), "stable"),))


def _glide(f_a, f_b, sec):
    return np.geomspace(f_a, f_b, _n(sec), endpoint=False)


def _cents(a, b):
    return 1200.0 * np.log2(a / b)


def _label(row):
    cls = classify_segment(row, criterion_window_frames=CRIT, tau_cents=TAU)
    if not cls["in_denominator_body"]:
        return "不可判"
    return classify_cavity_type(row, tau_cents=TAU)


def _vib(f, depth, rate, sec, phase=0.0):
    tt = np.arange(_n(sec)) * DT
    return f * 2 ** (depth * np.sin(2 * np.pi * rate * tt + phase) / 1200.0)


# ---------------------------------------------------------------- T1 滑音 + 稳定
def _t1():
    g = _glide(345.0, 400.0, 0.19)
    s = np.full(_n(0.30), 400.0)
    f0 = np.concatenate([g, s])
    t = _t(f0.size, 1.0)
    return t, f0, [_note(t, g.size, f0.size - 1)], g.size


@pytest.mark.parametrize("boundary", BOUNDARIES)
@pytest.mark.parametrize("core", CORES)
@pytest.mark.parametrize("attach", ATTACHES)
def test_t1_glide_becomes_head(boundary, core, attach):
    t, f0, l1, ng = _t1()
    segs = build_qiang_segments(t, f0, l1, boundary=boundary, core=core, attach=attach, onsets=[t[0]])
    assert len(segs) == 1
    s = segs[0]
    assert s.head_start_s == pytest.approx(t[0])
    assert s.head_dur_s >= 0.12  # 滑音中偏离核 > 50 音分的部分（约 0.15 s）全在腔头
    assert s.head_deviation_cents < -100.0
    assert s.core_f0_hz == pytest.approx(400.0)
    assert _label(qiang_rows(segs)[0]) == "上趋"


def test_t1_f0_core_needs_no_l1():
    t, f0, _l1, _ = _t1()
    segs = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])
    assert len(segs) == 1 and segs[0].head_deviation_cents < -100.0 and segs[0].l1_segment_ids == ()
    assert build_qiang_segments(t, f0, [], core="l1", onsets=[t[0]])[0].core_start_s is None


# ---------------------------------------------------------------- T2 同弓换音
def _t2():
    a = np.full(_n(0.30), 400.0)
    g = _glide(400.0, 345.0, 0.10)
    b = np.full(_n(0.30), 345.0)
    f0 = np.concatenate([a, g, b])
    t = _t(f0.size)
    return t, f0, [_note(t, 0, a.size - 1), _note(t, a.size + g.size, f0.size - 1)], a.size, g


@pytest.mark.parametrize("core", CORES)
def test_t2_same_bow_change_next(core):
    t, f0, l1, na, g = _t2()
    segs = build_qiang_segments(t, f0, l1, boundary="onset", core=core, attach="next", onsets=[t[0]])
    assert len(segs) == 2 and all(s.intra_onset_split and s.n_cores_in_interval == 2 for s in segs)
    s1, s2 = segs
    assert s1.tail_dur_s == 0.0
    assert s2.head_dur_s >= 0.05
    assert s2.head_deviation_cents > 100.0
    assert _label(qiang_rows(segs)[1]) == "下趋"


@pytest.mark.parametrize("core", CORES)
def test_t2_same_bow_change_split_mid(core):
    t, f0, l1, na, g = _t2()
    nxt = build_qiang_segments(t, f0, l1, core=core, attach="next", onsets=[t[0]])
    mid = build_qiang_segments(t, f0, l1, core=core, attach="split_mid", onsets=[t[0]])
    assert len(mid) == 2
    s1, s2 = mid
    assert s1.tail_dur_s > 0.0 and s2.head_dur_s > 0.0
    assert s2.start_s > nxt[1].start_s
    k = int(np.searchsorted(t, s2.start_s - 1e-9))
    assert f0[k] <= 400.0 * 2 ** (0.5 * _cents(345.0, 400.0) / 1200.0) + 1e-9
    assert f0[k - 1] > 400.0 * 2 ** (0.5 * _cents(345.0, 400.0) / 1200.0)


def test_t2_silence_boundary_not_marked_intra_onset():
    t, f0, l1, na, g = _t2()
    segs = build_qiang_segments(t, f0, l1, boundary="silence")
    assert len(segs) == 2 and not any(s.intra_onset_split for s in segs)


# ---------------------------------------------------------------- T3 揉弦
@pytest.mark.parametrize("depth", [25.0, 50.0])
@pytest.mark.parametrize("phase", [0.0, np.pi / 2])
def test_t3_vibrato_single_core_not_trimmed(depth, phase):
    f0 = _vib(400.0, depth, 6.0, 0.80, phase)
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [_note(t, 0, f0.size - 1)], core="f0", onsets=[t[0]])
    assert len(segs) == 1
    s = segs[0]
    assert s.head_dur_s == 0.0 and s.tail_dur_s == 0.0
    assert s.core_start_s == pytest.approx(t[0]) and s.core_end_s == pytest.approx(t[-1])
    assert s.turns_core >= 8 and s.turns_core_valid
    assert s.periodic_core is True


def test_t3_slow_vibrato_not_periodic():
    f0 = _vib(400.0, 25.0, 2.98, 0.80)
    t = _t(f0.size)
    s = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])[0]
    assert s.periodic_core is False


# ---------------------------------------------------------------- T4 外边界
@pytest.mark.parametrize("boundary", BOUNDARIES)
def test_t4_silence_splits_without_onset(boundary):
    a = np.full(_n(0.30), 400.0)
    f0 = np.concatenate([a, np.full(_n(0.10), np.nan), a])
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], boundary=boundary, core="f0", onsets=[])
    assert len(segs) == 2 and segs[1].onset_kind == "silence"


def test_t4b_short_gap_no_split_and_same_pitch_merge():
    a = np.full(_n(0.30), 400.0)
    b = np.full(_n(0.30), 402.0)
    f0 = np.concatenate([a, np.full(_n(0.03), np.nan), b])
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], boundary="silence", core="f0")
    assert len(segs) == 1 and segs[0].n_cores_in_interval == 1


def test_t4c_onset_splits_same_pitch_rebow():
    f0 = np.full(_n(0.80), 400.0)
    t = _t(f0.size)
    on = build_qiang_segments(t, f0, [], boundary="onset", core="f0", onsets=[t[0], t[_n(0.40)]])
    sl = build_qiang_segments(t, f0, [], boundary="silence", core="f0", onsets=[t[0], t[_n(0.40)]])
    assert len(on) == 2 and len(sl) == 1


# ---------------------------------------------------------------- T5 无核
def test_t5_coreless_glide_is_indeterminate_by_platform():
    f0 = _glide(345.0, 400.0, 0.15)
    t = _t(f0.size)
    for core in CORES:
        segs = build_qiang_segments(t, f0, [], core=core, onsets=[t[0]])
        assert len(segs) == 1 and segs[0].core_start_s is None
        row = qiang_rows(segs)[0]
        assert row["n_valid_frames"] == 0
        assert classify_segment(row, criterion_window_frames=CRIT)["recurrence_window_insufficient"]


# ---------------------------------------------------------------- 10-5：与网格无关
@pytest.mark.parametrize("shift", [-33.0, 17.0, 50.0])
def test_f0_core_invariant_to_global_pitch_shift(shift):
    parts = [np.full(_n(0.30), 345.0), _glide(345.0, 400.0, 0.19), _vib(400.0, 30.0, 6.0, 0.60),
             np.full(_n(0.10), np.nan), _glide(400.0, 300.0, 0.12), np.full(_n(0.40), 300.0)]
    f0 = np.concatenate(parts)
    t = _t(f0.size)
    k = 2 ** (shift / 1200.0)
    a = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])
    b = build_qiang_segments(t, f0 * k, [], core="f0", onsets=[t[0]])
    assert [s.core_frames for s in a] == [s.core_frames for s in b]
    assert [s.frames for s in a] == [s.frames for s in b]
    for x, y in zip(a, b):
        assert x.head_deviation_cents == pytest.approx(y.head_deviation_cents, abs=1e-6)
        assert x.tail_deviation_cents == pytest.approx(y.tail_deviation_cents, abs=1e-6)
        assert x.turns_core == y.turns_core


# ---------------------------------------------------------------- 10-5：慢滑音与慢漂移
def test_slow_glide_is_not_a_core():
    g = _glide(345.0, 400.0 * 2 ** (-60 / 1200.0), 0.60)  # 约 196 音分 / 0.6 s
    s = np.full(_n(0.40), 400.0)
    f0 = np.concatenate([g, s])
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])
    assert len(segs) == 1
    seg = segs[0]
    assert seg.core_f0_hz == pytest.approx(400.0, rel=0.005)
    assert seg.head_dur_s >= 0.40
    assert seg.head_deviation_cents < -150.0


def test_stable_with_slow_drift_keeps_core():
    f0 = 400.0 * 2 ** (np.linspace(0.0, 40.0, _n(1.0)) / 1200.0)  # 1 s 内漂移 40 音分
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])
    assert len(segs) == 1 and segs[0].core_start_s is not None
    assert segs[0].core_end_s - segs[0].core_start_s >= 0.9


# ---------------------------------------------------------------- 参照与平台字段
def test_core_median_is_reference_not_segment_median():
    g = _glide(345.0, 400.0, 0.30)
    f0 = np.concatenate([g, np.full(_n(0.20), 400.0)])
    t = _t(f0.size)
    s = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])[0]
    head_med = float(np.median(f0[: _n(0.10)]))
    assert s.head_deviation_cents == pytest.approx(_cents(head_med, 400.0), abs=0.5)
    assert abs(s.head_deviation_cents - _cents(head_med, float(np.median(f0)))) > 1.0


def test_rows_carry_platform_fields_and_no_labels():
    t, f0, l1, ng = _t1()
    row = qiang_rows(build_qiang_segments(t, f0, l1, onsets=[t[0]], conf=np.full(f0.size, 0.9)))[0]
    for key in ("segment_id", "start_s", "end_s", "f0_hz", "head_deviation_cents",
                "tail_deviation_cents", "n_valid_frames", "frames_total",
                "clamped_candidate_frames", "output_at_grid_min_frames",
                "turns", "turns_valid", "pp_cents", "rate_hz", "conf"):
        assert key in row, key
    assert not any(k.startswith("label") for k in row)
    assert row["segment_id"] == row["qiang_id"] and row["layer"] == "L2"
    assert row["combo"] == combo_key(*MAIN_COMBO)
    ci, cj = row["core_frames"]
    assert row["n_valid_frames"] == cj - ci + 1  # 核内有效帧（核 = 偏离核心 ≤ 50 音分的帧，含滑音末端）
    assert row["n_valid_frames"] >= f0.size - ng
    assert classify_segment(row, criterion_window_frames=CRIT)["confidence_band"] == "high_conf"


def test_low_freq_masks_counted_in_core_only():
    t, f0, l1, ng = _t1()
    cm = np.zeros(f0.size, dtype=bool)
    cm[2] = True  # 腔头内：不计
    om = np.zeros(f0.size, dtype=bool)
    om[ng + 5] = True  # 核内：计
    row = qiang_rows(build_qiang_segments(t, f0, l1, onsets=[t[0]], cand_below_mask=cm, out_min_mask=om))[0]
    assert row["clamped_candidate_frames"] == 0 and row["output_at_grid_min_frames"] == 1
    assert classify_segment(row, criterion_window_frames=CRIT)["low_frequency_unreliable"]


def test_l1_ids_and_window_edge_flags():
    t, f0, l1, ng = _t1()
    s = build_qiang_segments(t, f0, l1, core="f0", onsets=[t[0]])[0]
    assert s.l1_segment_ids == (f"{t[ng]:.3f}-{t[-1]:.3f}",)
    assert s.window_edge == "both"  # 区间从窗首帧到窗末帧
    f1 = np.concatenate([np.full(_n(0.1), np.nan), f0, np.full(_n(0.1), np.nan)])
    s1 = build_qiang_segments(_t(f1.size), f1, [], core="f0", onsets=[])[0]
    assert s1.window_edge == ""


def test_integration_with_note_hmm_glide_recovered():
    """真实 L1（NoteHMM）把滑音拆进前后两段；L2（f0 核）仍把滑音整体找回为后音腔头。"""
    from acouscope.analysis.note_hmm import NoteHMM

    rng = np.random.default_rng(0)
    f0 = np.concatenate([np.full(_n(0.30), 345.0), _glide(345.0, 400.0, 0.19), np.full(_n(0.45), 400.0)])
    f0 = f0 * 2 ** (rng.normal(0, 3.0, f0.size) / 1200.0)
    t = _t(f0.size)
    l1 = NoteHMM().segment(t, f0, None)
    tgt = [n for n in l1 if n.end_s >= t[-1] - 0.05]
    assert tgt
    l1_head = abs(tgt[-1].head_deviation_cents or 0.0)
    for core in CORES:
        last = build_qiang_segments(t, f0, l1, core=core, onsets=[t[0]])[-1]
        assert last.core_f0_hz == pytest.approx(400.0, rel=0.01)
        assert last.head_deviation_cents < -100.0
        assert abs(last.head_deviation_cents) > l1_head + 50.0


def test_inputs_not_mutated_deterministic_and_bad_args():
    t, f0, l1, _ = _t1()
    f0c, tc = f0.copy(), t.copy()
    a = qiang_rows(build_qiang_segments(t, f0, l1, onsets=[t[0]]))
    b = qiang_rows(build_qiang_segments(t, f0, l1, onsets=[t[0]]))
    assert a == b and np.array_equal(f0, f0c) and np.array_equal(t, tc)
    for kw in ({"boundary": "x"}, {"core": "x"}, {"attach": "x"}):
        with pytest.raises(ValueError):
            build_qiang_segments(t, f0, l1, **kw)


def test_params_snapshot():
    snap = qiang_params_snapshot(*MAIN_COMBO)
    assert (snap["boundary"], snap["core"], snap["attach"]) == MAIN_COMBO
    assert snap["version"] == "qiang_v1" and set(QIANG_PARAMS_V1) <= set(snap)
    assert isinstance(snap["periodic_band_hz"], list)

# ---------------------------------------------------------------- 10-6：揉弦相位与短音
@pytest.mark.parametrize("depth", [25.0, 50.0])
@pytest.mark.parametrize("rate", [4.5, 6.0])
@pytest.mark.parametrize("phase", [0.0, np.pi / 2, np.pi])
def test_vibrato_without_head_tail_is_flat(depth, rate, phase):
    """头尾为空的揉弦：偏离读数与相位无关（|Δ| ≤ 10 音分），平台判为平直。"""
    f0 = _vib(400.0, depth, rate, 0.80, phase)
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])
    assert len(segs) == 1
    s = segs[0]
    assert s.head_dur_s == 0.0 and s.tail_dur_s == 0.0
    assert abs(s.head_deviation_cents) <= 10.0 and abs(s.tail_deviation_cents) <= 10.0
    assert _label(qiang_rows(segs)[0]) == "平直"


def test_short_notes_each_get_a_core():
    """0.12 s 的连续短音（相邻音高差 ≥ 200 音分、无静音、无起音）：每个音都有核。"""
    pitches = [400.0, 450.0, 400.0, 355.0]
    f0 = np.concatenate([np.full(_n(0.12), f) for f in pitches])
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])
    assert len(segs) == 4
    for s, f in zip(segs, pitches):
        assert s.core_f0_hz == pytest.approx(f)
        assert s.core_end_s - s.core_start_s >= 0.10


def test_glide_with_vibrato_core_keeps_head():
    """滑入后揉弦：腔头仍为滑音，核为揉弦部分。"""
    f0 = np.concatenate([_glide(345.0, 400.0, 0.19), _vib(400.0, 40.0, 6.0, 0.60)])
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], core="f0", onsets=[t[0]])
    assert len(segs) == 1
    s = segs[0]
    assert s.head_dur_s >= 0.10 and s.head_deviation_cents < -100.0
    assert s.core_f0_hz == pytest.approx(400.0, rel=0.01)
    assert abs(s.tail_deviation_cents) <= 10.0


def test_close_notes_across_tiny_gap_not_joined():
    """两音之间只有 0.02 s 无声（不构成静音切分）：不同音高的稳定段不得连成一个核（10-7）。"""
    f0 = np.concatenate([np.full(_n(0.15), 400.0), np.full(_n(0.02), np.nan), np.full(_n(0.15), 440.0)])
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], boundary="silence", core="f0")
    assert len(segs) == 2
    assert segs[0].core_f0_hz == pytest.approx(400.0) and segs[1].core_f0_hz == pytest.approx(440.0)


def test_isolated_short_note_has_core():
    """前后都是静音的 0.09 s 短音（≥ core_min_s）：有核（对称窗缩短后仍可判稳定）。"""
    f0 = np.concatenate([np.full(_n(0.1), np.nan), np.full(_n(0.09), 400.0), np.full(_n(0.1), np.nan)])
    t = _t(f0.size)
    segs = build_qiang_segments(t, f0, [], core="f0", onsets=[])
    assert len(segs) == 1 and segs[0].core_f0_hz == pytest.approx(400.0)


# ---------------------------------------------------------------- 10-9：起音不切滑音；核端退出修剪
def _glide_case():
    f0 = np.concatenate([np.full(_n(0.60), 345.0), _glide(345.0, 400.0, 0.20), np.full(_n(0.60), 400.0)])
    return _t(f0.size), f0


def test_onsets_inside_glide_do_not_cut_head():
    """谱通量在滑音中段的弱起音（10-9 实测）落在两核之间：不切段，滑音仍整体为后音腔头。"""
    t, f0 = _glide_case()
    g0 = _n(0.60)
    spurious = [t[0], t[g0 + 2], t[g0 + 14], t[g0 + 29]]
    on = build_qiang_segments(t, f0, [], boundary="onset", core="f0", onsets=spurious)
    sl = build_qiang_segments(t, f0, [], boundary="silence", core="f0")
    assert [s.frames for s in on] == [s.frames for s in sl]
    assert [s.core_frames for s in on] == [s.core_frames for s in sl]
    assert len(on) == 2 and all(s.core_start_s is not None for s in on)
    assert on[1].head_dur_s >= 0.15 and on[1].head_deviation_cents < -150.0
    assert _label(qiang_rows(on)[1]) == "上趋"


@pytest.mark.parametrize("core", CORES)
def test_stable_note_before_glide_stays_flat(core):
    """核向外生长不得吞进滑音起始段：前音尾偏离 ≤ 5 音分、判平直（next 挂靠）。"""
    t, f0 = _glide_case()
    g0 = _n(0.60)
    l1 = [_note(t, 0, g0 + 10), _note(t, g0 + 11, f0.size - 1)]  # L1 把滑音拆进两段
    segs = build_qiang_segments(t, f0, l1, core=core, attach="next", onsets=[t[0]])
    assert len(segs) == 2
    s1 = segs[0]
    assert s1.core_end_s <= t[g0 + 2]
    assert abs(s1.tail_deviation_cents) <= 5.0 and s1.tail_dur_s == 0.0
    assert _label(qiang_rows(segs)[0]) == "平直"


def test_onset_split_needs_both_parts_long_enough():
    f0 = np.full(_n(0.80), 400.0)
    t = _t(f0.size)
    near = build_qiang_segments(t, f0, [], boundary="onset", core="f0", onsets=[t[0], t[_n(0.03)]])
    assert len(near) == 1
    mid = build_qiang_segments(t, f0, [], boundary="onset", core="f0", onsets=[t[0], t[_n(0.40)]])
    assert len(mid) == 2 and mid[1].onset_kind == "flux" and not mid[0].intra_onset_split
