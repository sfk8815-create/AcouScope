# SPDX-License-Identifier: GPL-3.0-only
"""起音 / 换弓检测（v1.0 分段设计规格 第四节）。ONSET_V1

用途：为 L2 音腔段提供外边界。本模块**不读 F0、不读分段网格**，
因此其输出不随参照网格平移而变（规格 4 末条）。

检测函数（规格 4）：
1. 对数谱通量：帧长 2048、hop 256、Hann 窗；150–4000 Hz 内 log(1+|X|)
   的半波整流一阶差分之和。峰值挑选：局部极大，且
   novelty > 局部中位数(±0.25 s) + δ·局部 MAD，δ=3.0。
2. 能量凹陷（换弓候选）：帧 RMS(dB) 的局部极小 v，若其前 60 ms 内最大值
   与后 60 ms 内最大值均比 v 高 ≥ 6 dB，记为谷点。
两类候选并集；同类相邻 < 0.08 s 只留强者；跨类相距 < 0.04 s 合并
（保留 flux 的时间点）。

实现补充（规格 第十节 变更记录 10-1，在任何真实音频运行之前写定）：
- 有效电平下限：帧 RMS(dB) < 全局最大帧 RMS(dB) + floor_db_rel（默认 −40 dB）
  的帧不产生候选，防止静音、底噪段因 MAD≈0 误检。
- 通量绝对下限：novelty 须 ≥ min_nov_rel（默认 0.05）× 有效帧 novelty 的第 99
  百分位数，防止稳定音内数值级微小波动因 MAD≈0 误检。
- 通量参照采用 SuperFlux 式：前 flux_lag（默认 2）帧对数谱沿频率做最大值滤波
  （半宽 ±flux_maxfilt_cents=50 音分，至少 1 bin）后再做半波整流差分
  （Böck & Widmer 2013），抑制揉弦、吟猱的频率摆动。
- 凹陷检测改用短帧 RMS（dip_frame_size=512 点，约 11.6 ms，与长帧同一帧中心）：
  2048 点长帧会把 30 ms 量级的换弓凹陷抹平到 3 dB 左右，低于 6 dB 判据。
- 帧时间取帧中心（信号两端各补 frame_size//2 个零）。

纯 numpy 实现；参数全部显式，`ONSET_PARAMS_V1` 供运行描述登记。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

ONSET_PARAMS_V1: dict = {
    "version": "onset_v1",
    "frame_size": 2048,
    "hop_length": 256,
    "fmin_hz": 150.0,
    "fmax_hz": 4000.0,
    "delta": 3.0,
    "median_win_s": 0.25,
    "min_gap_s": 0.08,
    "dip_win_s": 0.06,
    "dip_db": 6.0,
    "merge_s": 0.04,
    "floor_db_rel": -40.0,
    "min_nov_rel": 0.05,
    "flux_lag": 2,
    "flux_maxfilt_cents": 50.0,
    "dip_frame_size": 512,
}


@dataclass(frozen=True)
class Onset:
    time_s: float
    kind: str  # "flux" | "dip"
    strength: float


def _frames(x: np.ndarray, frame_size: int, hop: int) -> np.ndarray:
    pad = frame_size // 2
    xp = np.concatenate([np.zeros(pad), x, np.zeros(pad)])
    n = 1 + (len(xp) - frame_size) // hop if len(xp) >= frame_size else 0
    if n <= 0:
        return np.zeros((0, frame_size))
    return np.lib.stride_tricks.as_strided(
        xp, shape=(n, frame_size), strides=(xp.strides[0] * hop, xp.strides[0])
    ).copy()


def onset_functions(signal, sr: float, params: dict | None = None):
    """返回 (times, novelty, rms_db, rms_short_db)。times 为帧中心秒数。"""
    p = dict(ONSET_PARAMS_V1, **(params or {}))
    x = np.asarray(signal, dtype=np.float64)
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = np.nan_to_num(x)
    fs, hop = int(p["frame_size"]), int(p["hop_length"])
    fr = _frames(x, fs, hop)
    n = fr.shape[0]
    times = np.arange(n) * hop / float(sr)
    if n == 0:
        return times, np.zeros(0), np.zeros(0), np.zeros(0)
    rms = np.sqrt(np.mean(fr * fr, axis=1))
    rms_db = 20.0 * np.log10(np.maximum(rms, 1e-10))
    # 凹陷用短帧 RMS（变更 10-1）：与长帧同一帧中心，帧长 dip_frame_size
    dfs = int(p["dip_frame_size"])
    off = (fs - dfs) // 2
    sub = fr[:, off : off + dfs]
    rms_s = np.sqrt(np.mean(sub * sub, axis=1))
    rms_short_db = 20.0 * np.log10(np.maximum(rms_s, 1e-10))
    win = np.hanning(fs)
    mag = np.abs(np.fft.rfft(fr * win, axis=1))
    freqs = np.fft.rfftfreq(fs, d=1.0 / float(sr))
    band = (freqs >= p["fmin_hz"]) & (freqs <= p["fmax_hz"])
    L = np.log1p(mag[:, band])
    # SuperFlux 式参照（变更 10-1）：前 lag 帧的对数谱先沿频率做最大值滤波
    # （半宽 = 该 bin 频率的 ±flux_maxfilt_cents 音分，至少 1 bin），
    # 再与当前帧做半波整流差分；抑制揉弦/吟猱造成的频率摆动与泄漏起伏。
    lag = int(p["flux_lag"])
    fb = freqs[band]
    df = float(sr) / fs
    ratio = 2.0 ** (float(p["flux_maxfilt_cents"]) / 1200.0) - 1.0
    wk = np.maximum(1, np.round(fb * ratio / df).astype(int))  # 每 bin 的半宽（bin 数）
    ref = L.copy()
    for sft in range(1, int(wk.max()) + 1):
        m = wk >= sft
        up = np.full_like(L, -np.inf)
        dn = np.full_like(L, -np.inf)
        up[:, :-sft] = L[:, sft:]
        dn[:, sft:] = L[:, :-sft]
        ref[:, m] = np.maximum(ref[:, m], np.maximum(up[:, m], dn[:, m]))
    nov = np.zeros(n)
    if n > lag:
        nov[lag:] = np.maximum(L[lag:] - ref[:-lag], 0.0).sum(axis=1)
    return times, nov, rms_db, rms_short_db


def _pick_by_gap(idx: list[int], strength: np.ndarray, gap_frames: int) -> list[int]:
    """同类候选最小间隔：按强度贪心保留。"""
    kept: list[int] = []
    for i in sorted(idx, key=lambda k: (-strength[k], k)):
        if all(abs(i - j) >= gap_frames for j in kept):
            kept.append(i)
    return sorted(kept)


def detect_onsets(signal, sr: float, params: dict | None = None) -> list[Onset]:
    """检测起音（flux）与换弓凹陷（dip）候选，按时间排序返回。"""
    p = dict(ONSET_PARAMS_V1, **(params or {}))
    times, nov, rms_db, rms_short_db = onset_functions(signal, sr, p)
    n = len(times)
    if n < 3:
        return []
    hop_s = float(p["hop_length"]) / float(sr)
    eligible = rms_db >= (float(np.max(rms_db)) + float(p["floor_db_rel"]))

    # 1) flux 峰
    hw = max(1, int(round(p["median_win_s"] / hop_s)))
    nov_floor = float(p["min_nov_rel"]) * float(np.percentile(nov[eligible], 99)) if eligible.any() else 0.0
    flux_idx: list[int] = []
    for i in range(1, n - 1):
        if not eligible[i] or nov[i] <= 0.0 or nov[i] < nov_floor:
            continue
        if nov[i] < nov[i - 1] or nov[i] < nov[i + 1]:
            continue
        a, b = max(0, i - hw), min(n, i + hw + 1)
        w = nov[a:b]
        med = float(np.median(w))
        mad = float(np.median(np.abs(w - med)))
        if nov[i] > med + float(p["delta"]) * max(mad, 1e-12):
            flux_idx.append(i)
    gap = max(1, int(round(p["min_gap_s"] / hop_s)))
    flux_idx = _pick_by_gap(flux_idx, nov, gap)

    # 2) 能量凹陷
    dw = max(1, int(round(p["dip_win_s"] / hop_s)))
    dip_idx: list[int] = []
    depth = np.zeros(n)
    for i in range(1, n - 1):
        if rms_short_db[i] > rms_short_db[i - 1] or rms_short_db[i] > rms_short_db[i + 1]:
            continue
        pre = rms_short_db[max(0, i - dw) : i]
        post = rms_short_db[i + 1 : min(n, i + dw + 1)]
        if pre.size == 0 or post.size == 0:
            continue
        # 凹陷两侧须为有效电平（谷底本身可以低于下限）
        if not (eligible[max(0, i - dw) : i].any() and eligible[i + 1 : min(n, i + dw + 1)].any()):
            continue
        d_pre = float(pre.max() - rms_short_db[i])
        d_post = float(post.max() - rms_short_db[i])
        if d_pre >= p["dip_db"] and d_post >= p["dip_db"]:
            dip_idx.append(i)
            depth[i] = min(d_pre, d_post)
    dip_idx = _pick_by_gap(dip_idx, depth, gap)

    # 3) 并集 + 跨类合并（保留 flux 时间点）
    merge = float(p["merge_s"])
    out = [Onset(float(times[i]), "flux", float(nov[i])) for i in flux_idx]
    ft = np.array([o.time_s for o in out]) if out else np.zeros(0)
    for i in dip_idx:
        t = float(times[i])
        if ft.size and float(np.min(np.abs(ft - t))) < merge:
            continue
        out.append(Onset(t, "dip", float(depth[i])))
    out.sort(key=lambda o: o.time_s)
    return out
