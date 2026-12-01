# SPDX-License-Identifier: GPL-3.0-only
"""精简包（core）形态：随包不带 ffmpeg / llama.cpp / Ollama / 大模型时，
各组件应报「未安装」，应用内装一次后被运行时找到；首次启动提示只出现一次。

零外网：安装走本地构造的假压缩包；随包目录与数据目录全部指向 tmp_path。
"""
import io
import os
import sys
import tarfile
import types
import zipfile
from dataclasses import replace

sys.path.insert(0, "src")
import pytest

from acouscope import state
from acouscope.system import components as comp


@pytest.fixture
def core_env(tmp_path, monkeypatch):
    """模拟 core 包：随包 resources 里没有 bin/ 与 models/；系统 PATH 里也没有。"""
    data = tmp_path / "data"
    data.mkdir()
    empty = tmp_path / "empty_resources"
    empty.mkdir()
    import acouscope.ai.llama_runtime as lr
    import acouscope.ai.ollama_engines as oe
    import acouscope.ai.ollama_runtime as orr
    import acouscope.analysis.backends.rmvpe as rm
    import acouscope.analysis.backends.swift_f0 as sf
    import acouscope.audio.io as aio
    import acouscope.utils.config as cfg
    for mod in (comp, lr, oe, rm, sf, cfg):
        monkeypatch.setattr(mod, "get_data_dir", lambda d=data: d)
    monkeypatch.setattr(comp, "_bundle_root", lambda: empty)
    monkeypatch.setattr(lr, "_DEV_LLAMA_BIN", empty / "bin" / "llama-server")
    monkeypatch.setattr(orr, "_DEV_OLLAMA_DIR", empty / "bin" / "ollama")
    monkeypatch.setattr(oe, "_bundle_dir", lambda: empty / "bin" / "ollama")
    monkeypatch.setattr(aio, "__file__", str(empty / "audio" / "io.py"))
    monkeypatch.delenv("ACOUSECOPE_LLAMA_BIN", raising=False)
    monkeypatch.delenv("ACOUSCOPE_OLLAMA_BIN", raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr("shutil.which", lambda *_a, **_k: None)
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    # rmvpe / swift_f0 的随包 / pip 副本一并屏蔽
    monkeypatch.setattr(rm, "_resolve_model_path", lambda: _user_only(data, "rmvpe.onnx"))
    monkeypatch.setattr(sf, "_resolve_model_path", lambda: _user_only(data, "swift_f0.onnx"))
    return data


def _user_only(data, name):
    p = data / "models" / name
    return str(p) if p.exists() else None


def _fake_assets(tmp_path):
    z = tmp_path / "ff.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("ffmpeg", b"#!/bin/sh\n")
    lt = tmp_path / "l.tgz"
    with tarfile.open(lt, "w:gz") as t:
        ti = tarfile.TarInfo("llama-b1/llama-server")
        ti.size, ti.mode = 3, 0o755
        t.addfile(ti, io.BytesIO(b"bin"))
    ot = tmp_path / "o.tgz"
    with tarfile.open(ot, "w:gz") as t:
        ti = tarfile.TarInfo("ollama")
        ti.size, ti.mode = 3, 0o755
        t.addfile(ti, io.BytesIO(b"bin"))
    m = tmp_path / "m.onnx"
    m.write_bytes(b"model")
    return {"ffmpeg": z, "llama_cpp": lt, "ollama": ot, "swift_f0": m, "rmvpe": m}


def test_core_layout_reports_everything_not_installed(core_env):
    for c in comp.list_components():
        if c.gguf_id:
            continue
        assert comp.status(c.id) is comp.Status.NOT_INSTALLED, c.id
        assert comp.effective_path(c.id) is None
        assert comp.installed_bytes(c.id) == 0


def test_install_once_then_runtime_finds_each_component(core_env, tmp_path, monkeypatch):
    files = _fake_assets(tmp_path)
    for cid, f in files.items():
        c = comp.get_component(cid)
        # 内层（zip 内二进制）校验在 test_components.py 另测，这里置空
        monkeypatch.setitem(comp._BY_ID, cid,
                            replace(c, sha256=comp.sha256_of(f), inner_sha256=""))
        assert comp.install_from_file(cid, f) == (comp.OK, ""), cid
        assert comp.status(cid) is comp.Status.INSTALLED, cid
        path = comp.effective_path(cid)
        assert path and str(core_env) in path, (cid, path)
        assert comp.installed_bytes(cid) > 0
    # 删除后回到「未安装」，且不留碎片
    for cid in files:
        assert comp.remove(cid) is True
        assert comp.status(cid) is comp.Status.NOT_INSTALLED, cid
    assert not (core_env / "engines" / "llama_cpp" / "current").exists()


# ------------------------------------------------------------------ 首启提示
@pytest.fixture
def hint_env(tmp_path, monkeypatch):
    monkeypatch.setattr(state, "state_path", lambda: tmp_path / "app_state.json")
    shown = []
    from acouscope.ui import main_window as mw
    monkeypatch.setattr(mw, "show_toast",
                        lambda parent, msg, level="info", duration=0, **k:
                        shown.append((msg, level)))
    missing = {"ffmpeg": comp.Status.NOT_INSTALLED,
               "swift_f0": comp.Status.NOT_INSTALLED}
    monkeypatch.setattr(comp, "status", lambda cid: missing[cid])
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    return types.SimpleNamespace(shown=shown, missing=missing, mw=mw)


def _call(env):
    fake = types.SimpleNamespace()
    env.mw.MainWindow._maybe_show_components_hint(fake)
    return fake


def test_hint_shows_once_and_persists(hint_env):
    _call(hint_env)
    assert len(hint_env.shown) == 1 and hint_env.shown[0][1] == "info"
    assert state.is_components_hint_shown() is True
    _call(hint_env)                       # 新一次启动（新对象）也不再提示
    assert len(hint_env.shown) == 1


def test_hint_silent_when_recommended_parts_present(hint_env):
    hint_env.missing["ffmpeg"] = comp.Status.EXTERNAL
    hint_env.missing["swift_f0"] = comp.Status.BUNDLED
    _call(hint_env)
    assert hint_env.shown == []
    assert state.is_components_hint_shown() is False      # 没提示就不记


def test_hint_ignores_parts_this_platform_cannot_install(hint_env, monkeypatch):
    monkeypatch.setattr(comp, "platform_supported",
                        lambda c: not c.macos_arm64_only)   # ffmpeg 不可装
    hint_env.missing["swift_f0"] = comp.Status.INSTALLED
    _call(hint_env)
    assert hint_env.shown == []


def test_hint_never_breaks_startup(hint_env, monkeypatch):
    monkeypatch.setattr(comp, "status",
                        lambda cid: (_ for _ in ()).throw(RuntimeError("x")))
    _call(hint_env)                       # 不抛即可
    assert hint_env.shown == []


def test_hint_guard_runs_once_per_window(hint_env):
    fake = types.SimpleNamespace()
    hint_env.mw.MainWindow._maybe_show_components_hint(fake)
    state.set_components_hint_shown(False)
    hint_env.mw.MainWindow._maybe_show_components_hint(fake)   # 同一窗口再调
    assert len(hint_env.shown) == 1
