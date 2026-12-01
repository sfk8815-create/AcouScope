# SPDX-License-Identifier: GPL-3.0-only
"""设置外壳：分组导航 / 搜索 / 页头 / 卡片 / 关于页（离屏）。"""
import sys

sys.path.insert(0, "src")
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication, QLabel  # noqa: E402

from acouscope.i18n import tr  # noqa: E402
from acouscope.ui import theme  # noqa: E402
from acouscope.ui.widgets.settings_shell import (  # noqa: E402
    PageHeader, SettingsNav, make_card)


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def nav(app):
    n = SettingsNav()
    n.add_group("G1")
    n.add_page(0, "General")
    n.add_page(1, "Audio")
    n.add_group("G2")
    n.add_page(2, "AI")
    n.set_search_index({0: "language pitch a4", 1: "microphone device",
                        2: "model remote cloud"})
    yield n
    n.deleteLater()


def test_pages_exclude_group_titles(nav):
    assert nav.count() == 3
    assert nav.pages() == [0, 1, 2]
    assert nav.group_titles() == ["G1", "G2"]
    assert nav.page_text(2) == "AI" and nav.page_text(9) == ""


def test_selecting_emits_page_index_not_row(nav):
    got = []
    nav.pageChanged.connect(got.append)
    nav.set_current_page(2)           # 行号 4（含两个分组标题），页序 2
    assert got == [2] and nav.current_page() == 2
    nav.set_current_page(2)           # 重复设置不再发信号
    assert got == [2]


def test_group_rows_are_not_selectable(nav):
    from PyQt6.QtCore import Qt
    for r in (0, 3):                  # 两个分组标题行
        assert nav.list.item(r).flags() == Qt.ItemFlag.NoItemFlags
    got = []
    nav.pageChanged.connect(got.append)
    nav.list.setCurrentRow(0)         # 强行置到标题行也不发页切换
    assert got == []


def test_search_filters_pages_and_hides_empty_groups(nav):
    nav.apply_filter("cloud")
    assert nav.visible_pages() == [2]
    hidden_groups = [nav.list.item(r).isHidden() for r in range(nav.list.count())
                     if nav.list.item(r).data(0x100) is None]
    assert hidden_groups == [True, False]        # G1 无命中 → 隐藏
    nav.apply_filter("")
    assert nav.visible_pages() == [0, 1, 2]
    assert not any(nav.list.item(r).isHidden() for r in range(nav.list.count()))


def test_search_is_case_insensitive_and_all_tokens_must_match(nav):
    nav.apply_filter("MICRO device")
    assert nav.visible_pages() == [1]
    nav.apply_filter("micro cloud")
    assert nav.visible_pages() == []
    nav.apply_filter("audio")                    # 命中标题
    assert nav.visible_pages() == [1]


def test_current_page_moves_when_filtered_out(nav):
    nav.set_current_page(0)
    nav.apply_filter("cloud")
    assert nav.current_page() == 2


def test_page_header_and_card(app):
    h = PageHeader("T", "S")
    assert h.lbl_title.text() == "T" and h.lbl_subtitle.text() == "S"
    assert not h.lbl_subtitle.isHidden() or not h.isVisible()
    h2 = PageHeader("T")
    assert h2.lbl_subtitle.isHidden()
    inner = QLabel("x")
    card = make_card(inner)
    assert card.objectName() == "settingsCard" and inner.parent() is card


def test_tokens_follow_theme_switch(app):
    n = SettingsNav()
    try:
        theme.apply_theme("default")
        light = n.styleSheet()
        theme.apply_theme("dark")
        dark = n.styleSheet()
        assert light and dark and light != dark
    finally:
        theme.apply_theme("default")
        n.deleteLater()


def test_dialog_search_covers_page_text(app):
    from acouscope.ui.widgets.settings_dialog import SettingsDialog
    d = SettingsDialog()
    try:
        d.nav.search.setText("ffmpeg")
        assert 6 in d.nav.visible_pages()        # 组件页含 FFmpeg
        assert 5 not in d.nav.visible_pages()
        d.nav.search.setText("")
        assert d.nav.visible_pages() == [0, 3, 1, 5, 4, 2, 6, 7]
    finally:
        d.close()
        d.deleteLater()


def test_about_page_and_update_signal(app):
    from acouscope import __version_display__
    from acouscope.ui.widgets.settings_dialog import SettingsDialog
    d = SettingsDialog()
    try:
        got = []
        d.check_updates_requested.connect(lambda: got.append(1))
        d.switch_to_tab("about")
        assert d.stack.currentIndex() == 7
        texts = [w.text() for w in d.stack.widget(7).findChildren(QLabel)]
        assert any(__version_display__ in t for t in texts)
        assert "GPL-3.0-only" in texts
        d.btn_check_updates.click()
        assert got == [1]
    finally:
        d.close()
        d.deleteLater()
