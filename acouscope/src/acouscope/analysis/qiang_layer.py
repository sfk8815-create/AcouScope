# SPDX-License-Identifier: GPL-3.0-only
"""L2 音腔段层（v1.0 分段设计规格；变更记录 10-3、10-5）。QIANG_LAYER_V1

L1 音级段（NoteHMM 输出）不改。本模块在帧级 F0 上构造 L2 音腔段：

- **外边界**（``boundary``）：发音区间一律由静音段切分；``onset`` 另用起音点**切开跨越
  起音的稳定核**（同音换弓、同音重弹），``silence`` 不用起音。起音**不切滑音**：落在两核
  之间（滑音、音间帧）的起音不改变挂靠（10-9：谱通量在滑音中段会给出弱起音，若让它切段，
  滑音会被切成无核碎段，腔头丢失）；
- **稳定核 = 腔腹**（``core``）：``f0`` = 直接从 F0 轨迹检测（**主档**，不经任何
  音高网格）；``l1`` = 取 L1 音级段、两端剥去滑音（对照档，依赖 HMM 半音网格）；
- **挂靠**（``attach``）：两核之间的帧，``next`` 全归后核作腔头；``split_mid`` 以两核
  中位音高的音分中点为界，前段作前核腔尾、后段作后核腔头。

**不在本模块判型。** 段行沿用 L1 段行的字段名（``segment_id``、``head_deviation_cents``、
``tail_deviation_cents``、``n_valid_frames``、``clamped_candidate_frames``、
``output_at_grid_min_frames``、``turns``、``turns_valid``、``conf`` …），由平台既有的
:func:`cavity_type.classify_cavity_type` 判型、:mod:`denominator` 定分母、τ 由每次运行
声明（``tau_values``／``tau_analysis``）——不另立第二套判型或 τ。

``core="f0"`` 只用 F0 的**音分差**（相对段内自身中位数），整体平移 F0（任意音分）
不改变核的帧位置：这是"分段不依赖律制网格"的操作化（单元测试守卫）。

纯函数：不读音频、不改 L1、不改任何输入数组。起音由 :mod:`acouscope.analysis.onset`
另行检测后传入。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from typing import Iterable, Sequence

import numpy as np

from .cavity_type import repeat_degree_v2

QIANG_PARAMS_V1: dict = {
    "version": "qiang_v1",
    # 外边界
    "silence_min_s": 0.06,
    "onset_edge_s": 0.05,
    "exit_trim_cents": 10.0,
    # 稳定核（两种来源共用）
    "core_tol_cents": 50.0,
    "core_smooth_frames": 5,
    "core_min_s": 0.08,
    "excursion_max_s": 0.04,
    "core_win_long_s": 0.25,
    "core_win_short_s": 0.08,
    "core_slope_max_cps": 200.0,
    "merge_cents": 50.0,
    "trim_iter": 2,
    # 头尾偏离窗
    "edge_win_s": 0.10,
    "edge_min_frames": 2,
    # 往复度（与 L1 同口径：repeat_degree_v2 fixed）
    "smooth_k": 5,
    "min_thr": 10.0,
    # 周期性（分析日志 5.3；带功率比，见 10-3 ⑤）
    "periodic_min_s": 0.40,
    "periodic_band_hz": (4.0, 8.0),
    "periodic_total_hz": (1.0, 12.0),
    "periodic_ratio": 0.5,
    "periodic_pp_cents": 20.0,
}

BOUNDARIES = ("onset", "silence")
CORES = ("f0", "l1")
ATTACHES = ("next", "split_mid")
#: 主档组合（规格 2.3、10-5）
MAIN_COMBO = ("onset", "f0", "next")


def combo_key(boundary: str, core: str, attach: str) -> str:
    return f"{boundary}.{core}.{attach}"


@dataclass(frozen=True)
class QiangSegment:
    qiang_id: str
    boundary: str
    core: str
    attach: str
    start_s: float
    end_s: float
    head_start_s: float | None
    head_end_s: float | None
    core_start_s: float | None
    core_end_s: float | None
    tail_start_s: float | None
    tail_end_s: float | None
    core_f0_hz: float | None
    head_deviation_cents: float | None
    tail_deviation_cents: float | None
    head_dur_s: float
    tail_dur_s: float
    direction_cents: float | None
    turns_core: int | None
    turns_core_valid: bool
    rate_core_hz: float | None
    pp_core_cents: float | None
    turns_all: int | None
    periodic_core: bool | None
    periodic_ratio: float | None
    n_cores_in_interval: int
    intra_onset_split: bool
    l1_segment_ids: tuple[str, ...]
    n_valid_core_frames: int
    clamped_candidate_frames: int
    output_at_grid_min_frames: int
    conf: float | None
    onset_kind: str
    window_edge: str  # "" | "start" | "end" | "both"：腔段触及分析窗边界（可能被窗切断）
    frames: tuple[int, int] = field(default=(0, 0))
    core_frames: tuple[int, int] | None = None


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _sid(a: float, b: float) -> str:
    return f"{float(a):.3f}-{float(b):.3f}"


def _valid(f0: np.ndarray) -> np.ndarray:
    return np.isfinite(f0) & (f0 > 0)


def _cents(a: float, b: float) -> float:
    return float(1200.0 * np.log2(float(a) / float(b)))


def _median_hz(f0: np.ndarray, i: int, j: int) -> float | None:
    if j < i:
        return None
    v = f0[i : j + 1]
    v = v[_valid(v)]
    return float(np.median(v)) if v.size else None


def _n_valid(f0: np.ndarray, i: int, j: int) -> int:
    return int(_valid(f0[i : j + 1]).sum()) if j >= i else 0


def _abs_cents(f0: np.ndarray) -> np.ndarray:
    """逐帧音分（任意固定参照；只用其差值，故与参照、网格无关）。无效帧 NaN。"""
    c = np.full(f0.size, np.nan)
    ok = _valid(f0)
    c[ok] = 1200.0 * np.log2(f0[ok])
    return c


def _running_median(c: np.ndarray, k: int) -> np.ndarray:
    """居中滑动中位数（忽略 NaN；窗内全 NaN ⇒ NaN）。"""
    h = max(0, int(k) // 2)
    if h == 0 or c.size == 0:
        return c.copy()
    cp = np.concatenate([np.full(h, np.nan), c, np.full(h, np.nan)])
    win = np.lib.stride_tricks.sliding_window_view(cp, 2 * h + 1)
    cnt = np.isfinite(win).sum(axis=1)
    out = np.full(c.size, np.nan)
    if (cnt > 0).any():
        out[cnt > 0] = np.nanmedian(win[cnt > 0], axis=1)
    return out


def _note_frames(note, t: np.ndarray) -> tuple[int, int]:
    runs = getattr(note, "state_runs", ()) or ()
    if runs:
        return int(runs[0][0]), int(runs[-1][1])
    i = int(np.searchsorted(t, float(note.start_s) - 1e-9))
    j = int(np.searchsorted(t, float(note.end_s) + 1e-9)) - 1
    return i, j


def _silence_runs(valid: np.ndarray, dt: float, min_s: float) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    n = valid.size
    k = 0
    while k < n:
        if valid[k]:
            k += 1
            continue
        a = k
        while k < n and not valid[k]:
            k += 1
        if (k - a) * dt >= min_s - 1e-12:
            out.append((a, k - 1))
    return out


def _onset_list(onsets) -> list[tuple[float, str]]:
    out = []
    for o in onsets or ():
        if hasattr(o, "time_s"):
            out.append((float(o.time_s), str(getattr(o, "kind", "flux"))))
        else:
            out.append((float(o), "flux"))
    out.sort()
    return out


def _periodicity(f0: np.ndarray, i: int, j: int, dt: float, p: dict):
    if (j - i + 1) * dt < p["periodic_min_s"]:
        return None, None
    v = f0[i : j + 1]
    m = _valid(v)
    if m.sum() < 8:
        return None, None
    idx = np.arange(v.size)[m]
    c = 1200.0 * np.log2(v[m] / float(np.median(v[m])))
    c = np.interp(np.arange(v.size), idx, c)
    x = np.arange(c.size, dtype=float)
    res = c - np.polyval(np.polyfit(x, c, 1), x)
    pp = float(res.max() - res.min())
    nfft = max(4096, int(2 ** np.ceil(np.log2(res.size))))
    spec = np.abs(np.fft.rfft(res * np.hanning(res.size), n=nfft)) ** 2
    fr = np.fft.rfftfreq(nfft, d=dt)
    b0, b1 = p["periodic_band_hz"]
    t0, t1 = p["periodic_total_hz"]
    tot = float(spec[(fr >= t0) & (fr <= t1)].sum())
    if tot <= 0:
        return None, None
    ratio = float(spec[(fr >= b0) & (fr <= b1)].sum()) / tot
    return bool(ratio >= p["periodic_ratio"] and pp >= p["periodic_pp_cents"]), round(ratio, 4)


def _turns(f0: np.ndarray, t: np.ndarray, i: int, j: int, p: dict) -> dict:
    if j < i:
        return {"turns": None, "valid": False, "pp_cents": None, "rate_hz": None}
    note = SimpleNamespace(start_s=float(t[i]), end_s=float(t[j]),
                           state_runs=((i, j, float(t[i]), float(t[j]), "stable"),))
    return repeat_degree_v2(SimpleNamespace(notes=[note]), f0, mode="fixed",
                            smooth_k=int(p["smooth_k"]), min_thr=float(p["min_thr"]),
                            counter=str(p.get("turns_counter", "v0.99")))[0]


# ---------------------------------------------------------------------------
# 外边界
# ---------------------------------------------------------------------------


def _regions(n, valid, dt, p):
    """发音区间：静音段之间的区域。返回 [(a, b, kind)]，kind ∈ {start, silence}。"""
    sil = _silence_runs(valid, dt, p["silence_min_s"])
    regions = []
    prev_end = -1
    prev_kind = "start"
    for a, b in sil:
        if a > prev_end + 1:
            regions.append((prev_end + 1, a - 1, prev_kind))
        prev_end = b
        prev_kind = "silence"
    if prev_end + 1 <= n - 1:
        regions.append((prev_end + 1, n - 1, prev_kind))
    return regions


def _onset_frames(onsets, t) -> list[tuple[int, str]]:
    out = sorted({(int(np.argmin(np.abs(t - ot))), ok) for ot, ok in _onset_list(onsets)})
    return out


# ---------------------------------------------------------------------------
# 稳定核
# ---------------------------------------------------------------------------


def _running_minmax(c: np.ndarray, w: int):
    """居中滑动最大、最小值（忽略 NaN；窗内全 NaN ⇒ NaN；窗宽 w 帧，取奇数）。"""
    h = max(0, int(w) // 2)
    cp = np.concatenate([np.full(h, np.nan), c, np.full(h, np.nan)])
    win = np.lib.stride_tricks.sliding_window_view(cp, 2 * h + 1)
    ok = np.isfinite(win).any(axis=1)
    lo = np.full(c.size, np.nan)
    hi = np.full(c.size, np.nan)
    if ok.any():
        lo[ok] = np.nanmin(win[ok], axis=1)
        hi[ok] = np.nanmax(win[ok], axis=1)
    return lo, hi


def _stable_mask(cs: np.ndarray, dt: float, win_s: float, p: dict):
    """单一窗宽下的"稳定帧"：|音分 − 包络中线| ≤ tol 且中线斜率 ≤ slope_max（10-5、10-7）。

    包络中线 = 窗内 (最大 + 最小) / 2。窗宽 ≥ 一个揉弦周期时，揉弦的中线是平的（与相位
    无关）；滑音的中线随之倾斜，由斜率判据排除。

    **窗口一律对称**：靠近无声帧或数组端点时，半窗缩到两侧可用帧数的较小者（10-7）。
    截断的非对称窗会让中线滞后，使慢滑音起点被误判为稳定（10-7 诊断）。斜率取中线在
    ±q 帧（q = min(半窗/2, 可用半窗)）处的差；q < 1 的帧不判稳定，由核的向外生长收回。
    返回 (mask, mid)。
    """
    w = max(3, int(round(win_s / dt)) | 1) if dt > 0 else 3
    h = w // 2
    q = max(1, h // 2)
    n = cs.size
    fin = np.isfinite(cs)
    left = np.zeros(n, dtype=int)
    right = np.zeros(n, dtype=int)
    run = 0
    for k in range(n):
        if fin[k]:
            left[k] = run
            run += 1
        else:
            run = 0
    run = 0
    for k in range(n - 1, -1, -1):
        if fin[k]:
            right[k] = run
            run += 1
        else:
            run = 0
    hw = np.minimum(h, np.minimum(left, right))
    lo, hi = _running_minmax(cs, w)
    mid = 0.5 * (lo + hi)
    for k in np.nonzero(fin & (hw < h))[0]:
        r = int(hw[k])
        seg = cs[k - r : k + r + 1]
        mid[k] = 0.5 * (float(seg.max()) + float(seg.min()))
    mid[~fin] = np.nan
    qk = np.minimum(q, hw)
    ok = fin & (qk >= 1)
    idx = np.arange(n)
    ia = np.clip(idx - qk, 0, n - 1)
    ib = np.clip(idx + qk, 0, n - 1)
    slope = np.full(n, np.inf)
    slope[ok] = np.abs(mid[ib[ok]] - mid[ia[ok]]) / (2.0 * qk[ok] * dt)
    with np.errstate(invalid="ignore"):
        mask = ok & (np.abs(cs - mid) <= float(p["core_tol_cents"])) & (slope <= float(p["core_slope_max_cps"]))
    return np.nan_to_num(mask, nan=False).astype(bool), mid


def _f0_cores_in(a: int, b: int, cs: np.ndarray, dt: float, p: dict, masks) -> list[tuple[int, int]]:
    """主档：在区间 [a, b] 内直接从 F0 检测稳定核（10-5 ①）。

    1. 稳定帧 = 长窗（``core_win_long_s``，覆盖 ≥ 4 Hz 揉弦一个周期）或短窗
       （``core_win_short_s``，供短音）判为稳定的帧（见 :func:`_stable_mask`）；每个稳定帧
       的"中心"取使其稳定的那个窗的包络中线（长窗优先）——短音的中心必须取短窗中线，
       长窗中线会跨到相邻音（10-7 诊断）；
    2. 稳定帧连续段，中间不稳定的空隙 ≤ ``excursion_max_s`` 且中心相差 ≤ tol 视为连续；
    3. 核两端向外生长：逐帧与核中心（核内包络中线的中位数）之差 ≤ ``core_tol_cents`` 即并入，
       收回被窗口效应误排除的稳定帧；偏离 > tol 的滑音帧留在核外，成为腔头、腔尾；
    4. 生长后时长 ≥ ``core_min_s`` 才成核。
    """
    stable, cmid = masks
    tol = float(p["core_tol_cents"])
    gap = max(1, int(round(p["excursion_max_s"] / dt))) if dt > 0 else 1
    min_fr = int(np.ceil(p["core_min_s"] / dt)) if dt > 0 else 1
    runs: list[list] = []
    for k in range(a, b + 1):
        if not stable[k]:
            continue
        # 跨空隙相连须音高相近：不同音高的短音即使相距很近也不连成一个核（10-7）
        if runs and k - runs[-1][1] - 1 <= gap and abs(float(cmid[k]) - runs[-1][2]) <= tol:
            runs[-1][1] = k
            runs[-1][2] = float(cmid[k])
        else:
            runs.append([k, k, float(cmid[k])])
    cores: list[tuple[int, int]] = []
    for i, j, _last in runs:
        sel = stable[i : j + 1]
        center = float(np.nanmedian(cmid[i : j + 1][sel]))
        lim_lo = cores[-1][1] + 1 if cores else a
        while i - 1 >= lim_lo and np.isfinite(cs[i - 1]) and abs(cs[i - 1] - center) <= tol:
            i -= 1
        while j + 1 <= b and np.isfinite(cs[j + 1]) and abs(cs[j + 1] - center) <= tol:
            j += 1
        if j - i + 1 < min_fr:  # 长度在向外生长之后判定（短音的稳定帧少，生长后才是整音）
            continue
        if cores and i <= cores[-1][1]:
            cores[-1] = (cores[-1][0], max(cores[-1][1], j))
        else:
            cores.append((i, j))
    return cores


def _l1_trim(cs: np.ndarray, i: int, j: int, dt: float, p: dict):
    """对照档：L1 段两端剥去滑音（10-3 ③；剥除须 ≥ excursion_max_s）。"""
    min_fr = int(np.ceil(p["core_min_s"] / dt)) if dt > 0 else 1
    trim_fr = max(1, int(round(p["excursion_max_s"] / dt))) if dt > 0 else 1
    tol = float(p["core_tol_cents"])
    for _ in range(int(p["trim_iter"])):
        seg = cs[i : j + 1]
        if not np.isfinite(seg).any():
            return None
        m = float(np.nanmedian(seg))
        out = ~(np.abs(seg - m) <= tol)
        a = 0
        while a < seg.size and out[a]:
            a += 1
        b = seg.size - 1
        while b >= 0 and out[b]:
            b -= 1
        if b < a:
            return None
        ni = i + (a if a >= trim_fr else 0)
        nj = i + (b if (seg.size - 1 - b) >= trim_fr else seg.size - 1)
        if (ni, nj) == (i, j):
            break
        i, j = ni, nj
    if j - i + 1 < min_fr:
        return None
    return i, j


def _merge_cores(cores, cs, p):
    """同一区间内相邻核中位音高相差 < merge_cents ⇒ 合并（同音延续、腹内装饰）。"""
    merged: list[list[int]] = []
    for ci, cj in sorted(cores):
        if merged:
            mp = float(np.nanmedian(cs[merged[-1][0] : merged[-1][1] + 1]))
            mc = float(np.nanmedian(cs[ci : cj + 1]))
            if abs(mc - mp) < p["merge_cents"]:
                merged[-1][1] = max(merged[-1][1], cj)
                continue
        merged.append([ci, cj])
    return [(a, b) for a, b in merged]


def _cores_in(a, b, core, cs, l1, dt, p, masks=None):
    min_fr = int(np.ceil(p["core_min_s"] / dt)) if dt > 0 else 1
    if core == "f0":
        raw = _f0_cores_in(a, b, cs, dt, p, masks)
    else:
        raw = []
        for i0, j0, _sid_ in l1:
            ci, cj = max(i0, a), min(j0, b)
            if cj - ci + 1 < min_fr:
                continue
            tr = _l1_trim(cs, ci, cj, dt, p)
            if tr is not None:
                raw.append(tr)
    return _merge_cores(raw, cs, p)


def _exit_trim(cores, cs, S, E, dt, p):
    """核端退出修剪（10-9）：核端紧邻有声帧时，从核端向内剥去与该帧同侧、偏离核中心
    ≥ ``exit_trim_cents`` 的帧——即"正在离开本音"的滑音起始段。

    向外生长按 ±``core_tol_cents`` 收帧，会把滑音偏离不足 50 音分的头一段并进前核（或
    后核），使前核的尾偏离读成 +20 音分以上（τ=15 下误判上趋）、后核的腔头变短。核端紧邻
    静音或区间端点时不修剪（揉弦核两端不受影响）。修剪后不足 ``core_min_s`` 则保留原核。
    """
    floor = float(p["exit_trim_cents"])
    min_fr = int(np.ceil(p["core_min_s"] / dt)) if dt > 0 else 1
    out = []
    for ci, cj in cores:
        seg = cs[ci : cj + 1]
        if not np.isfinite(seg).any():
            out.append((ci, cj))
            continue
        center = float(np.nanmedian(seg))
        ni, nj = ci, cj
        if cj + 1 <= E and np.isfinite(cs[cj + 1]):
            d = float(cs[cj + 1]) - center
            if abs(d) >= floor:
                sg = 1.0 if d > 0 else -1.0
                while nj > ni and np.isfinite(cs[nj]) and (float(cs[nj]) - center) * sg >= floor:
                    nj -= 1
        if ci - 1 >= S and np.isfinite(cs[ci - 1]):
            d = float(cs[ci - 1]) - center
            if abs(d) >= floor:
                sg = 1.0 if d > 0 else -1.0
                while ni < nj and np.isfinite(cs[ni]) and (float(cs[ni]) - center) * sg >= floor:
                    ni += 1
        out.append((ni, nj) if nj - ni + 1 >= min_fr else (ci, cj))
    return out


def _split_cores_at_onsets(cores, onset_frames, dt, p):
    """起音切开跨越它的稳定核（同音换弓、同音重弹）。两侧各 ≥ ``core_min_s`` 才切。

    返回 [(ci, cj, kind)]：kind = 切开该核所用起音的类别；未被切开的核首段 kind = None。
    """
    min_fr = int(np.ceil(p["core_min_s"] / dt)) if dt > 0 else 1
    out = []
    for ci, cj in cores:
        s0, kind = ci, None
        for k, ok in onset_frames:
            if k - s0 >= min_fr and cj - k + 1 >= min_fr:
                out.append((s0, k - 1, kind))
                s0, kind = k, ok
        out.append((s0, cj, kind))
    return out


# ---------------------------------------------------------------------------
# 挂靠与读数
# ---------------------------------------------------------------------------


def _split_gap(f0, g0, g1, m_prev, m_next, attach):
    """两核之间的帧 [g0, g1]：返回后核腔头的起始帧（之前的帧归前核作腔尾）。"""
    if g1 < g0 or attach == "next":
        return g0
    mid_c = 0.5 * _cents(m_next, m_prev)
    up = mid_c > 0
    for k in range(g0, g1 + 1):
        v = f0[k]
        if np.isfinite(v) and v > 0:
            c = _cents(v, m_prev)
            if (up and c >= mid_c) or ((not up) and c <= mid_c):
                return k
    return g0 + (g1 - g0 + 1) // 2


def _edge_dev(f0, cs, dt, si, sj, ci, cj, m, p, tail):
    """头（tail=False）/尾偏离，参照 = 核中位数 m（10-5、10-6）。

    - 腔头（腔尾）**非空**：腔段端点 ``edge_win_s`` 窗内 F0 中位数相对 m 的音分差；
    - **为空**：核端点处的**包络中线**相对 m 的音分差。窗长 = min(``core_win_long_s``,
      核长)，中线 = 窗内平滑音分的 (最大 + 最小) / 2。窗长覆盖 ≥ 4 Hz 揉弦一个周期，
      故读数与揉弦相位无关；v0.99 的"首末窗中位数"会把揉弦相位读成 ±30 音分的
      伪偏离（10-6 诊断），本档不再沿用。
    """
    w_max = max(int(p["edge_min_frames"]), int(round(p["edge_win_s"] / dt)) if dt > 0 else 2)
    e_i, e_j = (cj + 1, sj) if tail else (si, ci - 1)
    if _n_valid(f0, e_i, e_j) >= int(p["edge_min_frames"]):
        w = max(int(p["edge_min_frames"]), min(w_max, e_j - e_i + 1))
        lo, hi = (e_j - w + 1, e_j) if tail else (e_i, e_i + w - 1)
        med = _median_hz(f0, lo, hi)
        return None if med is None else _cents(med, m)
    n_c = cj - ci + 1
    w = min(max(int(p["edge_min_frames"]), int(round(float(p["core_win_long_s"]) / dt)) if dt > 0 else 2), n_c)
    lo, hi = (cj - w + 1, cj) if tail else (ci, ci + w - 1)
    seg = cs[lo : hi + 1]
    if not np.isfinite(seg).any():
        return None
    mid = 0.5 * (float(np.nanmax(seg)) + float(np.nanmin(seg)))
    return float(mid - 1200.0 * np.log2(float(m)))


def _count(mask, i, j) -> int:
    return 0 if mask is None or j < i else int(np.count_nonzero(mask[i : j + 1]))


def build_qiang_segments(times, f0_hz, l1_notes=(), *, boundary: str = "onset",
                         core: str = "f0", attach: str = "next", onsets: Iterable = (),
                         conf=None, cand_below_mask=None, out_min_mask=None,
                         params: dict | None = None) -> list[QiangSegment]:
    """构造 L2 音腔段（规格第一至第三节；10-3、10-5）。"""
    if boundary not in BOUNDARIES:
        raise ValueError(f"boundary 须为 {BOUNDARIES}")
    if core not in CORES:
        raise ValueError(f"core 须为 {CORES}")
    if attach not in ATTACHES:
        raise ValueError(f"attach 须为 {ATTACHES}")
    p = dict(QIANG_PARAMS_V1, **(params or {}))
    t = np.array(times, dtype=float, copy=True)
    f0 = np.array(f0_hz, dtype=float, copy=True)
    n = f0.size
    if n < 2:
        return []
    dt = float(np.median(np.diff(t)))
    valid = _valid(f0)
    cv = None if conf is None else np.array(conf, dtype=float, copy=True)
    cmask = None if cand_below_mask is None else np.asarray(cand_below_mask, dtype=bool)
    omask = None if out_min_mask is None else np.asarray(out_min_mask, dtype=bool)
    cs = _running_median(_abs_cents(f0), int(p["core_smooth_frames"]))
    cs[~valid] = np.nan  # 平滑不向无声帧外溢
    masks = None
    if core == "f0":
        m_long, mid_long = _stable_mask(cs, dt, float(p["core_win_long_s"]), p)
        m_short, mid_short = _stable_mask(cs, dt, float(p["core_win_short_s"]), p)
        masks = (m_long | m_short, np.where(m_long, mid_long, mid_short))
    l1 = []
    for note in l1_notes or ():
        i, j = _note_frames(note, t)
        if j >= i:
            l1.append((i, j, _sid(note.start_s, note.end_s)))
    ofr = _onset_frames(onsets, t) if boundary == "onset" else []
    edge_fr = max(1, int(round(p["onset_edge_s"] / dt))) if dt > 0 else 1
    out: list[QiangSegment] = []
    for a, b, kind in _regions(n, valid, dt, p):
        vi = np.nonzero(valid[a : b + 1])[0]
        if vi.size == 0:
            continue
        S, E = a + int(vi[0]), a + int(vi[-1])
        for k, ok in ofr:
            if abs(k - S) < edge_fr:
                kind = ok
                break
        edge = ("start" if a == 0 else "") + ("end" if b == n - 1 else "")
        edge = "both" if edge == "startend" else edge
        cores = _exit_trim(_cores_in(S, E, core, cs, l1, dt, p, masks), cs, S, E, dt, p)
        kcores = _split_cores_at_onsets(cores, [(k, ok) for k, ok in ofr if S <= k <= E], dt, p)
        cores = [(ci, cj) for ci, cj, _k in kcores]
        okeys = [k for k, _ok in ofr]
        o_idx = [int(np.searchsorted(okeys, ci, side="right")) for ci, _cj in cores]
        if not cores:
            if (E - S + 1) * dt >= p["core_min_s"]:
                rd = _turns(f0, t, S, E, p)
                out.append(QiangSegment(
                    qiang_id=_sid(t[S], t[E]), boundary=boundary, core=core, attach=attach,
                    start_s=float(t[S]), end_s=float(t[E]),
                    head_start_s=None, head_end_s=None, core_start_s=None, core_end_s=None,
                    tail_start_s=None, tail_end_s=None, core_f0_hz=None,
                    head_deviation_cents=None, tail_deviation_cents=None,
                    head_dur_s=0.0, tail_dur_s=0.0, direction_cents=None,
                    turns_core=None, turns_core_valid=False, rate_core_hz=None,
                    pp_core_cents=None, turns_all=rd["turns"],
                    periodic_core=None, periodic_ratio=None, n_cores_in_interval=0,
                    intra_onset_split=False, l1_segment_ids=(), n_valid_core_frames=0,
                    clamped_candidate_frames=_count(cmask, S, E),
                    output_at_grid_min_frames=_count(omask, S, E),
                    conf=None if cv is None else float(np.median(cv[S : E + 1])),
                    onset_kind=kind, window_edge=edge, frames=(S, E), core_frames=None))
            continue
        bounds = []
        seg_i = S
        for c_idx, (ci, cj) in enumerate(cores):
            if c_idx + 1 < len(cores):
                ni, nj = cores[c_idx + 1]
                h = _split_gap(f0, cj + 1, ni - 1, _median_hz(f0, ci, cj), _median_hz(f0, ni, nj), attach)
                bounds.append((seg_i, h - 1))
                seg_i = h
            else:
                bounds.append((seg_i, E))
        for c_idx, ((ci, cj), (si, sj)) in enumerate(zip(cores, bounds)):
            m = _median_hz(f0, ci, cj)
            hd = _edge_dev(f0, cs, dt, si, sj, ci, cj, m, p, tail=False)
            td = _edge_dev(f0, cs, dt, si, sj, ci, cj, m, p, tail=True)
            has_h = _n_valid(f0, si, ci - 1) >= int(p["edge_min_frames"])
            has_t = _n_valid(f0, cj + 1, sj) >= int(p["edge_min_frames"])
            rc = _turns(f0, t, ci, cj, p)
            per, ratio = _periodicity(f0, ci, cj, dt, p)
            ids = tuple(sid for (i0, j0, sid) in l1 if min(j0, cj) >= max(i0, ci))
            seg_edge = edge if ((c_idx == 0 and "start" in edge) or (c_idx == len(cores) - 1 and edge in ("end", "both"))) else ""
            if edge == "both" and len(cores) > 1:
                seg_edge = "start" if c_idx == 0 else ("end" if c_idx == len(cores) - 1 else "")
            out.append(QiangSegment(
                qiang_id=_sid(t[si], t[sj]), boundary=boundary, core=core, attach=attach,
                start_s=float(t[si]), end_s=float(t[sj]),
                head_start_s=float(t[si]) if has_h else None,
                head_end_s=float(t[ci - 1]) if has_h else None,
                core_start_s=float(t[ci]), core_end_s=float(t[cj]),
                tail_start_s=float(t[cj + 1]) if has_t else None,
                tail_end_s=float(t[sj]) if has_t else None,
                core_f0_hz=m, head_deviation_cents=hd, tail_deviation_cents=td,
                head_dur_s=float((ci - si) * dt) if has_h else 0.0,
                tail_dur_s=float((sj - cj) * dt) if has_t else 0.0,
                direction_cents=None if (hd is None or td is None) else float(td - hd),
                turns_core=rc["turns"], turns_core_valid=bool(rc["valid"]),
                rate_core_hz=rc["rate_hz"], pp_core_cents=rc["pp_cents"],
                turns_all=_turns(f0, t, si, sj, p)["turns"],
                periodic_core=per, periodic_ratio=ratio,
                n_cores_in_interval=len(cores),
                intra_onset_split=bool(boundary == "onset" and o_idx.count(o_idx[c_idx]) > 1),
                l1_segment_ids=ids, n_valid_core_frames=_n_valid(f0, ci, cj),
                clamped_candidate_frames=_count(cmask, ci, cj),
                output_at_grid_min_frames=_count(omask, ci, cj),
                conf=None if cv is None else float(np.median(cv[ci : cj + 1])),
                onset_kind=kind if c_idx == 0 else (kcores[c_idx][2] or "split"), window_edge=seg_edge,
                frames=(si, sj), core_frames=(ci, cj)))
    return out


def qiang_rows(segments: Sequence[QiangSegment]) -> list[dict]:
    """段行：L2 字段 ＋ 与 L1 段行同名的平台字段（供平台判型／分母／τ 扫描直接消费）。

    - ``segment_id`` = ``qiang_id``；``f0_hz`` = 核中位数；
    - ``n_valid_frames`` = **核内**有效帧（可判性按平台判据窗长判定）；
    - ``turns``／``turns_valid``／``pp_cents``／``rate_hz`` = 核内往复度（腹内往复）；
    - ``clamped_candidate_frames``／``output_at_grid_min_frames`` = 核内低频不可靠帧计数。
    本函数**不判型**、不设 τ。
    """
    rows = []
    for s in segments:
        r = asdict(s)
        r["l1_segment_ids"] = list(s.l1_segment_ids)
        r["frames"] = list(s.frames)
        r["core_frames"] = None if s.core_frames is None else list(s.core_frames)
        r.update({
            "segment_id": s.qiang_id,
            "f0_hz": s.core_f0_hz,
            "n_valid_frames": s.n_valid_core_frames,
            "frames_total": int(s.frames[1] - s.frames[0] + 1),
            "turns": s.turns_core,
            "turns_valid": s.turns_core_valid,
            "pp_cents": s.pp_core_cents,
            "rate_hz": s.rate_core_hz,
            "layer": "L2",
            "combo": combo_key(s.boundary, s.core, s.attach),
        })
        rows.append(r)
    return rows


def qiang_params_snapshot(boundary: str, core: str, attach: str, params: dict | None = None) -> dict:
    """供运行描述（run descriptor）登记的参数面（进 run_id 哈希）。"""
    p = dict(QIANG_PARAMS_V1, **(params or {}))
    p = {k: (list(v) if isinstance(v, tuple) else v) for k, v in p.items()}
    p.update({"boundary": boundary, "core": core, "attach": attach})
    return p
