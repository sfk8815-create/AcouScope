# SPDX-License-Identifier: GPL-3.0-only
"""快捷键页：用户可见文案全部走 tr()，随界面语言变化（离屏）。"""
import re
import sys
import types
from pathlib import Path

sys.path.insert(0, "src")
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication, QTableWidgetItem  # noqa: E402

from acouscope.i18n import get_language, set_language, tr  # noqa: E402
from acouscope.ui.widgets import settings_dialog as sd  # noqa: E402

_SRC = Path(__file__).resolve().parents[1] / "src/acouscope/ui/widgets/settings_dialog.py"
_CJK = re.compile(r"[\u4e00-\u9fff]")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def lang():
    prev = get_language()
    yield set_language
    set_language(prev)


@pytest.fixture
def toasts(monkeypatch):
    got = []
    monkeypatch.setattr(sd, "show_toast",
                        lambda parent, msg, level="info", **k: got.append((msg, level)))
    return got


def _page_source() -> str:
    s = _SRC.read_text(encoding="utf-8")
    a = s.index("    def _build_shortcuts_tab")
    b = s.index("    def language(self)")
    return s[a:b]


def test_no_cjk_literals_left_in_shortcuts_code():
    """快捷键页代码里不得再有含中文的字符串字面量（注释与三引号文档串不算）。"""
    import io
    import tokenize
    bad = []
    for tok in tokenize.generate_tokens(io.StringIO(_page_source()).readline):
        if tok.type == tokenize.STRING and _CJK.search(tok.string) \
                and not tok.string.lstrip("rbfRBF").startswith(('"""', "'''")):
            bad.append(tok.string)
    assert bad == [], bad


@pytest.mark.parametrize("code", ["en_US", "zh_CN", "zh_TW", "ko_KR", "ja_JP"])
def test_headers_and_reset_button_follow_language(app, lang, code):
    lang(code)
    d = sd.SettingsDialog(language=code)
    try:
        heads = [d.shortcut_table.horizontalHeaderItem(i).text() for i in range(2)]
        assert heads == [tr("settings.shortcut.col_action"),
                         tr("settings.shortcut.col_key")]
        assert d.btn_reset_shortcut.text() == tr("settings.shortcut.reset")
    finally:
        d.close()
        d.deleteLater()


def test_the_seven_new_keys_exist_in_every_language():
    from acouscope.i18n import _STRINGS
    keys = ["reset", "col_action", "col_key", "invalid", "updated",
            "cannot_change", "reset_done"]
    for k in keys:
        entry = _STRINGS[f"settings.shortcut.{k}"]
        assert set(entry) >= {"en_US", "zh_CN", "zh_TW", "ko_KR", "ja_JP"}, k
        assert all(v.strip() for v in entry.values()), k
    for k in ("invalid", "updated"):                   # 占位符各语言都保留
        assert all("{key}" in v for v in _STRINGS[f"settings.shortcut.{k}"].values())


def _row(d, key="Ctrl+K"):
    t = d.shortcut_table
    t.setRowCount(1)
    label = QTableWidgetItem("x")
    label.setData(0x100, "act")
    t.setItem(0, 0, label)
    item = QTableWidgetItem(key)
    item.setData(0x100, "act")
    t.setItem(0, 1, item)
    return item


def test_toasts_use_translations(app, lang, toasts, monkeypatch):
    lang("en_US")
    d = sd.SettingsDialog()
    try:
        d.shortcut_table.blockSignals(True)
        item = _row(d)
        d.shortcut_table.blockSignals(False)

        class Mgr:
            ok = True

            def set_key(self, a, k):
                return self.ok

            def reset_key(self, a):
                return True

            def all_entries(self):
                return [types.SimpleNamespace(action_id="act", current_key="Ctrl+K")]
        mgr = Mgr()
        from acouscope.ui import shortcuts
        monkeypatch.setattr(shortcuts.ShortcutManager, "instance",
                            staticmethod(lambda: mgr))

        item.setText("Ctrl+J")                               # 成功
        assert toasts[-1] == (tr("settings.shortcut.updated").format(key="Ctrl+J"),
                              "success")
        mgr.ok = False
        item.setText("Ctrl+L")                                # 被拒
        assert toasts[-1] == (tr("settings.shortcut.cannot_change"), "warning")
        d.shortcut_table.setCurrentCell(0, 1)
        d._reset_selected_shortcut()                          # 恢复默认
        assert toasts[-1] == (tr("settings.shortcut.reset_done"), "success")
    finally:
        d.close()
        d.deleteLater()


def test_invalid_key_toast_names_the_key_in_the_current_language(
        app, lang, toasts, monkeypatch):
    d = sd.SettingsDialog()
    try:
        monkeypatch.setattr(sd, "QKeySequence",
                            lambda s: types.SimpleNamespace(isEmpty=lambda: True))
        d.shortcut_table.blockSignals(True)
        item = _row(d)
        d.shortcut_table.blockSignals(False)
        for n, code in enumerate(("en_US", "zh_CN")):
            lang(code)
            bad_key = f"???{n}"                  # 文本不同才会触发 itemChanged
            item.setText(bad_key)
            assert toasts[-1] == (
                tr("settings.shortcut.invalid").format(key=bad_key), "warning")
        assert toasts[-1][0] != toasts[-2][0]                 # 两种语言文案不同
    finally:
        d.close()
        d.deleteLater()
