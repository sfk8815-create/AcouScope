# SPDX-License-Identifier: GPL-3.0-only
"""call_later：主人销毁后延时回调不再触发（整套测试段错误的根因守卫）。"""
import gc
import re
import time
from pathlib import Path

import pytest

pytest.importorskip("PyQt6")
from PyQt6.QtWidgets import QApplication, QWidget  # noqa: E402

from acouscope.ui.deferred import call_later  # noqa: E402

_SRC = Path(__file__).resolve().parents[1] / "src" / "acouscope"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _spin(app, sec):
    t0 = time.time()
    while time.time() - t0 < sec:
        app.processEvents()
        time.sleep(0.01)


def test_fires_once_when_owner_alive(qapp):
    w = QWidget()
    got = []
    t = call_later(w, 10, lambda: got.append(1))
    _spin(qapp, 0.1)
    assert got == [1]
    w.deleteLater()


def test_never_fires_after_owner_deleted(qapp):
    got = []

    class Owner(QWidget):
        def ping(self):
            got.append(1)

    from PyQt6.QtCore import QEvent
    o = Owner()
    call_later(o, 50, o.ping)
    o.deleteLater()                                   # Qt 侧删除（真实场景：窗口关闭）
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    _spin(qapp, 0.2)
    assert got == []

    # Python 侧回收（真实场景：测试结束后无父窗口的控件被 GC）
    o2 = Owner()
    call_later(o2, 50, o2.ping)
    del o2
    gc.collect()
    _spin(qapp, 0.2)
    assert got == []


def test_no_bound_method_singleshot_left_in_ui():
    """UI 代码里不得再出现 QTimer.singleShot(ms, self.xxx) / lambda 捕获 self 的写法。"""
    bad = []
    for f in (_SRC / "ui").rglob("*.py"):
        if f.name == "deferred.py":                    # 说明文档里引用了旧写法
            continue
        text = f.read_text(encoding="utf-8")
        for m in re.finditer(r"QTimer\.singleShot\(\s*[^,]+,\s*(self\.|lambda[^:]*:\s*self\.)", text):
            bad.append(f"{f.relative_to(_SRC)}:{text[:m.start()].count(chr(10)) + 1}")
    assert bad == [], bad
