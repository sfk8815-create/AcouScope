# SPDX-License-Identifier: GPL-3.0-only
"""滑音腔头回挂（v1.0 分段设计规格 10-18）。GLIDE_ATTACH_V1

NoteHMM 的音级段内半音序号差 ≤ 1（约 2 个半音），大于约 150 音分的滑音会被切出：
滑音前段自成短段、落在任何段之外、或并入前一音的段尾，后一音的腔头因此丢失、
头偏离读小（C4′ dev：\\|HG\\| = 250 音分的腔头捕获率为 0%）。

本模块是 NoteHMM 分段（含吟猱合并）之后的**纯后处理**：把单向朝目标音移动的
滑音帧挂回目标音作腔头。不改 NoteHMM，不改头尾偏离的读法（仍为
``note_hmm._edge_deviation_cents``：段首/末窗中位数相对整段中位数）。

判定只用 F0 的音分差（自身相对量），整体平移 F0 不改变判定（单元测试守卫）。
反转判定用平台对称迟滞计数 :func:`cavity_type._hysteretic_turns_pos_sym`。

开关：``glide_attach ∈ GLIDE_ATTACH_MODES``，默认 ``"off"``（与 v0.99 逐项相同）。
"""

from __future__ import annotations

from typing import Sequence

import numpy as np

from ..dsp.units import hz_to_midi
from .cavity_type import _hysteretic_turns_pos_sym
from .note_hmm import NoteSegment, _edge_deviation_cents

GLIDE_ATTACH_MODES: tuple[str, ...] = ("off", "v1")

GLIDE_ATTACH_PARAMS_V1: dict = {
    "version": "glide_attach_v1",
    "max_gap_frames": 2,
    "frag_max_s": 0.30,
    "head_max_s": 0.50,
    "mono_thr_cents": 10.0,
    "join_tol_cents": 50.0,
    "end_win_frames": 3,
    "min_travel_cents": 60.0,
    "exit_cents": 25.0,
    "plateau_min_s": 0.08,
    "split_min_span_cents": 100.0,
    "split_min_s": 0.04,
    "keep_min_s": 0.08,
    "smooth_frames": 5,
}

INTER = "inter"


def glide_attach_params(mode: str) -> dict | None:
    """开关值 → 参数表（``"off"`` ⇒ ``None``）；非法值报错。"""
    if mode == "off":
        return None
    if mode == "v1":
        return dict(GLIDE_ATTACH_PARAMS_V1)
    raise ValueError(f"glide_attach 须为 {GLIDE_ATTACH_MODES}，得到 {mode!r}")


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------


def _running_median(c: np.ndarray, k: int) -> np.ndarray:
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


def _edge_med(c: np.ndarray, i: int, j: int, n: int, *, last: bool) -> float | None:
    """[i, j] 内首（末）n 个有效帧的音分中位数。"""
    v = c[i : j + 1]
    v = v[np.isfinite(v)]
    if v.size == 0:
        return None
    v = v[-n:] if last else v[:n]
    return float(np.median(v))


def _seg_frames(seg) -> tuple[int, int]:
    runs = seg.state_runs
    return int(runs[0][0]), int(runs[-1][1])


def _merge_runs(runs: list) -> list:
    out: list = []
    for r in sorted(runs, key=lambda x: x[0]):
        if out and out[-1][4] == r[4] and out[-1][1] + 1 == r[0]:
            prev = out[-1]
            out[-1] = (prev[0], r[1], prev[2], r[3], prev[4])
        else:
            out.append(tuple(r))
    return out


def _split_runs(runs: list, a: int) -> tuple[list, list]:
    """把 runs 在帧 a 处切开：返回（< a 的部分, ≥ a 的部分）。"""
    keep, move = [], []
    for r0, r1, s0, s1, st in runs:
        if r1 < a:
            keep.append((r0, r1, s0, s1, st))
        elif r0 >= a:
            move.append((r0, r1, s0, s1, st))
        else:
            keep.append((r0, a - 1, s0, None, st))
            move.append((a, r1, None, s1, st))
    return keep, move


