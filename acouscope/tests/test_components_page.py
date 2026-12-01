# SPDX-License-Identifier: GPL-3.0-only
"""设置 › 组件与模型 页（离屏）：渲染、按钮状态、安装 / 取消 / 删除流程。

零外网：安装函数一律打桩；落盘目录改指 tmp_path。
"""
import sys
import time

sys.path.insert(0, "src")
import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication  # noqa: E402

from acouscope.system import components as comp  # noqa: E402
from acouscope.ui.widgets import components_page as cp  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(app, tmp_path, monkeypatch):
    # 状态全部来自受控桩，不读真实机器环境
    state = {c.id: comp.Status.NOT_INSTALLED for c in comp.list_components()}
    monkeypatch.setattr(comp, "status", lambda cid: state[cid])
    monkeypatch.setattr(comp, "effective_path", lambda cid: None)
    monkeypatch.setattr(comp, "installed_bytes", lambda cid: 0)
    monkeypatch.setattr(comp, "platform_supported", lambda c: True)
    p = cp.ComponentsPage()
    p._state = state
    yield p
    p.shutdown()
    p.deleteLater()


def _wait(app, cond, timeout=5.0):
    t0 = time.time()
    while not cond() and time.time() - t0 < timeout:
        app.processEvents()
        time.sleep(0.01)
    assert cond()


def test_one_card_per_component_in_group_order(page):
    assert list(page._cards) == [c.id for c in comp.list_components()]
    for card in page._cards.values():
        assert card.btn_main.text() == cp.tr("components.btn.install")
        assert not card.btn_remove.isVisibleTo(page)


def test_format_size():
    assert cp.format_size(399_114) == "399 KB"
    assert cp.format_size(22_400_365) == "22 MB"
    assert cp.format_size(2_774_658_784) == "2.8 GB"


def test_install_flow_ok(page, app, monkeypatch):
    def fake_install(cid, on_progress=None, is_cancelled=None):
        on_progress(0.5)
        page._state[cid] = comp.Status.INSTALLED
        return (comp.OK, "")
    monkeypatch.setattr(comp, "install", fake_install)
    seen = []
    page.changed.connect(lambda: seen.append(1))
    page.start("swift_f0")
    assert page.busy == "swift_f0"
    # 忙时其他卡片不可点
    assert not page._cards["rmvpe"].btn_main.isEnabled()
    _wait(app, lambda: page.busy is None)
    card = page._cards["swift_f0"]
    assert card.btn_remove.isVisibleTo(page)
    assert card.btn_main.text() == cp.tr("components.btn.reinstall")
    assert page.lbl_msg.text().endswith(cp.tr("components.result.ok"))
    assert seen == [1]
    assert page._cards["rmvpe"].btn_main.isEnabled()


def test_cancel_flow(page, app, monkeypatch):
    def slow(cid, on_progress=None, is_cancelled=None):
        while not is_cancelled():
            time.sleep(0.005)
        return (comp.CANCELLED, "")
    monkeypatch.setattr(comp, "install", slow)
    page.start("rmvpe")
    card = page._cards["rmvpe"]
    assert card.btn_main.text() == cp.tr("components.btn.cancel")
    card.btn_main.click()
    _wait(app, lambda: page.busy is None)
    assert page.lbl_msg.text().endswith(cp.tr("components.result.cancelled"))
    assert not card.bar.isVisibleTo(page)


def test_failure_message(page, app, monkeypatch):
    monkeypatch.setattr(comp, "install",
                        lambda cid, p=None, c=None: (comp.BAD_CHECKSUM, ""))
    page.start("ffmpeg")
    _wait(app, lambda: page.busy is None)
    assert page.lbl_msg.text().endswith(cp.tr("components.result.bad_checksum"))
    assert page._cards["ffmpeg"].btn_remove.isVisibleTo(page) is False


def test_exception_in_worker_is_reported_not_raised(page, app, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("x")
    monkeypatch.setattr(comp, "install", boom)
    page.start("swift_f0")
    _wait(app, lambda: page.busy is None)
    assert page.lbl_msg.text().endswith(cp.tr("components.result.failed"))


def test_only_one_job_at_a_time(page, app, monkeypatch):
    calls = []

    def slow(cid, on_progress=None, is_cancelled=None):
        calls.append(cid)
        while not is_cancelled():
            time.sleep(0.005)
        return (comp.CANCELLED, "")
    monkeypatch.setattr(comp, "install", slow)
    page.start("rmvpe")
    page.start("swift_f0")          # 忙时被忽略
    page.cancel_running()
    _wait(app, lambda: page.busy is None)
    assert calls == ["rmvpe"]


def test_remove_installed(page, monkeypatch):
    removed = []
    monkeypatch.setattr(comp, "remove",
                        lambda cid: removed.append(cid) or True)
    page._state["swift_f0"] = comp.Status.INSTALLED
    page.refresh_all()
    card = page._cards["swift_f0"]
    assert card.btn_remove.isVisibleTo(page)
    card.btn_remove.click()
    assert removed == ["swift_f0"]


def test_bundled_and_external_have_no_remove(page):
    page._state["ffmpeg"] = comp.Status.BUNDLED
    page._state["ollama"] = comp.Status.EXTERNAL
    page.refresh_all()
    assert not page._cards["ffmpeg"].btn_remove.isVisibleTo(page)
    assert not page._cards["ollama"].btn_remove.isVisibleTo(page)


def test_unsupported_platform_disables_install(page, monkeypatch):
    monkeypatch.setattr(comp, "platform_supported",
                        lambda c: not c.macos_arm64_only)
    page.refresh_all()
    assert not page._cards["ollama"].btn_main.isEnabled()
    assert page._cards["rmvpe"].btn_main.isEnabled()


def test_gguf_has_no_from_file_button(page):
    assert not page._cards["qwen25vl_3b"].btn_file.isVisibleTo(page)
    assert page._cards["ffmpeg"].btn_file.isVisibleTo(page)


def test_settings_dialog_hosts_the_page(app):
    from acouscope.ui.widgets.settings_dialog import SettingsDialog
    d = SettingsDialog()
    try:
        titles = [d.nav.page_text(i) for i in range(d.nav.count())]
        assert cp.tr("settings.tab.components") in titles
        assert isinstance(d.components_page, cp.ComponentsPage)
    finally:
        d.close()
        d.deleteLater()
