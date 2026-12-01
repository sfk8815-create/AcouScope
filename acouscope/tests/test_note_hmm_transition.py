# SPDX-License-Identifier: GPL-3.0-only
"""NoteHMM 转移核修正与音高网格（设计规格 10-24；v0.99.20261124）。

通过条件在实现前写定于设计规格 10-24：不过即修代码，不改条件。
T-H1 转移核数值；T-H2/T-H3 缺省网格的帧预处理与观测与 v0.99 整数公式逐项相等；
T-H4 非等距网格；T-H5 纯律大三度；T-H6 输入不变与确定性；T-H7 build_pitch_grid 透传。
"""
from __future__ import annotations

import numpy as np
import pytest

from acouscope.analysis.note_hmm import NoteHMM
from acouscope.dsp.units import hz_to_midi

DT = 256.0 / 44100.0
BPS = 3
PREF = float(np.log(1.0 - 0.99))


def s(b, k):
    return b * BPS + k


def n_of(dur):
    return int(round(dur / DT))


def tone(f, dur):
    return np.full(n_of(dur), float(f))


def sil(dur):
    return np.full(n_of(dur), np.nan)


def glide(f0, f1, dur):
    return f0 * (f1 / f0) ** np.linspace(0.0, 1.0, n_of(dur))


def vib(f, cents, rate, dur):
    tt = np.arange(n_of(dur)) * DT
    return f * 2.0 ** (cents * np.sin(2 * np.pi * rate * tt) / 1200.0)


def make(*parts):
    f = np.concatenate(parts)
    t = np.arange(f.size) * DT
    c = np.where(np.isfinite(f), 0.9, 0.0)
    return t, f, c


def hz(midi):
    return 440.0 * 2.0 ** ((midi - 69.0) / 12.0)


SIGNALS = {
    "stable": make(sil(0.05), tone(440.0, 0.5), sil(0.05)),
    "half_bin": make(tone(440.0 * 2 ** (50 / 1200), 0.4)),
    "vibrato50": make(vib(392.0, 50.0, 5.5, 0.8)),
    "glide": make(glide(345.0, 400.0, 0.19), tone(400.0, 0.3)),
    "two_connected": make(tone(330.0, 0.3), tone(370.0, 0.3)),
    "with_silence": make(tone(262.0, 0.25), sil(0.1), tone(294.0, 0.25)),
    "wide": make(tone(hz(40), 0.3), sil(0.1), tone(hz(85), 0.3)),
    "low": make(tone(50.0, 0.3)),
    "high": make(tone(3000.0, 0.3)),
}

GRID_12TET = (np.arange(20, 111, dtype=float) - 69.0) * 100.0


def grid_from_tuning(name: str, root_hz: float) -> np.ndarray:
    from acouscope.analysis.pitch_grid import grid_cents_for_tuning
    from acouscope.analysis.tunings.templates import get_tuning

    deg = np.asarray(grid_cents_for_tuning(get_tuning(name)), dtype=float)
    root_c = 1200.0 * np.log2(root_hz / 440.0)
    pts = np.unique(np.round(np.concatenate([root_c + 1200.0 * k + deg for k in range(-6, 7)]), 9))
    return pts[(pts >= -4900.0) & (pts <= 4100.0)]


# ---------------------------------------------------------------------------
def test_h1_transition_values():
    T = NoteHMM()._build_transition(45)
    for d in (1, 13):
        exp = PREF + np.log(1.0 - d / 14.0)
        for k in range(BPS):
            assert abs(T[s(0, 1), s(d, k)] - exp) <= 1e-12, d
    for d in (14, 20, 39, 40, 44):
        for k in range(BPS):
            assert np.isneginf(T[s(0, 1), s(d, k)]), d
    sub = T[: 45 * BPS, : 45 * BPS]
    assert not np.any(sub == 0.0)
    assert abs(np.max(sub) - np.log(0.99)) <= 1e-12


def _old_frame_inits(f0):
    voiced = np.isfinite(f0) & (f0 > 0)
    if not voiced.any():
        return 0, np.full(f0.size, np.nan)
    m = hz_to_midi(np.where(voiced, f0, 440.0))
    lo = max(35, int(np.floor(m[voiced].min())))
    hi = min(35 + 64, int(np.ceil(m[voiced].max())) + 1)
    hi = max(hi, lo + 1)
    return hi - lo, np.clip(hz_to_midi(f0), float(lo), float(hi)) - float(lo)


@pytest.mark.parametrize("name", sorted(SIGNALS))
def test_h2_frame_inits_default(name):
    t, f, c = SIGNALS[name]
    h = NoteHMM()
    r = h._frame_inits(t, f, c)
    n_old, x_old = _old_frame_inits(f)
    assert r[5] - r[4] == n_old
    assert np.array_equal(r[6], x_old, equal_nan=True)
    assert np.array_equal(h._rel, np.arange(n_old, dtype=float))


