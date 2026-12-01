# SPDX-License-Identifier: GPL-3.0-only
"""v1.0 第 3′ 步：L2 音腔段的平台接线（分段设计规格 10-8；通过条件在实现前写定，不得修改）。

守卫：
- 不启用 ⇒ 配置块无 ``qiang_layer``、无 ``qiang_*`` 件，analyze_case 无 ``"qiang"`` 键（R1 单元面）；
- 启用 ⇒ L1 段行与不启用时完全相同（R2 单元面）；run_id 随之变、同参两跑 run_id 相同；
  L2 参数一变 run_id 必变；L2 件齐备且用平台机制出计数／分布／扫描；
- 合成"345 Hz → 0.2 s 滑音 → 400 Hz"：主档下 400 Hz 腔段腔头偏离 < −100 音分；
- 非法组合键在重计算之前报错；CLI 开关可用；code_version.json 每次运行都写。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from acouscope.analysis import qiang_layer as QL
from acouscope.analysis.readout import (
    RecordingCase,
    analyze_case,
    cases_from_json,
    main,
    parse_qiang_layer,
    run_batch,
)
from acouscope.analysis.tonic_ref import REF_ABSOLUTE, REF_MAIN_TONE

SR = 44100
KW = dict(window_s=3.0, min_window_s=1.0)


def _render(path):
    """345 Hz 1.2 s → 0.2 s 滑音 → 400 Hz 1.6 s → 静音 0.3 s → 400 Hz 1.2 s（谐波合成）。"""
    from acouscope.audio import AudioIO

    parts = [
        np.full(int(1.2 * SR), 345.0),
        np.geomspace(345.0, 400.0, int(0.2 * SR), endpoint=False),
        np.full(int(1.6 * SR), 400.0),
        np.zeros(int(0.3 * SR)),
        np.full(int(1.2 * SR), 400.0),
    ]
    f = np.concatenate(parts)
    phase = 2 * np.pi * np.cumsum(f) / SR
    x = sum((0.5 / k) * np.sin(k * phase) for k in range(1, 7))
    env = (f > 0).astype(float)
    ramp = np.minimum(np.arange(env.size) / (0.01 * SR), 1.0)
    on2 = int(3.3 * SR)
    ramp2 = np.ones(env.size)
    ramp2[on2:] = np.minimum(np.arange(env.size - on2) / (0.01 * SR), 1.0)
    AudioIO().save((0.4 * x * env * ramp * ramp2).astype(np.float32), SR, str(path))
    return path


@pytest.fixture(scope="module")
def audio(tmp_path_factory):
    return _render(tmp_path_factory.mktemp("qiang_audio") / "glide.wav")


@pytest.fixture(scope="module")
def cases_path(audio, tmp_path_factory):
    p = tmp_path_factory.mktemp("qiang_cases") / "cases.json"
    p.write_text(json.dumps({"cases": [
        {"recording_id": "synth", "audio_path": str(audio), "label": "合成例"}]}), encoding="utf-8")
    return p


@pytest.fixture(scope="module")
def batches(cases_path, tmp_path_factory):
    root = tmp_path_factory.mktemp("qiang_runs")
    cases = cases_from_json(cases_path)
    off = run_batch(cases, out_dir=root / "off", tau_analysis=15.0, **KW)
    on = run_batch(cases, out_dir=root / "on", tau_analysis=15.0, qiang_layer="all", **KW)
    on2 = run_batch(cases, out_dir=root / "on2", tau_analysis=15.0, qiang_layer="all", **KW)
    return root, off, on, on2


def _load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _csv_without_run_id(path):
    import csv
    import io

    rows = list(csv.DictReader(io.StringIO(Path(path).read_text(encoding="utf-8-sig"))))
    assert rows and "run_id" in rows[0], path
    ids = {r.pop("run_id") for r in rows}
    return rows, ids


# ---------------------------------------------------------------- 组合键
def test_parse_qiang_layer():
    assert parse_qiang_layer(None) == [] and parse_qiang_layer("") == []
    assert parse_qiang_layer("main") == ["onset.f0.next"]
    assert len(parse_qiang_layer("all")) == 8
    assert parse_qiang_layer("silence.l1.split_mid,main,main") == ["silence.l1.split_mid", "onset.f0.next"]
    for bad in ("onset.f0", "onset.x.next", "previous", ["onset.f0.later"]):
        with pytest.raises(ValueError):
            parse_qiang_layer(bad)
    with pytest.raises(ValueError):
        parse_qiang_layer([])


def test_bad_combo_rejected_before_work(tmp_path):
    case = RecordingCase(recording_id="x", audio_path=str(tmp_path / "missing.wav"))
    with pytest.raises(ValueError):
        analyze_case(case, qiang_layer=["onset.f0.previous"])
    with pytest.raises(ValueError):
        run_batch([case], out_dir=tmp_path / "o", qiang_layer="nope")


# ---------------------------------------------------------------- R1／R2 单元面
def test_disabled_leaves_no_trace(batches):
    root, off, _, _ = batches
    desc = _load(root / "off" / "run_descriptor.json")
    assert "qiang_layer" not in desc["config"]
    assert not list((root / "off").glob("qiang_*"))
    assert "--qiang-layer" not in (root / "off" / "MANIFEST.md").read_text(encoding="utf-8")
    assert all("qiang" not in r for r in off["results"])


def test_l1_identical_when_enabled(batches):
    root, off, on, _ = batches
    for mode in (REF_ABSOLUTE, REF_MAIN_TONE):
        a = (root / "off" / f"segment_rows.synth.{mode}.csv").read_bytes()
        b = (root / "on" / f"segment_rows.synth.{mode}.csv").read_bytes()
        assert a == b, mode
        ra = _load(root / "off" / f"segment_rows.synth.{mode}.json")["rows"]
        rb = _load(root / "on" / f"segment_rows.synth.{mode}.json")["rows"]
        assert ra == rb, mode
    # 分布与配对 CSV 每行带 run_id 列（10-9 更正：启用 L2 ⇒ run_id 变，故不能逐字节比）：
    # 去掉 run_id 列后逐行逐格相同，且 run_id 列确为两次运行各自的 run_id
    for name in ("type_distribution.csv", "type_distribution.tau_analysis.csv",
                 "dual_calibre_pairing.csv", "dual_calibre_pairing.tau_analysis.csv"):
        a_rows, a_ids = _csv_without_run_id(root / "off" / name)
        b_rows, b_ids = _csv_without_run_id(root / "on" / name)
        assert a_rows == b_rows, name
        assert a_ids == {off["run_id"]} and b_ids == {on["run_id"]}, name


def test_run_id_content_addressed(batches, cases_path, tmp_path, monkeypatch):
    root, off, on, on2 = batches
    assert on["run_id"] != off["run_id"]
    assert on["run_id"] == on2["run_id"]
    cfg = _load(root / "on" / "run_descriptor.json")["config"]["qiang_layer"]
    assert len(cfg["combos"]) == 8 and cfg["main_combo"] == "onset.f0.next"
    assert cfg["params"]["core_tol_cents"] == QL.QIANG_PARAMS_V1["core_tol_cents"]
    assert cfg["onset_params"]["version"] == "onset_v1"
    # 组合不同 ⇒ run_id 不同（不跑全流程：只比描述符）
    main_only = run_batch(cases_from_json(cases_path), out_dir=tmp_path / "m",
                          tau_analysis=15.0, qiang_layer="main", **KW)
    assert main_only["run_id"] not in (on["run_id"], off["run_id"])
    # 参数不同 ⇒ run_id 不同
    monkeypatch.setitem(QL.QIANG_PARAMS_V1, "core_tol_cents", 45.0)
    changed = run_batch(cases_from_json(cases_path), out_dir=tmp_path / "p",
                        tau_analysis=15.0, qiang_layer="main", **KW)
    assert changed["run_id"] != main_only["run_id"]


# ---------------------------------------------------------------- L2 件
def test_qiang_artifacts_complete_and_platform_shaped(batches):
    root, _, on, _ = batches
    out = root / "on"
    combos = parse_qiang_layer("all")
    for mode in (REF_ABSOLUTE, REF_MAIN_TONE):
        for key in combos:
            for name in (f"qiang_rows.synth.{mode}.{key}.json", f"qiang_rows.synth.{mode}.{key}.csv",
                         f"qiang_tau_sweep.synth.{mode}.{key}.json",
                         f"qiang_type_distribution.synth.{mode}.{key}.json",
                         f"qiang_type_distribution.tau_analysis.synth.{mode}.{key}.json"):
                assert (out / name).is_file(), name
            rows = _load(out / f"qiang_rows.synth.{mode}.{key}.json")
            assert rows["run_id"] == on["run_id"] and rows["combo"] == key and rows["layer"] == "L2"
            dist = _load(out / f"qiang_type_distribution.tau_analysis.synth.{mode}.{key}.json")
            assert dist["tau_cents"] == 15.0
            counts = dist["counts_per_recording"]
            assert sum(v for k, v in counts.items() if k != "合计") == counts["合计"]
    cbt = _load(out / "qiang_counts_by_tau.synth.json")
    assert set(cbt["by_ref_mode"][REF_ABSOLUTE]) == set(combos)
    summ = _load(out / "qiang_summary.json")
    assert summ["run_id"] == on["run_id"] and summ["n_onsets"]["synth"] >= 1
    assert len(summ["per_recording"]) == 2 * len(combos)
    manifest = (out / "MANIFEST.md").read_text(encoding="utf-8")
    assert "qiang_summary.json" in manifest and "--qiang-layer" in manifest


def test_rows_are_global_time_and_link_l1(batches):
    root, _, on, _ = batches
    out = root / "on"
    l1_ids = {r["segment_id"] for r in _load(out / "segment_rows.synth.absolute.json")["rows"]}
    rows = _load(out / "qiang_rows.synth.absolute.silence.l1.next.json")["rows"]
    assert rows and {r["window_start_s"] for r in rows} <= {0.0, 3.0}
    assert any(r["window_start_s"] == 3.0 and r["start_s"] >= 3.0 for r in rows)
    for r in rows:
        assert r["segment_id"] == f"{r['start_s']:.3f}-{r['end_s']:.3f}"
        if r["core_start_s"] is not None:
            assert r["start_s"] <= r["core_start_s"] <= r["core_end_s"] <= r["end_s"]
        assert set(r["l1_segment_ids"]) <= l1_ids


def test_glide_recovered_as_head_main_combo(batches):
    root, _, _, _ = batches
    rows = _load(root / "on" / "qiang_rows.synth.absolute.onset.f0.next.json")["rows"]
    hits = [r for r in rows if r["f0_hz"] and abs(1200 * np.log2(r["f0_hz"] / 400.0)) < 30
            and r["start_s"] < 1.45 and r["core_start_s"] > 1.2]
    assert hits, [(r["start_s"], r["core_start_s"], r["f0_hz"]) for r in rows]
    assert hits[0]["head_deviation_cents"] < -100.0


def test_code_version_written_both_ways(batches):
    root, off, on, _ = batches
    for d, run in (("off", off), ("on", on)):
        cv = _load(root / d / "code_version.json")
        assert cv["run_id"] == run["run_id"]
        assert set(cv) >= {"git_commit", "dirty_files", "dirty_sha256"}


# ---------------------------------------------------------------- analyze_case 与 CLI
def test_analyze_case_default_and_enabled(audio):
    case = RecordingCase(recording_id="synth", audio_path=str(audio), label="合成例")
    off = analyze_case(case, run_id_="run-x", **KW)
    on = analyze_case(case, run_id_="run-x", qiang_layer=["onset.f0.next"], **KW)
    assert "qiang" not in off
    dump = lambda o: json.dumps(o, ensure_ascii=False, sort_keys=True, default=str)
    for key in ("rows", "distributions", "sweeps", "pairing", "windows"):
        assert dump(on[key]) == dump(off[key]), key
    assert on["qiang"]["combos"] == ["onset.f0.next"]
    assert set(on["qiang"]["rows"]) == {REF_ABSOLUTE, REF_MAIN_TONE}


def test_cli_flag(cases_path, tmp_path):
    out = tmp_path / "cli"
    rc = main(["--cases", str(cases_path), "--out", str(out), "--window-s", "3",
               "--min-window-s", "1", "--qiang-layer", "main"])
    assert rc == 0
    assert (out / "qiang_summary.json").is_file()
    assert _load(out / "run_descriptor.json")["config"]["qiang_layer"]["combos"] == ["onset.f0.next"]



# ---------------------------------------------------------------- 10-13：反转计数器开关
def test_turns_counter_registered_and_default_unchanged(cases_path, batches, tmp_path):
    root, off, _, _ = batches
    assert "turns_counter" not in _load(root / "off" / "run_descriptor.json")["config"]
    sym = run_batch(cases_from_json(cases_path), out_dir=tmp_path / "sym", tau_analysis=15.0,
                    turns_counter="symmetric", **KW)
    cfg = _load(tmp_path / "sym" / "run_descriptor.json")["config"]
    assert cfg["turns_counter"] == "symmetric"
    assert sym["run_id"] != off["run_id"]
    assert "--turns-counter symmetric" in (tmp_path / "sym" / "MANIFEST.md").read_text(encoding="utf-8")
    # 段界与头尾偏离不受计数器影响
    a = _load(root / "off" / "segment_rows.synth.absolute.json")["rows"]
    b = _load(tmp_path / "sym" / "segment_rows.synth.absolute.json")["rows"]
    assert [r["segment_id"] for r in a] == [r["segment_id"] for r in b]
    assert [r["head_deviation_cents"] for r in a] == [r["head_deviation_cents"] for r in b]
    with pytest.raises(ValueError):
        run_batch(cases_from_json(cases_path), out_dir=tmp_path / "bad", turns_counter="v1", **KW)


def test_turns_counter_cli_flag(cases_path, tmp_path):
    out = tmp_path / "cli_sym"
    rc = main(["--cases", str(cases_path), "--out", str(out), "--window-s", "3",
               "--min-window-s", "1", "--qiang-layer", "main", "--turns-counter", "symmetric"])
    assert rc == 0
    cfg = _load(out / "run_descriptor.json")["config"]
    assert cfg["turns_counter"] == "symmetric" and cfg["qiang_layer"]["combos"] == ["onset.f0.next"]
