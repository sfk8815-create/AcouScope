# SPDX-License-Identifier: GPL-3.0-only
"""设置 › 组件与模型：可选依赖的安装 / 删除页。

后端见 acouscope.system.components（注册表 + 安装器）。本页只做展示与交互：
* 每个组件一张卡片：名称、用途、大小、状态、生效路径、按钮、进度条；
* 同一时刻只允许一个安装任务（其余按钮置灰），后台线程执行，界面不卡；
* 关闭 / 销毁前取消任务并等待收尾（防 QThread 销毁崩溃）；
* 颜色一律走全局主题 QSS，不写色值 / 像素字面量。
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from acouscope.i18n import tr
from acouscope.system import components as comp

_GROUP_ORDER = ("media", "pitch_model", "engine", "ai_model")

#: 结果码 → i18n 键
_RESULT_KEYS = {
    comp.OK: "components.result.ok",
    comp.CANCELLED: "components.result.cancelled",
    comp.FAILED: "components.result.failed",
    comp.BAD_CHECKSUM: "components.result.bad_checksum",
    comp.NO_SPACE: "components.result.no_space",
    comp.UNSUPPORTED: "components.result.unsupported",
    comp.NO_NETWORK: "components.result.no_network",
}


def format_size(n: int) -> str:
    """字节数 → 人读文本（十进制，与系统访达口径一致）。"""
    if n >= 1_000_000_000:
        return f"{n / 1e9:.1f} GB"
    if n >= 1_000_000:
        return f"{n / 1e6:.0f} MB"
    if n >= 1_000:
        return f"{n / 1e3:.0f} KB"
    return f"{n} B"


class _InstallThread(QThread):
    """后台安装（下载 → 校验 → 落位）；取消靠标志位，.part 保留可续传。"""

    progress = pyqtSignal(float)
    result = pyqtSignal(str, str)     # (cid, 结果码)

    def __init__(self, cid: str, local_file: str | None = None, parent=None):
        super().__init__(parent)
        self._cid = cid
        self._local = local_file
        self._cancel = False

    def cancel(self) -> None:
        self._cancel = True

    def run(self) -> None:  # noqa: D401
        try:
            if self._local:
                code, _ = comp.install_from_file(self._cid, self._local)
            else:
                code, _ = comp.install(
                    self._cid, self.progress.emit, lambda: self._cancel)
        except Exception:
            code = comp.FAILED
        self.result.emit(self._cid, code)


class _Card(QFrame):
    """单个组件卡片。"""

    def __init__(self, c: comp.Component, page: "ComponentsPage"):
        super().__init__()
        self.c = c
        self._page = page
        self.setObjectName("componentCard")
        self.setFrameShape(QFrame.Shape.StyledPanel)

        self.lbl_name = QLabel()
        f = self.lbl_name.font()
        f.setBold(True)
        self.lbl_name.setFont(f)
        self.lbl_size = QLabel()
        self.lbl_desc = QLabel()
        self.lbl_desc.setWordWrap(True)
        self.lbl_status = QLabel()
        self.lbl_path = QLabel()
        self.lbl_path.setWordWrap(True)
        self.lbl_path.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        self.btn_main = QPushButton()
        self.btn_main.clicked.connect(self._on_main)
        self.btn_remove = QPushButton(tr("components.btn.remove"))
        self.btn_remove.clicked.connect(self._on_remove)
        self.btn_file = QPushButton(tr("components.btn.from_file"))
        self.btn_file.clicked.connect(self._on_file)

        head = QHBoxLayout()
        head.addWidget(self.lbl_name)
        head.addStretch(1)
        head.addWidget(self.lbl_size)
        btns = QHBoxLayout()
        btns.addWidget(self.lbl_status, 1)
        btns.addWidget(self.btn_file)
        btns.addWidget(self.btn_remove)
        btns.addWidget(self.btn_main)
        lay = QVBoxLayout(self)
        lay.addLayout(head)
        lay.addWidget(self.lbl_desc)
        lay.addWidget(self.lbl_path)
        lay.addWidget(self.bar)
        lay.addLayout(btns)
        self.refresh()

    # ----------------------------------------------------------- 状态
    def refresh(self) -> None:
        c = self.c
        self.lbl_name.setText(tr(c.name_key))
        self.lbl_desc.setText(tr(c.desc_key))
        self.lbl_size.setText(format_size(c.size_bytes))
        st = comp.status(c.id)
        path = comp.effective_path(c.id)
        self.lbl_status.setText(tr(f"components.status.{st.value}"))
        self.lbl_path.setText(path or "")
        self.lbl_path.setVisible(bool(path))
        busy = self._page.busy
        supported = comp.platform_supported(c)
        if not supported:
            self.lbl_status.setText(tr("components.platform_unsupported"))
        installed_by_us = st is comp.Status.INSTALLED
        running_here = busy == c.id
        self.btn_main.setText(
            tr("components.btn.cancel") if running_here
            else tr("components.btn.reinstall") if installed_by_us
            else tr("components.btn.install"))
        # 已在用（随包 / 系统）时仍允许安装「自己的一份」；不支持的平台一律禁用
        self.btn_main.setEnabled(supported and (running_here or not busy))
        self.btn_remove.setEnabled(installed_by_us and not busy)
        self.btn_remove.setVisible(installed_by_us)
        self.btn_file.setEnabled(supported and not busy and not c.gguf_id)
        self.btn_file.setVisible(not c.gguf_id)
        if not running_here:
            self.bar.setVisible(False)

    def set_progress(self, v: float) -> None:
        self.bar.setVisible(True)
        self.bar.setValue(int(max(0.0, min(1.0, v)) * 1000))

    # ----------------------------------------------------------- 动作
    def _on_main(self) -> None:
        if self._page.busy == self.c.id:
            self._page.cancel_running()
        else:
            self._page.start(self.c.id)

    def _on_remove(self) -> None:
        comp.remove(self.c.id)
        self._page.refresh_all()

    def _on_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, tr("components.btn.from_file"))
        if path:
            self._page.start(self.c.id, local_file=path)


class ComponentsPage(QWidget):
    """「组件与模型」页。"""

    changed = pyqtSignal()    # 任一组件安装 / 删除后发出（供外部刷新状态）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._thread: _InstallThread | None = None
        self._busy: str | None = None
        self._cards: dict[str, _Card] = {}

        self.lbl_title = QLabel(tr("components.title"))
        f = self.lbl_title.font()
        f.setBold(True)
        f.setPointSize(f.pointSize() + 3)
        self.lbl_title.setFont(f)
        self.lbl_sub = QLabel(tr("components.subtitle"))
        self.lbl_sub.setWordWrap(True)
        self.lbl_msg = QLabel()
        self.lbl_msg.setWordWrap(True)
        self.lbl_used = QLabel()
        self.btn_refresh = QPushButton(tr("components.btn.refresh"))
        self.btn_refresh.clicked.connect(self.refresh_all)
        self.btn_open = QPushButton(tr("components.btn.open_folder"))
        self.btn_open.clicked.connect(self._open_folder)

        lay = QVBoxLayout(self)
        # 页头（标题 / 副标题）由设置外壳的 PageHeader 提供；此处只保留控件对象
        self.lbl_title.setVisible(False)
        self.lbl_sub.setVisible(False)
        lay.setContentsMargins(0, 0, 0, 0)
        for g in _GROUP_ORDER:
            members = [c for c in comp.list_components() if c.group == g]
            if not members:
                continue
            gl = QLabel(tr(f"components.group.{g}"))
            gf = gl.font()
            gf.setBold(True)
            gl.setFont(gf)
            lay.addWidget(gl)
            for c in members:
                card = _Card(c, self)
                self._cards[c.id] = card
                lay.addWidget(card)
        foot = QHBoxLayout()
        foot.addWidget(self.lbl_used, 1)
        foot.addWidget(self.btn_open)
        foot.addWidget(self.btn_refresh)
        lay.addWidget(self.lbl_msg)
        lay.addLayout(foot)
        lay.addStretch(1)
        self._update_used()

    # ----------------------------------------------------------- 属性
    @property
    def busy(self) -> str | None:
        return self._busy

    # ----------------------------------------------------------- 任务
    def start(self, cid: str, local_file: str | None = None) -> None:
        if self._busy:
            return
        self._busy = cid
        self.lbl_msg.setText("")
        th = _InstallThread(cid, local_file, self)
        th.progress.connect(self._cards[cid].set_progress)
        th.result.connect(self._on_result)
        self._thread = th
        self.refresh_all()
        if local_file is None:
            self._cards[cid].set_progress(0.0)
        th.start()

    def cancel_running(self) -> None:
        if self._thread is not None:
            self._thread.cancel()

    def _on_result(self, cid: str, code: str) -> None:
        th = self._thread
        if th is not None:
            th.wait(5000)
            th.deleteLater()
        self._thread = None
        self._busy = None
        key = _RESULT_KEYS.get(code, "components.result.failed")
        self.lbl_msg.setText(
            f"{tr(self._cards[cid].c.name_key)}：{tr(key)}")
        self.refresh_all()
        if code == comp.OK:
            self.changed.emit()

    def shutdown(self) -> None:
        """面板关闭 / 销毁前：取消任务并等待线程收尾（.part 保留可续传）。"""
        th = self._thread
        if th is not None and th.isRunning():
            th.cancel()
            th.wait(5000)

    def closeEvent(self, event):  # noqa: N802 (Qt 命名)
        self.shutdown()
        super().closeEvent(event)

    def focus_component(self, cid: str | None) -> None:
        """跳转到某组件：刷新状态、把对应卡片滚进视野并给出一条提示。"""
        self.refresh_all()
        card = self._cards.get(cid or "")
        if card is None:
            return
        area = self.parentWidget()
        while area is not None and not hasattr(area, "ensureWidgetVisible"):
            area = area.parentWidget()
        if area is not None:
            area.ensureWidgetVisible(card)
        self.lbl_msg.setText(
            tr("components.missing.hint").replace(
                "{name}", tr(card.c.name_key)))
        card.btn_main.setFocus()

    # ----------------------------------------------------------- 刷新
    def refresh_all(self) -> None:
        for card in self._cards.values():
            card.refresh()
        self._update_used()

    def _update_used(self) -> None:
        total = sum(comp.installed_bytes(c.id) for c in comp.list_components())
        self.lbl_used.setText(
            tr("components.used").replace("{size}", format_size(total)))

    def _open_folder(self) -> None:
        from acouscope.utils.config import get_data_dir
        d = Path(get_data_dir())
        d.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