@pytest.mark.parametrize("name", sorted(SIGNALS))
def test_h3_obs_default(name):
    t, f, c = SIGNALS[name]
    h = NoteHMM()
    r = h._frame_inits(t, f, c)
    n = r[5] - r[4]
    if n <= 0:
        return
    h._n_state = n * BPS + 1
    lsw, pv = h._obs_components()
    for tt in range(f.size):
        got = h._frame_log_obs(tt, r[3], r[6], r[2], pv, lsw)
        exp = np.full(h._n_state, -np.inf)
        if not r[3][tt]:
            exp[-1] = 0.0
        else:
            d = np.abs(np.arange(n, dtype=float) - float(r[6][tt]))
            g = np.where(d <= 3.0, -0.5 * (d / 0.8) ** 2, -np.inf)
            g -= np.max(g)
            lg = g - np.log(np.exp(g).sum())
            p = min(float(pv * np.clip(r[2][tt], 0.0, 1.0)), 1.0)
            lp = np.log(p) + lg[:, None] + lsw[None, :]
            idx = np.arange(n)[:, None] * BPS + np.arange(BPS)[None, :]
            exp[idx.ravel()] = lp.ravel()
            exp[-1] = np.log(max(1.0 - p, 1e-300))
        assert np.array_equal(got, exp), tt


def test_h4_nonuniform_grid():
    h = NoteHMM(grid_cents=[0.0, 21.5, 200.0, 600.0])
    t, f, c = make(tone(440.0, 0.2), tone(440.0 * 2 ** (600 / 1200), 0.2))
    r = h._frame_inits(t, f, c)
    assert r[5] - r[4] == 4
    assert np.allclose(h._rel, [0.0, 0.215, 2.0, 6.0], atol=1e-12)
    T = h._build_transition(4)
    for k in range(BPS):
        assert np.isneginf(T[s(0, 1), s(1, k)])
        assert np.isneginf(T[s(1, 1), s(0, k)])
    for a, b, d in ((0, 2, 2.0), (1, 2, 1.785), (0, 3, 6.0), (3, 0, 6.0)):
        exp = PREF + np.log(1.0 - d / 14.0)
        assert abs(T[s(a, 1), s(b, 0)] - exp) <= 1e-12, (a, b)
    h._n_state = 4 * BPS + 1
    lsw, pv = h._obs_components()
    obs = h._frame_log_obs(0, np.array([True]), np.array([1.0]), np.array([0.9]), pv, lsw)
    finite = np.isfinite(obs[:-1]).reshape(4, BPS).all(axis=1)
    assert finite.tolist() == [True, True, True, False]
    d = np.abs(np.array([0.0, 0.215, 2.0]) - 1.0)
    lg = -0.5 * (d / 0.8) ** 2
    lg -= lg.max()
    lg -= np.log(np.exp(lg).sum())
    p = min(float(pv * 0.9), 1.0)
    for k in range(3):
        for j in range(BPS):
            assert abs(obs[s(k, j)] - (np.log(p) + lg[k] + lsw[j])) <= 1e-12


def test_h5_just_major_third():
    t, f, c = make(sil(0.05), tone(440.0 * 2 ** (386.3137 / 1200), 0.5), sil(0.05))
    a = NoteHMM().segment(t, f, c)
    b = NoteHMM(grid_cents=grid_from_tuning("just_major", 440.0)).segment(t, f, c)
    assert len(a) == 1 and len(b) == 1
    assert a[0].f0_hz == b[0].f0_hz


def test_h6_inputs_untouched_and_deterministic():
    for grid in (None, grid_from_tuning("chinese_sanfen_sunyi_12", 367.959)):
        t, f, c = SIGNALS["vibrato50"]
        t0, f0, c0 = t.copy(), f.copy(), c.copy()
        a = NoteHMM(grid_cents=grid).segment(t, f, c)
        b = NoteHMM(grid_cents=grid).segment(t, f, c)
        assert a == b
        assert np.array_equal(t, t0) and np.array_equal(f, f0, equal_nan=True) and np.array_equal(c, c0)


@pytest.mark.parametrize("glide_on", [False, True])
def test_h7_build_pitch_grid_passthrough(glide_on):
    from acouscope.analysis.glide_attach import glide_attach_params
    from acouscope.analysis.pitch_grid import build_pitch_grid

    ga = glide_attach_params("v1") if glide_on else None
    for name in ("glide", "two_connected", "with_silence", "vibrato50", "wide"):
        t, f, c = SIGNALS[name]
        base = build_pitch_grid(t, f, c, segmenter="hmm", glide_attach=ga)
        got = build_pitch_grid(t, f, c, segmenter="hmm", glide_attach=ga, hmm_grid_cents=GRID_12TET)
        assert got.notes == base.notes, name