def segment_from_frames(t, f0, cv, i: int, j: int, runs) -> NoteSegment:
    """按 v0.99 原口径由帧范围重建 NoteSegment（f0 中位数、midi、置信度、头尾偏离）。"""
    runs = [(int(r0), int(r1), float(t[r0]), float(t[r1]), str(st)) for r0, r1, _a, _b, st in runs]
    f0v = f0[i : j + 1]
    f0v = f0v[np.isfinite(f0v) & (f0v > 0)]
    f0_med = float(np.median(f0v))
    return NoteSegment(
        start_s=float(t[i]),
        end_s=float(t[j]),
        f0_hz=f0_med,
        midi=int(round(hz_to_midi(f0_med))),
        conf=float(np.median(cv[i : j + 1])),
        state=runs[0][4],
        state_runs=tuple(runs),
        head_deviation_cents=_edge_deviation_cents(f0, t, i, j, f0_med, tail=False),
        tail_deviation_cents=_edge_deviation_cents(f0, t, i, j, f0_med, tail=True),
    )


# ---------------------------------------------------------------------------
# 核心
# ---------------------------------------------------------------------------


class _Ctx:
    def __init__(self, t, f0, cv, p):
        self.t, self.f0, self.cv, self.p = t, f0, cv, p
        self.dt = float(np.median(np.diff(t))) if t.size > 1 else 0.0
        ok = np.isfinite(f0) & (f0 > 0)
        self.valid = ok
        self.c = np.full(f0.size, np.nan)
        self.c[ok] = 1200.0 * np.log2(f0[ok])
        self.cs = _running_median(self.c, int(p["smooth_frames"]))
        self.cs[~ok] = np.nan

    def frames(self, sec: float) -> int:
        return int(round(sec / self.dt)) if self.dt > 0 else 0

    def turn_free(self, a: int, b: int) -> bool:
        v = self.cs[a : b + 1]
        v = v[np.isfinite(v)]
        if v.size < 3:
            return True
        return _hysteretic_turns_pos_sym(v, float(self.p["mono_thr_cents"]))[0] == 0


def _collect(items: list, k: int, x: _Ctx):
    """为目标段 items[k] 收集回挂帧。返回 (new_start, parts) 或 None。"""
    p = x.p
    S = items[k]
    s0, s1 = S["i"], S["j"]
    nwin = int(p["end_win_frames"])
    # 反转检查的右端：S 的前 nwin 个有效帧
    chk = s0
    seen = 0
    while chk <= s1 and seen < nwin:
        seen += int(x.valid[chk])
        chk += 1
    chk -= 1
    head_lim = s0 - x.frames(float(p["head_max_s"]))
    max_gap = int(p["max_gap_frames"])
    pos = s0
    parts: list = []
    idx_prev = k - 1
    while True:
        prev = items[idx_prev] if idx_prev >= 0 else None
        lo = (prev["j"] + 1) if prev is not None else 0
        hi = pos - 1
        # ① 未归段帧
        if hi >= lo:
            kk, inv, run_start = hi, 0, hi + 1
            silence = False
            while kk >= lo:
                if x.valid[kk]:
                    inv = 0
                    run_start = kk
                else:
                    inv += 1
                    if inv > max_gap:
                        silence = True
                        break
                kk -= 1
            if run_start > hi:  # 全为无效帧
                if silence or (hi - lo + 1) > max_gap:
                    break
            else:
                best = None
                a = hi
                while a >= max(run_start, head_lim):
                    if not x.turn_free(a, chk):
                        break
                    best = a
                    a -= 1
                if best is None or int(x.valid[best : hi + 1].sum()) < 2:
                    break
                parts.append(("free", None, best, hi))
                pos = best
                if silence or best > run_start or best <= head_lim:
                    break
                if pos - lo > max_gap:  # 前面还隔着 > max_gap 的无效帧
                    break
        if prev is None:
            break
        if pos - prev["j"] - 1 > max_gap:
            break
        pi, pj = prev["i"], prev["j"]
        dur = (pj - pi + 1) * x.dt
        m_p = float(np.nanmedian(x.c[pi : pj + 1]))
        plateau = (np.abs(x.cs[pi : pj + 1] - m_p) <= float(p["exit_cents"])).sum() * x.dt >= float(p["plateau_min_s"])
        if dur <= float(p["frag_max_s"]) and not plateau:
            # ② 整段并入短段
            if pi < head_lim or not x.turn_free(pi, chk):
                break
            pf = _edge_med(x.c, pi, pj, nwin, last=False)
            pl = _edge_med(x.c, pi, pj, nwin, last=True)
            m_s = float(np.nanmedian(x.c[s0 : s1 + 1]))
            d = np.sign(m_s - pf)
            if d == 0 or d * (pl - pf) < float(p["mono_thr_cents"]):
                break
            parts.append(("seg", idx_prev, pi, pj))
            pos = pi
            idx_prev -= 1
            continue
        # ③ 长段（或有平台的短段）：切下末尾的离开段
        a = None
        kk = pj
        while kk >= max(pi, head_lim):
            v = x.cs[kk]
            if not np.isfinite(v) or abs(v - m_p) <= float(p["exit_cents"]):
                break
            if not x.turn_free(kk, chk):
                break
            a = kk
            kk -= 1
        if a is not None:
            cf = _edge_med(x.c, a, pj, nwin, last=False)
            cl = _edge_med(x.c, a, pj, nwin, last=True)
            m_s = float(np.nanmedian(x.c[s0 : s1 + 1]))
            d = np.sign(m_s - cf)
            if (d != 0 and d * (cl - cf) >= float(p["split_min_span_cents"])
                    and (pj - a + 1) * x.dt >= float(p["split_min_s"])
                    and (a - pi) * x.dt >= float(p["keep_min_s"])):
                parts.append(("cut", idx_prev, a, pj))
                pos = a
        break
    if not parts:
        return None
    # 整体验收
    a_first = _edge_med(x.c, pos, s0 - 1, nwin, last=False)
    a_last = _edge_med(x.c, pos, s0 - 1, nwin, last=True)
    s_first = _edge_med(x.c, s0, s1, nwin, last=False)
    m_s = float(np.nanmedian(x.c[s0 : s1 + 1]))
    if a_first is None or a_last is None or s_first is None:
        return None
    if abs(a_last - s_first) > float(p["join_tol_cents"]):
        return None
    d = np.sign(m_s - a_first)
    if d == 0 or d * (a_last - a_first) < float(p["mono_thr_cents"]):
        return None
    if abs(m_s - a_first) < float(p["min_travel_cents"]):
        return None
    return pos, parts


