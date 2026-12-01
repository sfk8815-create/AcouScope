# SPDX-License-Identifier: GPL-3.0-only
"""2026-11-27 实机巡检两轮问题的修复守卫（docs/PLAN_gui_audit_20261127.md）。

F1 音高完成后状态栏收尾 · F1b 音高视图接上时间交互 · F2 末尾点播放从头播
F3 时间类视图与波形绘图区左右对齐 · F4 波形工具行按钮不被拉长 · F5 符号按钮可读名
F6 时间轴标签不过密 · G1 房间模态对数横轴 · G2 设计器预览不显示临时文件名
G3 设计器文案去内部编号 · G4 批处理文件区与按钮状态 · G5/G6 录音设置页窄栏与无设备
G7 提示条过窄不画残片 · G8 传输条时间读数不被裁 · G9 项目对话框多语言 · G10 检查器跟随全铺页
"""
import sys
import time
from pathlib import Path

import numpy as np
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from acouscope.i18n import _STRINGS, tr  # noqa: E402

_SRC = Path(__file__).resolve().parents[1] / "src" / "acouscope"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _spin(app, sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        app.processEvents()
        time.sleep(0.01)


@pytest.fixture
def win(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    import acouscope.ui.widgets.panels.workspace as ws
    import acouscope.utils.config as cfg
    monkeypatch.setattr(cfg, "get_data_dir", lambda: tmp_path)
    monkeypatch.setattr(ws, "get_data_dir", lambda: tmp_path)
    from acouscope.app.controller import AppController
    from acouscope.ui.main_window import MainWindow
    c = AppController()
    sr = 8000
    t = np.arange(int(sr * 4.0)) / sr
    c.load_from_array((0.4 * np.sin(2 * np.pi * 220 * t)).astype(np.float32), sr)
    w = MainWindow(c)
    w.resize(1400, 900)
    w.show()
    _spin(qapp, 0.3)
    w._sync_after_open(c.audio_info)
    _spin(qapp, 0.3)
    yield w
    w.close()


# ---------------------------------------------------------------- F1 / F1b
def test_pitch_status_finishes_and_time_signals_linked(win, qapp, monkeypatch):
    times = np.linspace(0, 4, 50)
    f0 = np.full(50, 220.0)
    f0[:10] = np.nan
    linked = []
    orig = win._link_time_view_signals
    monkeypatch.setattr(win, "_link_time_view_signals",
                        lambda w: (linked.append(w), orig(w)))
    win.lbl_status.setText(tr("main_window.status.pitch_detecting"))
    win._build_pitch_widget((times, f0, None))
    text = win.lbl_status.text()
    assert text == tr("main_window.status.pitch_done").format(frames=50, voiced=40)
    assert linked and linked[0] is win._pitch_widget


def test_pitch_strings_have_five_languages():
    for k in ("main_window.status.pitch_detecting", "main_window.status.pitch_failed",
              "main_window.status.pitch_done"):
        assert set(_STRINGS[k]) >= {"en_US", "zh_CN", "zh_TW", "ko_KR", "ja_JP"}
    src = (_SRC / "ui" / "main_window.py").read_text(encoding="utf-8")
    assert '"检测音高..."' not in src


# ---------------------------------------------------------------- F2
def test_play_from_end_restarts_at_zero(monkeypatch):
    from acouscope.audio.player import AudioPlayer
    p = AudioPlayer()
    p._data = np.zeros(1000, dtype=np.float32)
    p._sample_rate = 1000
    monkeypatch.setattr(p, "_init_backend", lambda: True)
    started = []
    monkeypatch.setattr("threading.Thread.start", lambda self: started.append(1))
    p._position = 999
    p.play()
    assert p._position == 0 and started
    p2 = AudioPlayer()
    p2._data = np.zeros(1000, dtype=np.float32)
    p2._sample_rate = 1000
    monkeypatch.setattr(p2, "_init_backend", lambda: True)
    p2._position = 400
    p2.play()
    assert p2._position == 400                       # 中途位置不动


# ---------------------------------------------------------------- F3
def test_time_views_align_with_waveform(win, qapp):
    from acouscope.ui import time_align
    times = np.linspace(0, 4, 80)
    win._build_pitch_widget((times, np.full(80, 220.0), None))
    _spin(qapp, 0.6)
    wpw = win.waveform_widget.plot_widget
    a = time_align.vb_span(wpw, win)
    b = time_align.vb_span(win._pitch_widget.plot_widget, win)
    assert a and b
    assert abs(a[0] - b[0]) <= 2 and abs(a[1] - b[1]) <= 2, (a, b)
    lo_w, hi_w = wpw.getPlotItem().getViewBox().viewRange()[0]
    lo_p, hi_p = win._pitch_widget.plot_widget.getPlotItem().getViewBox().viewRange()[0]
    assert abs(lo_w - lo_p) < 1e-6 and abs(hi_w - hi_p) < 1e-6
    # 改窗口宽后仍对齐
    win.resize(1100, 900)
    _spin(qapp, 0.6)
    a = time_align.vb_span(wpw, win)
    b = time_align.vb_span(win._pitch_widget.plot_widget, win)
    assert abs(a[0] - b[0]) <= 2 and abs(a[1] - b[1]) <= 2, (a, b)


def test_align_never_shrinks_below_base_margins(qapp):
    import pyqtgraph as pg
    from acouscope.ui import time_align
    host = pg.QtWidgets.QWidget()
    ref = pg.PlotWidget(host)
    tgt = pg.PlotWidget(host)
    ref.setGeometry(0, 0, 400, 200)
    tgt.setGeometry(0, 200, 400, 200)
    host.resize(400, 400)
    host.show()
    _spin(qapp, 0.2)
    base = tgt.getPlotItem().layout.getContentsMargins()
    for _ in range(3):
        time_align.align_to(ref, tgt, host)
        _spin(qapp, 0.05)
    m = tgt.getPlotItem().layout.getContentsMargins()
    assert m[0] >= base[0] and m[2] >= base[2]
    time_align.reset(tgt)
    assert tgt.getPlotItem().layout.getContentsMargins() == base
    host.close()


# ---------------------------------------------------------------- F4 / F5
def test_waveform_tool_buttons_not_stretched(win, qapp):
    win.resize(2400, 900)
    _spin(qapp, 0.3)
    ww = win.waveform_widget
    for b in (ww.btn_scrub, ww.btn_normalize, ww.btn_trim_silence):
        assert b.width() <= b.sizeHint().width() + 24, (b.text(), b.width())


def test_symbol_buttons_have_readable_names(win):
    tb = win.transport_bar
    for b in (tb.btn_skip_start, tb.btn_play, tb.btn_stop, tb.btn_skip_end,
              tb.btn_record, tb.btn_loop):
        assert b.accessibleName() and b.accessibleName() != b.text()
    tb.set_play_button_state(True)
    assert tb.btn_play.accessibleName() == tr("transport.tip_pause")
    tb.set_play_button_state(False)
    assert tb.btn_play.accessibleName() == tr("transport.tip_play")
    ww = win.waveform_widget
    for b in (ww.btn_zoom_in, ww.btn_zoom_out, ww.btn_zoom_fit):
        assert b.accessibleName() == b.toolTip()
    assert ww.btn_normalize.text() == tr("waveform.btn_normalize")


# ---------------------------------------------------------------- F6
def test_time_axis_labels_are_not_crowded(qapp):
    from PyQt6.QtGui import QFontMetrics, QFont
    from acouscope.ui.widgets.axis_fit import best_tickset
    from acouscope.ui.widgets.time_axis import TIME_AXIS_GAP_PX, format_seconds
    fm = QFontMetrics(QFont())
    ts = best_tickset(0.0, 8.0, 2300.0, fm, format_seconds, gap_px=TIME_AXIS_GAP_PX)
    majors = list(ts.majors)
    assert 2 <= len(majors) <= 40
    step_px = (majors[1] - majors[0]) * 2300.0 / 8.0
    assert step_px >= 40


# ---------------------------------------------------------------- G1
def test_room_modes_log_axis_is_sane(qapp):
    from acouscope.ui.widgets.room_modes import RoomModesWidget
    w = RoomModesWidget()
    try:
        w.resize(900, 600)
        w.show()
        if hasattr(w, "_on_calculate"):
            w._on_calculate()
        else:
            [b for b in w.findChildren(pg_button()) if b.text() == "计算模态"][0].click()
        _spin(qapp, 0.3)
        vb = w.plot_widget.getPlotItem().getViewBox()
        vb.autoRange()
        lo, hi = vb.viewRange()[0]
        assert np.log10(10) <= lo and hi <= np.log10(1000), (lo, hi)
        xs, _ys = w.scatter_axial.getData()
        assert len(xs) and np.log10(20) <= min(xs) and max(xs) <= np.log10(400)
    finally:
        w.close()


def pg_button():
    from PyQt6.QtWidgets import QPushButton
    return QPushButton


# ---------------------------------------------------------------- G2 / G3
def test_designer_preview_title_not_temp_filename(win, monkeypatch, tmp_path):
    seen = {}

    class Exp:
        ink = {}

        def export_waveform(self, t, d, path, fmt="png", dpi=72, title=None):
            seen["title"] = title
            return path

    monkeypatch.setattr(win, "_current_chart_designer_params", lambda: {})
    win.analysis_tab_bar.setCurrentIndex(0)
    win._export_current_view(Exp(), 0, tmp_path / "acouscope_chart_designer_preview.png",
                             "png", dpi=72, preview=True)
    assert "preview" not in (seen["title"] or "")
    win._export_current_view(Exp(), 0, tmp_path / "my_figure.png", "png", dpi=72)
    assert seen["title"] == "my_figure"              # 正式导出口径不变


def test_designer_gate_label_has_no_internal_code():
    for lang, text in _STRINGS["chart_designer.at01_gate"].items():
        assert "AT-01" not in text, (lang, text)


# ---------------------------------------------------------------- G4
def test_batch_file_area_and_buttons(qapp, tmp_path):
    from acouscope.ui.widgets.batch_workspace import BatchWorkspace
    ws = BatchWorkspace()
    ws.resize(1200, 800)
    ws.show()
    try:
        _spin(qapp, 0.2)
        assert not ws.btn_check_all.isEnabled() and not ws.btn_remove.isEnabled()
        if ws.nav_list.count():
            assert ws.nav_list.height() <= ws.nav_list.maximumHeight() < 400
        f = tmp_path / "a.wav"
        f.write_bytes(b"x")
        ws.add_paths([str(f)])
        _spin(qapp, 0.1)
        assert ws.btn_check_all.isEnabled() and not ws.btn_remove.isEnabled()
        assert ws.file_list.height() >= 120
        ws.file_list.setCurrentRow(0)
        assert ws.btn_remove.isEnabled()
        ws.remove_selected()
        assert not ws.btn_check_all.isEnabled()
    finally:
        ws.close()


def test_batch_toggle_prefills_current_audio(win, qapp, tmp_path, monkeypatch):
    f = tmp_path / "now.wav"
    f.write_bytes(b"x")
    monkeypatch.setattr(type(win.controller), "current_file",
                        property(lambda self: f))
    win.batch_workspace.set_files([])
    win._on_workspace_toggle("batch")
    assert win.central_stack.currentIndex() == 1
    assert win.batch_workspace.included_paths() == [str(f.resolve())]
    win._on_workspace_toggle("batch")
    win._on_workspace_toggle("batch")                # 再进：不重复加
    assert len(win.batch_workspace.included_paths()) == 1
    win._set_workspace_page(0)


# ---------------------------------------------------------------- G5 / G6
def test_record_settings_fits_narrow_and_handles_no_input(qapp, monkeypatch):
    from acouscope.ui.widgets import record_settings_dialog as rsd
    monkeypatch.setattr(rsd.RecordSettingsDialog, "has_input_device",
                        staticmethod(lambda: False))
    d = rsd.RecordSettingsDialog()
    try:
        assert d.minimumWidth() == 0
        d.resize(300, 600)
        d.show()
        _spin(qapp, 0.1)
        assert not d.btn_start.isEnabled() and d.lbl_no_input.isVisible()
        assert d.btn_cancel.geometry().right() <= d.width()
        assert d.btn_start.text() == tr("record_settings.btn_start")
        monkeypatch.setattr(rsd.RecordSettingsDialog, "has_input_device",
                            staticmethod(lambda: True))
        d.refresh_input_availability()
        assert d.btn_start.isEnabled() and not d.lbl_no_input.isVisible()
    finally:
        d.close()


# ---------------------------------------------------------------- G7 / G8
def test_tip_bar_skips_drawing_when_too_narrow(qapp):
    from acouscope.ui.widgets.tip_bar import TipBar, _MIN_USEFUL_W
    t = TipBar()
    t.show_text("提示", "项目：Cmd+N 新建")
    t.resize(_MIN_USEFUL_W - 20, 28)
    t.show()
    _spin(qapp, 0.1)
    assert t.too_narrow()
    t.repaint()
    assert t.btn_close.isHidden()
    t.resize(_MIN_USEFUL_W + 200, 28)
    _spin(qapp, 0.1)
    assert not t.too_narrow()
    t.close()


@pytest.mark.parametrize("width", [640, 700, 750])
def test_transport_clock_never_clipped(qapp, width):
    from acouscope.ui.widgets.transport_bar import TransportBar
    b = TransportBar()
    b.set_time_label(0.0, 8.0)
    b.resize(width, 30)
    b.show()
    _spin(qapp, 0.1)
    lbl = b.lbl_current_time
    assert lbl.text().count("/") == 1                 # 两个读数都在
    if not lbl.text_fits():                           # 放不下 → 缩字号画（不裁）
        img = lbl.grab().toImage()
        assert img.width() == lbl.width()
    b.close()


# ---------------------------------------------------------------- G9 / G10
def test_project_dialog_strings_translated():
    src = (_SRC / "ui" / "main_window.py").read_text(encoding="utf-8")
    for bad in ('"打开项目"', '"项目另存为"', '"AcouScope 项目 (*.acouproj)"',
                "无法打开项目:", "无法保存项目:"):
        assert bad not in src, bad
    for k in ("project.dlg_open", "project.dlg_save_as", "project.filter",
              "project.audio_missing", "project.open_failed", "project.save_failed"):
        assert set(_STRINGS[k]) >= {"en_US", "zh_CN", "zh_TW", "ko_KR", "ja_JP"}


def test_inspector_view_name_follows_full_pages(win, monkeypatch):
    names = []
    monkeypatch.setattr(win.inspector_panel, "set_view_name", names.append)
    win._set_workspace_page(2)
    assert names[-1] == tr("toolbar.room_modal")
    win._set_workspace_page(1)
    assert names[-1] == tr("action.batch").rstrip("….").strip()
    win._set_workspace_page(0)
    assert names[-1] == win._current_view_name()


# ================================================================ 第三轮（3D / 多轨 / AI）
@pytest.mark.parametrize("width", [700, 820, 900])
def test_transport_combos_not_squeezed_by_clock(qapp, width):
    """时间读数不得把采样率 / 速率下拉挤到条目放不下（实机：「44k」被裁成「4」）。"""
    from acouscope.ui.widgets.transport_bar import TransportBar
    b = TransportBar()
    b.set_time_label(0.0, 8.0)
    b.resize(width, 30)
    b.show()
    _spin(qapp, 0.1)
    for cmb in (b.cmb_record_rate, b.cmb_speed):
        if cmb.isVisible():
            assert cmb.width() >= cmb.minimumWidth(), (width, cmb.width())
    lbl = b.lbl_current_time
    assert lbl.text().count("/") == 1
    assert lbl.toolTip()                               # 完整读数在提示里
    b.close()


def test_3d_status_follows_mode(win, qapp):
    win.analysis_tab_bar.setCurrentIndex(6)
    _spin(qapp, 4)
    w3 = win._spectrogram3d_widget
    for i in range(w3.cmb_mode.count()):
        w3.cmb_mode.setCurrentIndex(i)
        _spin(qapp, 0.3)
        assert w3.cmb_mode.currentText() in win.lbl_status.text()
    assert w3.btn_pointer.text() == tr("spectrogram3d.btn_pointer")


def test_multitrack_compare_toolbar_pinned_top(qapp):
    from acouscope.ui.widgets.multitrack.compare_present import ComparePresentWidget
    c = ComparePresentWidget()
    c.resize(900, 420)
    c.show()
    _spin(qapp, 0.1)
    assert c.btn_analyze.geometry().top() < 60      # 钉在顶部，不再居中
    assert c._plot_rect().height() > 300
    c.close()


def test_multitrack_analysis_done_repaints_lanes():
    src = (_SRC / "ui" / "main_window.py").read_text(encoding="utf-8")
    i = src.index("self.multitrack_panel.refresh_presentation()\n            # 逐轨分析")
    assert "self.multitrack_panel.view.update()" in src[i:i + 400]


def test_multitrack_mode_labels_analysis_scope(win, qapp, tmp_path):
    import soundfile as sf
    f = tmp_path / "t.wav"
    sf.write(str(f), np.zeros(4000, dtype="float32"), 8000)
    win.file_browser.selected_paths = lambda: [str(f), str(f)]
    win._on_multitrack_toggled(True)
    _spin(qapp, 0.5)
    assert win.analysis_panel_header.title() == tr("multitrack.analysis_scope_main")
    win._on_multitrack_toggled(False)
    assert win.analysis_panel_header.title() == tr("toolbar.analysis")


def test_toast_timer_uses_own_slot_not_lambda():
    src = (_SRC / "ui" / "widgets" / "toast.py").read_text(encoding="utf-8")
    assert "timeout.connect(lambda" not in src
    assert "timer.timeout.connect(toast._on_auto_close)" in src


def test_main_window_close_stops_its_timers(win, qapp):
    from PyQt6.QtCore import QTimer
    win.close()
    assert not any(t.isActive() for t in win.findChildren(QTimer))
