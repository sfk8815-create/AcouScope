# SPDX-License-Identifier: GPL-3.0-only
"""缺可选组件时「提示并跳转」（设置 › 组件与模型）。

覆盖：ffmpeg 缺失 → MissingComponentError（仍是 RuntimeError）→ 主窗提示并跳页；
AI 本地引擎缺失 → 对话流提示 + 请求跳页（不弹「切远程」模态）；其余失败原样不变。
全部离屏、打桩，零外网、零真实引擎。
"""
import sys
import types
from pathlib import Path

sys.path.insert(0, "src")
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from acouscope.i18n import tr  # noqa: E402
from acouscope.system import components as comp  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


# ---------------------------------------------------------------- 异常类型
def test_missing_component_error_is_runtime_error():
    e = comp.MissingComponentError("ffmpeg", "x")
    assert isinstance(e, RuntimeError) and e.cid == "ffmpeg"
    assert comp.missing_component_of(e) == "ffmpeg"
    assert comp.missing_component_of(RuntimeError("FFmpeg 未找到")) is None
    assert comp.missing_component_of(comp.MissingComponentError("nope", "x")) is None
    assert comp.missing_component_of(None) is None


def test_audio_io_raises_missing_ffmpeg(monkeypatch, tmp_path):
    from acouscope.audio import io as aio
    monkeypatch.setattr(aio, "_get_ffmpeg_path", lambda: None)
    reader = aio.AudioIO()
    with pytest.raises(comp.MissingComponentError) as ei:
        reader._load_with_ffmpeg(tmp_path / "a.mp3", "mp3")
    assert ei.value.cid == "ffmpeg"
    assert "组件与模型" in str(ei.value)
    with pytest.raises(comp.MissingComponentError):
        reader._probe_ffmpeg(tmp_path / "a.mp3")


# ---------------------------------------------------------------- 主窗
def _fake_window(open_error):
    calls = types.SimpleNamespace(toasts=[], opened=[], status=[])

    class Label:
        def setText(self, t):
            calls.status.append(t)

        def repaint(self):
            pass

    class Controller:
        def open_file(self, p):
            raise open_error

    fake = types.SimpleNamespace(
        lbl_status=Label(), controller=Controller(),
        open_components_page=lambda cid=None: calls.opened.append(cid))
    return fake, calls


def test_load_file_missing_ffmpeg_toasts_and_jumps(monkeypatch):
    from acouscope.ui import main_window as mw
    fake, calls = _fake_window(comp.MissingComponentError("ffmpeg", "x"))
    monkeypatch.setattr(mw, "show_toast",
                        lambda parent, msg, level="info", **k:
                        calls.toasts.append((msg, level)))
    mw.MainWindow._load_file(fake, "/tmp/a.mp3")
    assert calls.opened == ["ffmpeg"]
    assert calls.toasts == [(
        tr("components.missing.toast").replace("{name}", tr("components.ffmpeg.name")),
        "warning")]
    assert calls.status[-1] == tr("status.ready")


def test_load_file_other_errors_unchanged(monkeypatch):
    from acouscope.ui import main_window as mw
    fake, calls = _fake_window(RuntimeError("boom"))
    monkeypatch.setattr(mw, "show_toast",
                        lambda parent, msg, level="info", **k:
                        calls.toasts.append((msg, level)))
    mw.MainWindow._load_file(fake, "/tmp/a.wav")
    assert calls.opened == []
    assert calls.toasts == [("无法打开文件:\nboom", "error")]


def test_open_components_page_selects_tab_and_card(app, monkeypatch):
    from acouscope.ui import main_window as mw
    from acouscope.ui.widgets.settings_dialog import SettingsDialog
    dlg = SettingsDialog()
    try:
        seen = []
        fake = types.SimpleNamespace(
            _settings_panel=dlg,
            _activate_settings_tab=lambda: seen.append("activated"))
        mw.MainWindow.open_components_page(fake, "ffmpeg")
        assert seen == ["activated"]
        assert dlg.stack.currentIndex() == 6
        assert dlg.nav.current_page() == 6
        assert tr("components.ffmpeg.name") in dlg.components_page.lbl_msg.text()
        # 无参数也安全
        mw.MainWindow.open_components_page(fake)
    finally:
        dlg.close()
        dlg.deleteLater()