def reattach_glide_heads(segs: Sequence[NoteSegment], times, f0_hz, conf=None, *,
                         params: dict | None = None) -> list[NoteSegment]:
    """滑音腔头回挂（规格 10-18）。``params=None`` ⇒ 原样返回（列表拷贝，元素同一对象）。

    未改动的段原样保留（同一对象）；改动的段按 v0.99 口径重建。输入不被修改。
    """
    segs = list(segs)
    if params is None or len(segs) == 0:
        return segs
    p = dict(GLIDE_ATTACH_PARAMS_V1, **dict(params))
    t = np.array(times, dtype=float, copy=True)
    f0 = np.array(f0_hz, dtype=float, copy=True)
    if t.size < 2:
        return segs
    cv = np.ones_like(f0) if conf is None else np.array(conf, dtype=float, copy=True)
    x = _Ctx(t, f0, cv, p)
    items = []
    for s in segs:
        if not s.state_runs:
            return segs  # 非 hmm 段：不处理
        i, j = _seg_frames(s)
        items.append({"i": i, "j": j, "runs": list(s.state_runs), "seg": s, "changed": False})
    order = sorted(range(len(items)), key=lambda q: items[q]["i"])
    items = [items[q] for q in order]
    k = len(items) - 1
    while k >= 0:
        res = _collect(items, k, x)
        if res is None:
            k -= 1
            continue
        pos, parts = res
        S = items[k]
        moved: list = []
        remove: list[int] = []
        for kind, idx, a, b in parts:
            if kind == "free":
                moved.append((a, b, None, None, INTER))
            elif kind == "seg":
                moved += list(items[idx]["runs"])
                remove.append(idx)
            else:  # cut
                keep, mv = _split_runs(items[idx]["runs"], a)
                items[idx]["runs"] = keep
                items[idx]["j"] = a - 1
                items[idx]["changed"] = True
                moved += mv
        S["runs"] = _merge_runs(moved + list(S["runs"]))
        S["i"] = pos
        S["changed"] = True
        for idx in sorted(remove, reverse=True):
            del items[idx]
            if idx < k:
                k -= 1
        k -= 1
    out = []
    for it in items:
        if not it["changed"]:
            out.append(it["seg"])
        else:
            out.append(segment_from_frames(t, f0, cv, it["i"], it["j"], it["runs"]))
    return out
