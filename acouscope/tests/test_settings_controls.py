# SPDX-License-Identifier: GPL-3.0-only
"""设置页控件重做：拨动开关 / 设置行 / 分组卡片，以及各页的新结构（离屏）。"""
import sys

sys.path.insert(0, "src")
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtCore import Qt  # noqa: E402
from PyQt6.QtWidgets import (  # noqa: E402
    QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QWidget)

from acouscope.i18n import tr  # noqa: E402
from acouscope.ui import theme  # noqa: E402
from acouscope.ui.widgets.settings_dialog import SettingsDialog, _PageForm  # noqa: E402
from acouscope.ui.widgets.settings_shell import (  # noqa: E402
    SettingRow, SettingsSection, ToggleSwitch, transparent_containers)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def dlg(app):
    d = SettingsDialog()
    yield d
    d.close()
    d.deleteLater()


# ------------------------------------------------------------ ToggleSwitch
def test_toggle_is_a_checkbox_and_behaves_like_one(app):
    t = ToggleSwitch("开关")
    got = []
    t.toggled.connect(got.append)
    assert isinstance(t, QCheckBox) and t.text() == "开关"
    assert t.isChecked() is False
    t.click()
    assert t.isChecked() is True and got == [True]
    t.setChecked(False)
    assert got == [True, False]
    t.deleteLater()


def test_toggle_paints_differently_when_on_and_off_and_when_disabled(app):
    t = ToggleSwitch("x")
    t.resize(t.sizeHint())
    off = t.grab().toImage()
    t.setChecked(True)
    on = t.grab().toImage()
    assert off != on
    t.setEnabled(False)
    assert t.grab().toImage() != on
    t.deleteLater()


def test_toggle_size_hint_grows_with_text_and_is_nonzero(app):
    a, b = ToggleSwitch(""), ToggleSwitch("a much longer label text")
    assert a.sizeHint().width() > 0 and a.sizeHint().height() > 0
    assert b.sizeHint().width() > a.sizeHint().width()
    a.deleteLater()
    b.deleteLater()


def test_toggle_follows_theme(app):
    t = ToggleSwitch("x")
    t.setChecked(True)
    t.resize(t.sizeHint())
    try:
        theme.apply_theme("default")
        light = t.grab().toImage()
        theme.apply_theme("dark")
        dark = t.grab().toImage()
        assert light != dark
    finally:
        theme.apply_theme("default")
        t.deleteLater()


# ------------------------------------------------------------ SettingRow
def test_setting_row_stacks_when_narrow_and_restores(app):
    r = SettingRow("名称", QComboBox(), hint="说明")
    r.resize(700, 60)
    r.show()
    app.processEvents()
    assert not r.stacked() and not r.lbl_hint.isHidden()
    r.resize(300, 90)
    app.processEvents()
    assert r.stacked()
    r.resize(700, 60)
    app.processEvents()
    assert not r.stacked()
    r.close()
    r.deleteLater()


def test_setting_row_without_hint_hides_it_and_wide_gives_input_room(app):
    r = SettingRow("路径", QLineEdit(), wide=True)
    assert r.lbl_hint.isHidden()
    assert r._lay.stretch(1) == 2
    r.deleteLater()


# ------------------------------------------------------------ SettingsSection
def test_section_title_description_and_compact(app):
    s = SettingsSection("标题", "说明")
    assert not s.lbl_title.isHidden() and not s.lbl_desc.isHidden()
    plain = SettingsSection()
    assert plain.lbl_title.isHidden() and plain.lbl_desc.isHidden()
    wide = s.layout().contentsMargins().left()
    assert wide > 0
    s.set_compact(True)
    assert s.layout().contentsMargins().left() == 0
    s.set_compact(False)
    assert s.layout().contentsMargins().left() == wide
    s.add_separator()
    s.add_row(QLabel("x"))
    assert s.body.count() == 2
    s.deleteLater()
    plain.deleteLater()


