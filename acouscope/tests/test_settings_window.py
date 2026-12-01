# SPDX-License-Identifier: GPL-3.0-only
"""「设置」作为独立顶层窗口：打开 / 复用 / 关闭 / 回滚语义（离屏，真实主窗）。"""
import numpy as np
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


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
    t = np.arange(8000) / 8000
    c.load_from_array(0.5 * np.sin(2 * np.pi * 220 * t), 8000)
    w = MainWindow(c)
    w.resize(1200, 800)
    w.show()
    qapp.processEvents()
    yield w
    w.close()


def test_opens_as_wide_toplevel_with_two_column_nav(win, qapp):
    win._activate_settings_tab()
    qapp.processEvents()
    p = win._settings_panel
    assert p.isWindow() and p.isVisible()
    assert p.windowTitle()
    assert (p.width(), p.height()) == win._SETTINGS_WINDOW_SIZE
    assert (p.minimumWidth(), p.minimumHeight()) == win._SETTINGS_WINDOW_MIN
    assert not p.nav.isHidden() and p.nav_combo.isHidden()     # 宽 → 双栏导航
    p.close()


def test_sidebar_is_untouched(win, qapp):
    collapsed = win.left_panel.is_collapsed()
    idx = win.left_content.currentIndex()
    win._activate_settings_tab()
    qapp.processEvents()
    assert win.left_panel.is_collapsed() is collapsed
    assert win.left_content.currentIndex() == idx
    assert win.left_panel.maximumWidth() <= 420          # 侧栏宽度上限不放宽
    win._settings_panel.close()


def test_reopen_reuses_instance_and_keeps_state(win, qapp):
    win._activate_settings_tab()
    p = win._settings_panel
    p.switch_to_tab("export")
    p.close()
    assert not p.isVisible()
    win._activate_settings_tab()
    assert win._settings_panel is p and p.isVisible()
    assert p.stack.currentIndex() == 5
    p.close()


def test_other_entry_points_jump_to_a_page(win, qapp):
    win.open_components_page("ffmpeg")
    qapp.processEvents()
    p = win._settings_panel
    assert p.isVisible() and p.stack.currentIndex() == 6
    p.close()


def test_close_without_apply_rolls_back_every_time(win, qapp):
    """未应用就关闭 → cancelled（主题预览回滚）；重开后再次未应用关闭仍回滚；
    应用后关闭不回滚。"""
    win._activate_settings_tab()
    p = win._settings_panel
    got = []
    p.cancelled.connect(lambda: got.append("cancel"))
    p.close()
    assert got == ["cancel"]
    win._activate_settings_tab()          # 重开：应用标志清零
    p.close()
    assert got == ["cancel", "cancel"]
    win._activate_settings_tab()
    p._on_apply_clicked()
    p.close()
    assert got == ["cancel", "cancel"]    # 已应用：不回滚


def test_closing_main_window_closes_settings(win, qapp):
    win._activate_settings_tab()
    p = win._settings_panel
    assert p.isVisible()
    win.close()
    assert not p.isVisible()
