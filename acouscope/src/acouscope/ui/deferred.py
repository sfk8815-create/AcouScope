# SPDX-License-Identifier: GPL-3.0-only
"""随主人销毁的延时回调（替代 ``QTimer.singleShot(ms, self.method)``）。

为什么：``QTimer.singleShot(ms, 可调用对象)`` 建的是一个**没有主人**的内部计时器。
主人控件被关闭 / 回收后，计时器仍会到点触发；触发时访问已释放的对象 → 段错误
（实测：整套测试一次跑时，前面测试里 MainWindow 启动排的延时回调，在后面测试的
``processEvents`` 里触发，崩在 ``PyQtSlot::call``，EXC_BAD_ACCESS）。

做法（Qt 惯用的安全形）：
* 每次调用建一个 ``_Deferred`` 小对象，Qt 父对象 = 主人；
* 计时器挂在 ``_Deferred`` 下，``timeout`` 连到它**自己的方法**（QObject 子类的
  绑定方法：接收者销毁时 Qt 自动断开，不会再派发）；
* 主人销毁 → ``_Deferred`` 与计时器随之销毁 → 回调永不触发；
* 不把 Python 闭包直接挂到计时器信号上（闭包随 GC 失效后 C++ 仍会派发，
  正是上面那种段错误的来源）。
"""
from __future__ import annotations

from typing import Callable

from PyQt6 import sip
from PyQt6.QtCore import QObject, QTimer, pyqtSlot


class _Deferred(QObject):
    def __init__(self, owner: QObject, msec: int, fn: Callable[[], object]):
        super().__init__(owner)
        self._owner = owner
        self._fn = fn
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fire)
        self._timer.start(max(0, int(msec)))

    @pyqtSlot()
    def _fire(self) -> None:
        fn, self._fn = self._fn, None
        pending = getattr(self._owner, "_acouscope_call_later", None)
        if pending is not None:
            pending.discard(self)
        self.deleteLater()
        if fn is None or sip.isdeleted(self._owner):
            return
        fn()

    def cancel(self) -> None:
        self._timer.stop()
        self._fn = None


def call_later(owner: QObject, msec: int, fn: Callable[[], object]) -> _Deferred:
    """``msec`` 毫秒后在主线程调用 ``fn()``；``owner`` 被销毁则不再调用。"""
    d = _Deferred(owner, msec, fn)
    # Python 包装要有强引用（挂在主人身上，触发后移除），防止被 GC 提前回收
    owner.__dict__.setdefault("_acouscope_call_later", set()).add(d)
    return d