def test_open_components_page_without_panel_is_safe():
    from acouscope.ui import main_window as mw
    fake = types.SimpleNamespace(_settings_panel=None,
                                 _activate_settings_tab=lambda: None)
    mw.MainWindow.open_components_page(fake, "ffmpeg")      # 不抛即可


# ---------------------------------------------------------------- AI 面板
@pytest.fixture
def ai_panel(app, monkeypatch, tmp_path):
    from acouscope.ai import hardware
    from acouscope.ui.widgets import ai_interpret as ai
    monkeypatch.setattr(ai, "_config_paths", lambda: [tmp_path / "ai.json"])
    monkeypatch.setattr(ai, "installed_ollama_names", lambda timeout=0.8: set())
    monkeypatch.setattr(ai, "remote_service_hint", lambda timeout=0.6: None)
    monkeypatch.setattr(
        hardware, "probe",
        lambda refresh=False, with_gpu=True: hardware.HardwareProfile(
            ram_gb=16.0, chip="Apple M4", is_apple_silicon=True,
            disk_free_gb=200.0, unified_memory=True))
    p = ai.AIInterpretDialog(image_getter=lambda: None,
                             context_getter=lambda: {},
                             view_name_getter=lambda: "x")
    yield p
    p.close()
    p.deleteLater()


def test_ai_missing_engine_message_requests_components_page(ai_panel, monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "exec", lambda self: shown.append(1) or 0)
    got = []
    ai_panel.components_requested.connect(got.append)
    ai_panel._on_failed(comp.MISSING_ENGINE_MSG + ":llama_cpp")
    assert got == ["llama_cpp"]
    assert shown == []                          # 不弹「一键切远程」模态
    assert tr("components.missing.engine") in ai_panel._stream_bubble.text_view.toPlainText()


def test_ai_other_failure_still_uses_old_path(ai_panel, monkeypatch):
    got = []
    ai_panel.components_requested.connect(got.append)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: 0)
    ai_panel._on_failed("RuntimeError: x")
    assert got == []


def test_engine_binary_missing_detection():
    from acouscope.ui.widgets.ai_interpret import _engine_binary_missing
    from acouscope.ai import llama_runtime as lr, ollama_runtime as orr
    assert _engine_binary_missing(types.SimpleNamespace(last_error=lr._ERR_NO_BINARY))
    assert _engine_binary_missing(types.SimpleNamespace(last_error=orr._ERR_NO_BINARY))
    assert not _engine_binary_missing(types.SimpleNamespace(last_error=lr._ERR_NOT_READY))
    assert not _engine_binary_missing(types.SimpleNamespace())          # 桩无属性
    assert not _engine_binary_missing(types.SimpleNamespace(last_error=None))


def _fake_rt(last_error):
    return types.SimpleNamespace(state="stopped", last_error=last_error,
                                 start=lambda *a, **k: False)


@pytest.mark.parametrize("route", ["ollama", "llama_cpp"])
def test_worker_emits_sentinel_only_when_binary_missing(
        ai_panel, monkeypatch, route):
    """worker 启动失败：缺二进制 → 哨兵；其余原因 → 既有文案（不变）。"""
    from acouscope.ai import llama_models, llama_runtime as lr, ollama_runtime as orr
    from acouscope.ui.widgets import ai_interpret as ai
    mod = lr if route == "llama_cpp" else orr
    if route == "llama_cpp":
        info = llama_models.list_models()[0]
        monkeypatch.setattr(llama_models, "is_model_ready", lambda mid: True)
    for last, expect_sentinel in ((mod._ERR_NO_BINARY, True),
                                  (mod._ERR_NOT_READY, False)):
        monkeypatch.setattr(mod, "get_runtime", lambda l=last: _fake_rt(l))
        monkeypatch.setattr(ai._InterpretWorker, "start", lambda self: None)
        ai_panel.input_edit.setPlainText("问题")
        ai_panel._on_run()
        worker = ai_panel._worker
        worker.ensure_runtime = True
        worker.runtime_kind = route
        if route == "llama_cpp":
            worker.llama_model_id = info.model_id
        out = []
        worker.failed.connect(out.append)
        worker.run()
        assert len(out) == 1
        assert out[0].startswith(comp.MISSING_ENGINE_MSG) is expect_sentinel
        if expect_sentinel:
            assert out[0].endswith(":" + route)
        ai_panel._busy(False)