def test_transparent_containers_marks_only_plain_widgets(app):
    root = QWidget()
    inner = QWidget(root)
    named = QWidget(root)
    named.setObjectName("keep")
    combo = QComboBox(root)
    transparent_containers(root)
    assert inner.objectName() == "settingsPlain"
    assert named.objectName() == "keep"
    assert combo.objectName() == ""          # 输入控件不受影响
    root.deleteLater()


# ------------------------------------------------------------ _PageForm
def test_page_form_maps_old_addrow_calls(app):
    from PyQt6.QtWidgets import QVBoxLayout
    host = QWidget()
    lay = QVBoxLayout(host)
    f = _PageForm(lay)
    f.addRow("左", QComboBox())                       # 无分组时自动开卡
    assert isinstance(f.sec, SettingsSection)
    assert isinstance(f.sec.body.itemAt(0).widget(), SettingRow)
    w = QLabel("整行")
    f.addRow("", w)
    f.addRow(QLabel("单控件"))
    assert f.sec.body.count() == 3
    f.section("新组")
    assert lay.count() == 2 and f.sec.lbl_title.text() == "新组"
    host.deleteLater()


# ------------------------------------------------------------ 各页新结构
def test_every_page_but_components_is_built_from_sections(dlg):
    for i in range(dlg.stack.count()):
        secs = dlg.stack.widget(i).findChildren(SettingsSection)
        if i == 6:                                   # 组件页自带卡片
            continue
        assert secs, f"page{i} 没有分组卡片"


def test_dead_toggles_removed_and_update_toggle_moved_to_about(dlg):
    assert not hasattr(dlg, "chk_show_grid") and not hasattr(dlg, "chk_animations")
    about = dlg.stack.widget(7)
    assert dlg.chk_update_check in about.findChildren(ToggleSwitch)
    ai = dlg.stack.widget(2)
    assert dlg.chk_update_check not in ai.findChildren(ToggleSwitch)


def test_boolean_settings_are_toggle_switches(dlg):
    for name in ("chk_mcp_enabled", "chk_image", "chk_update_check"):
        assert isinstance(getattr(dlg, name), ToggleSwitch), name
    assert dlg.chk_mcp_enabled.objectName() == "mcpEnabled"


def test_ai_source_radios_stay_exclusive_across_cards(dlg):
    radios = [dlg.rbtn_ai_builtin, dlg.rbtn_ai_self, dlg.rbtn_ai_cloud]
    parents = {id(r.parentWidget()) for r in radios}
    assert len(parents) == 3                         # 分处三张卡
    for pick in radios:
        pick.setChecked(True)
        assert sum(r.isChecked() for r in radios) == 1


def test_mcp_rows_keep_names_and_values(app):
    d = SettingsDialog()
    try:
        assert isinstance(d.edit_mcp_roots, QLineEdit)
        assert d.edit_mcp_roots.objectName() == "mcpAllowedRoots"
        assert d.edit_mcp_out.objectName() == "mcpOutDir"
        assert d.btn_mcp_check.objectName() == "mcpCheck"
        assert d.lbl_mcp_status.objectName() == "mcpStatus"
        assert d.edit_mcp_roots.parentWidget() is not None
    finally:
        d.close()
        d.deleteLater()


def test_language_hint_lives_on_the_language_row(dlg):
    rows = dlg.stack.widget(3).findChildren(SettingRow)
    lang = [r for r in rows if r.control is dlg.cmb_language]
    assert lang and lang[0].lbl_hint.text() == tr("settings.lang_hint")


def test_compact_state_follows_narrow_width(app):
    d = SettingsDialog()
    d.resize(300, 700)
    d.show()
    try:
        app.processEvents()
        app.processEvents()
        secs = d.findChildren(SettingsSection)
        assert secs and all(s.layout().contentsMargins().left() == 0 for s in secs)
        d.resize(900, 700)
        app.processEvents()
        app.processEvents()
        assert all(s.layout().contentsMargins().left() > 0 for s in secs)
    finally:
        d.close()
        d.deleteLater()
