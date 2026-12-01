# SPDX-License-Identifier: GPL-3.0-only
"""v1.0 分段设计规格 T6：起音检测单元测试（通过条件在实现前写定，不得修改）。"""

from __future__ import annotations

import numpy as np

from acouscope.analysis.onset import ONSET_PARAMS_V1, detect_onsets, onset_functions

SR = 44100.0
TOL = 0.030  # 规格 T6：±30 ms


def _tone(f0: float, dur: float, sr: float = SR, attack: float = 0.010, decay: float = 3.0,
          release: float = 0.020) -> np.ndarray:
    t = np.arange(int(dur * sr)) / sr
    x = sum((0.6 / k) * np.sin(2 * np.pi * k * f0 * t) for k in range(1, 9))
    env = np.minimum(t / attack, 1.0) * np.exp(-decay * np.maximum(t - attack, 0.0))
    env = env * np.clip((dur - t) / release, 0.0, 1.0)  # 尾部淡出，避免截断爆音成为伪起音
    return x * env


def _sequence(seed: int, n: int = 20, noise_db: float | None = None):
    rng = np.random.default_rng(seed)
    gaps = rng.uniform(0.3, 0.8, n)
    pitches = rng.uniform(200.0, 600.0, n)
    total = 0.5 + gaps.sum() + 0.5
    sig = np.zeros(int(total * SR))
    onsets = []
    t = 0.5
    for g, f in zip(gaps, pitches):
        seg = _tone(f, g + 0.3)
        a = int(t * SR)
        b = min(len(sig), a + len(seg))
        sig[a:b] += seg[: b - a]
        onsets.append(t)
        t += g
    if noise_db is not None:
        peak_rms = np.sqrt(np.mean(sig[sig != 0] ** 2))
        sig = sig + rng.normal(0, peak_rms * 10 ** (noise_db / 20), len(sig))
    return sig, np.array(onsets)


def _f_measure(det: np.ndarray, ref: np.ndarray, tol: float = TOL) -> float:
    used = np.zeros(len(det), dtype=bool)
    tp = 0
    for r in ref:
        d = np.abs(det - r)
        d[used] = np.inf
        if d.size and d.min() <= tol:
            used[int(np.argmin(d))] = True
            tp += 1
    if tp == 0:
        return 0.0
    prec, rec = tp / len(det), tp / len(ref)
    return 2 * prec * rec / (prec + rec)


def test_t6_clean_f_measure():
    for seed in (1, 2, 3):
        sig, ref = _sequence(seed)
        det = np.array([o.time_s for o in detect_onsets(sig, SR)])
        assert _f_measure(det, ref) >= 0.95, (seed, len(det), len(ref))


def test_t6_noisy_f_measure():
    # 底噪 −30 dB（相对音乐 RMS），对应老录音量级
    for seed in (4, 5):
        sig, ref = _sequence(seed, noise_db=-30.0)
        det = np.array([o.time_s for o in detect_onsets(sig, SR)])
        assert _f_measure(det, ref) >= 0.95, (seed, len(det), len(ref))


def test_silence_and_steady_tone_no_onset_inside():
    # 纯静音：无候选
    assert detect_onsets(np.zeros(int(2 * SR)), SR) == []
    # 一次起音后的长稳定音（无衰减）：只在起点附近检出
    t = np.arange(int(2.0 * SR)) / SR
    x = sum((0.6 / k) * np.sin(2 * np.pi * k * 300.0 * t) for k in range(1, 9))
    x = x * np.minimum(t / 0.01, 1.0) * np.clip((2.0 - t) / 0.10, 0.0, 1.0)
    sig = np.concatenate([np.zeros(int(0.5 * SR)), x])
    det = [o.time_s for o in detect_onsets(sig, SR)]
    assert len(det) >= 1 and all(abs(d - 0.5) <= TOL for d in det), det


def test_vibrato_no_spurious_onset():
    # 揉弦：6 Hz、±25 音分与 ±50 音分，2 秒，只应在起点附近检出
    t = np.arange(int(2.0 * SR)) / SR
    for depth in (25.0, 50.0):
        f = 300.0 * 2 ** (depth * np.sin(2 * np.pi * 6.0 * t) / 1200.0)
        ph = 2 * np.pi * np.cumsum(f) / SR
        x = sum((0.6 / k) * np.sin(k * ph) for k in range(1, 9))
        x = x * np.minimum(t / 0.01, 1.0) * np.clip((2.0 - t) / 0.10, 0.0, 1.0)
        sig = np.concatenate([np.zeros(int(0.5 * SR)), x])
        det = [o.time_s for o in detect_onsets(sig, SR)]
        assert len(det) >= 1 and all(abs(d - 0.5) <= TOL for d in det), (depth, det)


def test_bow_change_dip_detected():
    # 同音高换弓：电平凹陷约 −20 dB、宽约 30 ms。
    # (a) 默认参数：凹陷处恰好一个候选；(b) 关闭通量通道（delta 极大）：凹陷通道单独检出，kind="dip"
    t = np.arange(int(1.6 * SR)) / SR
    x = sum((0.6 / k) * np.sin(2 * np.pi * k * 300.0 * t) for k in range(1, 9))
    env = np.minimum(t / 0.05, 1.0) * np.clip((1.6 - t) / 0.10, 0.0, 1.0)
    env = env * (1.0 - 0.9 * np.exp(-0.5 * ((t - 0.8) / 0.008) ** 2))
    sig = np.concatenate([np.zeros(int(0.5 * SR)), x * env])
    c = 1.3
    near = [o for o in detect_onsets(sig, SR) if abs(o.time_s - c) <= TOL]
    assert len(near) == 1, near
    dips = [o for o in detect_onsets(sig, SR, {"delta": 1e9}) if abs(o.time_s - c) <= TOL]
    assert len(dips) == 1 and dips[0].kind == "dip", dips


def test_independent_of_f0_params_and_deterministic():
    sig, _ = _sequence(7, n=8)
    a = detect_onsets(sig, SR)
    b = detect_onsets(sig.copy(), SR)
    assert a == b
    times, nov, rms_db, rms_short_db = onset_functions(sig, SR)
    assert len(times) == len(nov) == len(rms_db) == len(rms_short_db)
    assert set(ONSET_PARAMS_V1) >= {"frame_size", "hop_length", "delta", "floor_db_rel"}
