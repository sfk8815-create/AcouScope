# SPDX-License-Identifier: GPL-3.0-only
"""滑音腔头回挂的平台接线（规格 10-18）：开关登记、run_id、默认不变、CLI、全链路效果。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from acouscope.analysis.readout import RecordingCase, analyze_case, cases_from_json, main, run_batch

SR = 44100
KW = dict(window_s=3.0, min_window_s=1.0)


def _render(path):
    """300 Hz 0.8 s → 静音 0.2 s → 250 音分滑音 0.25 s → 400 Hz 1.2 s（谐波合成）。"""
    from acouscope.audio import AudioIO

    seg = [np.full(int(0.8 * SR), 300.0), np.zeros(int(0.2 * SR)),
           400.0 * 2 ** (np.linspace(-250, 0, int(0.25 * SR), endpoint=False) / 1200.0),
           np.full(int(1.2 * SR), 400.0)]
    f = np.concatenate(seg)
    on = f > 0
    phase = 2 * np.pi * np.cumsum(np.where(on, f, 0.0)) / SR
    x = sum((0.5 / k) * np.sin(k * phase) for k in range(1, 7)) * on
    env = np.ones(f.size)
    for start in (0, int(1.0 * SR)):
        n = int(0.01 * SR)
        env[start:start + n] = np.linspace(0, 1, n)
    AudioIO().save((0.4 * x * env).astype(np.float32), SR, str(path))
    return path


@pytest.fixture(scope="module")
def cases_path(tmp_path_factory):
    d = tmp_path_factory.mktemp("glide")
    audio = _render(d / "glide.wav")
    p = d / "cases.json"
    p.write_text(json.dumps({"cases": [{"recording_id": "g", "audio_path": str(audio)}]}), encoding="utf-8")
    return p


@pytest.fixture(scope="module")
def runs(cases_path, tmp_path_factory):
    root = tmp_path_factory.mktemp("glide_runs")
    cases = cases_from_json(cases_path)
    off = run_batch(cases, out_dir=root / "off", tau_analysis=15.0, **KW)
    on = run_batch(cases, out_dir=root / "on", tau_analysis=15.0, glide_attach="v1", **KW)
    return root, off, on


def _load(p):
    return json.loads(Path(p).read_text(encoding="utf-8"))


def test_default_not_registered_and_v1_registered(runs):
    root, off, on = runs
    c_off = _load(root / "off" / "run_descriptor.json")["config"]
    c_on = _load(root / "on" / "run_descriptor.json")["config"]
    assert "glide_attach" not in c_off
    assert c_on["glide_attach"]["mode"] == "v1"
    assert c_on["glide_attach"]["params"]["version"] == "glide_attach_v1"
    assert on["run_id"] != off["run_id"]
    assert "--glide-attach v1" in (root / "on" / "MANIFEST.md").read_text(encoding="utf-8")
    assert "--glide-attach" not in (root / "off" / "MANIFEST.md").read_text(encoding="utf-8")


def test_glide_head_recovered_end_to_end(runs):
    root, _, _ = runs
    def target(d):
        rows = _load(root / d / "segment_rows.g.absolute.json")["rows"]
        hits = [r for r in rows if r["end_s"] > 1.6 and r["start_s"] < 1.4
                and abs(1200 * np.log2(r["f0_hz"] / 400.0)) < 40]
        assert hits, [(r["start_s"], r["end_s"], r["f0_hz"]) for r in rows]
        return hits[0]
    a, b = target("off"), target("on")
    assert b["start_s"] <= 1.0 + 0.04
    assert b["head_deviation_cents"] < -120.0
    assert b["head_deviation_cents"] < (a["head_deviation_cents"] or 0.0) - 50.0


def test_bad_mode_rejected(tmp_path):
    case = RecordingCase(recording_id="x", audio_path=str(tmp_path / "missing.wav"))
    with pytest.raises(ValueError):
        analyze_case(case, glide_attach="v2")


def test_cli_flag(cases_path, tmp_path):
    out = tmp_path / "cli"
    rc = main(["--cases", str(cases_path), "--out", str(out), "--window-s", "3", "--min-window-s", "1",
               "--glide-attach", "v1", "--turns-counter", "symmetric"])
    assert rc == 0
    cfg = _load(out / "run_descriptor.json")["config"]
    assert cfg["glide_attach"]["mode"] == "v1" and cfg["turns_counter"] == "symmetric"
