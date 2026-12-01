# SPDX-License-Identifier: GPL-3.0-only
"""设置外壳构件：分组导航（含搜索）、页头、卡片。

设计见 docs/DESIGN_components_and_settings_redesign.md §六。

* ``SettingsNav``：顶部搜索框 + 分组标题 + 带彩色图块的页条目；
  对外只暴露「页序号」语义（与 QStackedWidget 页序一致），分组标题不占页序。
* ``PageHeader``：大标题 + 副标题。
* ``make_card``：把任意页内容装进圆角卡片。
* 颜色 / 圆角 / 间距 / 字阶一律取主题令牌，经 ``style_when_theme`` 随主题更新；
  不写色值与像素字面量。
"""
from __future__ import annotations

from PyQt6.QtCore import Qt, QSize, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import (
    QFrame,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from acouscope.i18n import tr
from acouscope.ui import theme

_ROLE_PAGE = Qt.ItemDataRole.UserRole          # 页条目：页序号；分组标题：None
_ROLE_TITLE = Qt.ItemDataRole.UserRole + 1     # 页条目：原始标题（不含图标）
_TILE = 22                                     # 图块边长（与 setIconSize 同值）


def _tile_icon(letter: str, tile_index: int) -> QIcon:
    """彩色圆角图块 + 首字：不依赖图标资源，深浅主题都清楚。"""
    c = theme.colors()
    rad = theme.TOKENS["radius"]["md"]
    pm = QPixmap(_TILE, _TILE)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(theme.track_color(tile_index)))
    p.drawRoundedRect(0, 0, _TILE, _TILE, rad, rad)
    p.setPen(QColor(c["accent_text"]))
    f = QFont(p.font())
    f.setBold(True)
    f.setPixelSize(max(8, _TILE - 10))
    p.setFont(f)
    p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, (letter or "?")[:1])
    p.end()
    return QIcon(pm)


def _nav_qss(c: dict) -> str:
    ty = theme.TOKENS["typography"]
    rm = theme.TOKENS["radius"]
    sp = theme.TOKENS["spacing"]
    el = theme.TOKENS["elevation"]
    return (
        "QWidget#settingsNav { background: transparent; }"
        "QListWidget#settingsNavList {"
        "  background: transparent; border: none; outline: none;"
        f"  font-size: {ty['body']}px;"
        "}"
        "QListWidget#settingsNavList::item {"
        f"  color: {c['text']};"
        f"  padding: {sp['xs']}px {sp['sm']}px;"
        f"  border-radius: {rm['md']}px;"
        "}"
        "QListWidget#settingsNavList::item:hover {"
        f"  background: {c['bg3']};"
        "}"
        "QListWidget#settingsNavList::item:selected {"
        f"  background: {c['sel_bg']}; color: {c['text']};"
        "}"
        "QLineEdit#settingsSearch {"
        f"  background: {c['input']}; color: {c['text']};"
        f"  border: {el['border']}px solid {c['border']};"
        f"  border-radius: {rm['md']}px;"
        f"  padding: {sp['xs'] + sp['xxs']}px {sp['sm']}px;"
        "}"
    )


class SettingsNav(QWidget):
    """分组导航：搜索框 + 列表。页序号语义与 QStackedWidget 一致。"""

    pageChanged = pyqtSignal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("settingsNav")
        self.search = QLineEdit()
        self.search.setObjectName("settingsSearch")
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText(tr("settings.search"))
        self.search.textChanged.connect(self.apply_filter)

        self.list = QListWidget()
        self.list.setObjectName("settingsNavList")
        self.list.setIconSize(QSize(_TILE, _TILE))
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.list.setSpacing(theme.TOKENS["spacing"]["xxs"])
        self.list.currentRowChanged.connect(self._on_row)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.TOKENS["spacing"]["sm"])
        lay.addWidget(self.search)
        lay.addWidget(self.list, 1)

        self._haystack: dict[int, str] = {}
        theme.style_when_theme(self, self._build_qss)

    # ------------------------------------------------------------ 构造
    def add_group(self, title: str) -> None:
        item = QListWidgetItem(title)
        item.setFlags(Qt.ItemFlag.NoItemFlags)       # 不可选 / 不可聚焦
        item.setData(_ROLE_PAGE, None)
        f = item.font()
        f.setBold(True)
        f.setPointSize(max(8, f.pointSize() - 1))
        item.setFont(f)
        self.list.addItem(item)
        self._restyle_items()

    def add_page(self, page: int, title: str) -> None:
        item = QListWidgetItem(title)
        item.setData(_ROLE_PAGE, page)
        item.setData(_ROLE_TITLE, title)
        self.list.addItem(item)
        self._restyle_items()

    # ------------------------------------------------------------ 查询
    def count(self) -> int:
        """页条目数（不含分组标题）。"""
        return len(self._page_rows())

    def pages(self) -> list[int]:
        return [self.list.item(r).data(_ROLE_PAGE) for r in self._page_rows()]

    def page_text(self, page: int) -> str:
        row = self._row_of(page)
        return self.list.item(row).data(_ROLE_TITLE) if row >= 0 else ""

    def group_titles(self) -> list[str]:
        return [self.list.item(r).text() for r in range(self.list.count())
                if self.list.item(r).data(_ROLE_PAGE) is None]

    def current_page(self) -> int:
        it = self.list.currentItem()
        pg = it.data(_ROLE_PAGE) if it is not None else None
        return -1 if pg is None else int(pg)

    def visible_pages(self) -> list[int]:
        return [self.list.item(r).data(_ROLE_PAGE) for r in self._page_rows()
                if not self.list.item(r).isHidden()]

    def set_current_page(self, page: int) -> None:
        row = self._row_of(page)
        if row >= 0 and row != self.list.currentRow():
            self.list.setCurrentRow(row)

    # ------------------------------------------------------------ 搜索
    def set_search_index(self, haystack: dict[int, str]) -> None:
        """页序号 → 该页全部可见文案（小写拼接），供搜索匹配。"""
        self._haystack = {k: (v or "").lower() for k, v in haystack.items()}

    def apply_filter(self, text: str) -> None:
        tokens = [t for t in (text or "").lower().split() if t]
        group_item: QListWidgetItem | None = None
        group_shown = False

        def close_group() -> None:
            if group_item is not None:
                group_item.setHidden(bool(tokens) and not group_shown)

        for r in range(self.list.count()):
            it = self.list.item(r)
            pg = it.data(_ROLE_PAGE)
            if pg is None:                       # 新分组：先结算上一组
                close_group()
                group_item, group_shown = it, False
                continue
            hay = ((it.data(_ROLE_TITLE) or "").lower() + " "
                   + self._haystack.get(int(pg), ""))
            show = all(t in hay for t in tokens)
            it.setHidden(not show)
            group_shown = group_shown or show
        close_group()
        # 当前页被过滤掉 → 跳到第一个可见页（有结果时）
        cur = self.list.currentItem()
        if cur is not None and cur.isHidden():
            vis = self.visible_pages()
            if vis:
                self.set_current_page(vis[0])

    # ------------------------------------------------------------ 内部
    def _page_rows(self) -> list[int]:
        return [r for r in range(self.list.count())
                if self.list.item(r).data(_ROLE_PAGE) is not None]

    def _row_of(self, page: int) -> int:
        for r in self._page_rows():
            if self.list.item(r).data(_ROLE_PAGE) == page:
                return r
        return -1

    def _on_row(self, row: int) -> None:
        it = self.list.item(row) if row >= 0 else None
        pg = it.data(_ROLE_PAGE) if it is not None else None
        if pg is not None:
            self.pageChanged.emit(int(pg))

    def _build_qss(self, c: dict) -> str:
        self._restyle_items(c)
        return _nav_qss(c)

    def _restyle_items(self, c: dict | None = None) -> None:
        """分组标题用淡色；页条目图块随主题重绘。"""
        c = c or theme.colors()
        n = 0
        for r in range(self.list.count()):
            it = self.list.item(r)
            if it.data(_ROLE_PAGE) is None:
                it.setForeground(QColor(c["text_faint"]))
            else:
                it.setIcon(_tile_icon(
                    (it.data(_ROLE_TITLE) or "?")[:1], n))
                n += 1


# --------------------------------------------------------------------- 页头 / 卡片
def _page_qss(c: dict) -> str:
    ty = theme.TOKENS["typography"]
    rm = theme.TOKENS["radius"]
    el = theme.TOKENS["elevation"]
    return (
        "QLabel#settingsPageTitle {"
        f"  color: {c['text']}; font-size: {ty['h2']}px; font-weight: 600;"
        "}"
        "QLabel#settingsPageSubtitle {"
        f"  color: {c['text_sub']}; font-size: {ty['body']}px;"
        "}"
        "QFrame#settingsCard {"
        f"  background: {c['panel']};"
        f"  border: {el['border']}px solid {c['border']};"
        f"  border-radius: {rm['lg']}px;"
        "}"
        # 卡片内的页面容器不再自带底色，避免白卡片里再套一块灰底
        "QFrame#settingsCard > QWidget { background: transparent; }"
    )


class PageHeader(QWidget):
    """页头：大标题 + 副标题。"""

    def __init__(self, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        self.lbl_title = QLabel(title)
        self.lbl_title.setObjectName("settingsPageTitle")
        self.lbl_subtitle = QLabel(subtitle)
        self.lbl_subtitle.setObjectName("settingsPageSubtitle")
        self.lbl_subtitle.setWordWrap(True)
        self.lbl_subtitle.setVisible(bool(subtitle))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(theme.TOKENS["spacing"]["xs"])
        lay.addWidget(self.lbl_title)
        lay.addWidget(self.lbl_subtitle)
        theme.style_when_theme(self, _page_qss)


def make_card(content: QWidget) -> QFrame:
    """把页内容装进圆角卡片（内容控件自身不改）。"""
    card = QFrame()
    card.setObjectName("settingsCard")
    lay = QVBoxLayout(card)
    m = theme.TOKENS["spacing"]["md"]
    lay.setContentsMargins(m, m, m, m)
    lay.addWidget(content)
    theme.style_when_theme(card, _page_qss)
    return card


# --------------------------------------------------------------------- 开关 / 分组 / 设置行
from PyQt6.QtCore import QRectF  # noqa: E402
from PyQt6.QtGui import QPen  # noqa: E402
from PyQt6.QtWidgets import QBoxLayout, QCheckBox, QHBoxLayout  # noqa: E402


class ToggleSwitch(QCheckBox):
    """拨动开关（外观替换，行为不变）。

    继承 QCheckBox：``isChecked / setChecked / toggled / stateChanged / text`` 与
    既有接线、测试完全兼容；只重写绘制与尺寸。颜色在绘制时取当前主题令牌，
    主题切换后下一次重绘自动跟随，不写色值与像素字面量。
    """

    def __init__(self, text: str = "", parent=None):
        super().__init__(text, parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def _track_size(self) -> tuple[int, int]:
        h = theme.TOKENS["control"]["h_sm"] - theme.TOKENS["spacing"]["xs"]
        return int(h * 9 // 5), int(h)          # 宽 : 高 = 1.8 : 1

    def sizeHint(self):  # noqa: N802 (Qt 命名)
        tw, th = self._track_size()
        gap = theme.TOKENS["spacing"]["sm"]
        text_w = self.fontMetrics().horizontalAdvance(self.text()) if self.text() else 0
        w = tw + (gap + text_w if self.text() else 0)
        from PyQt6.QtCore import QSize
        return QSize(w, max(th, self.fontMetrics().height()) + theme.TOKENS["spacing"]["xs"])

    def minimumSizeHint(self):  # noqa: N802
        return self.sizeHint()

    def hitButton(self, pos):  # noqa: N802
        return self.rect().contains(pos)

    def paintEvent(self, event):  # noqa: N802 (Qt 命名)
        c = theme.colors()
        tw, th = self._track_size()
        pad = theme.TOKENS["spacing"]["xxs"]
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self.isEnabled():
            p.setOpacity(0.45)
        y = (self.height() - th) / 2
        track = QRectF(0, y, tw, th)
        on = self.isChecked()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["accent"] if on else c["border_strong"]))
        p.drawRoundedRect(track, th / 2, th / 2)
        d = th - 2 * pad
        x = tw - pad - d if on else pad
        p.setBrush(QColor(c["accent_text"] if on else c["panel"]))
        p.drawEllipse(QRectF(x, y + pad, d, d))
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(c["accent"]), 1))
            p.drawRoundedRect(track.adjusted(-1, -1, 1, 1), th / 2 + 1, th / 2 + 1)
        if self.text():
            p.setPen(QColor(c["text"]))
            tx = tw + theme.TOKENS["spacing"]["sm"]
            p.drawText(QRectF(tx, 0, self.width() - tx, self.height()),
                       int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                       self.text())
        p.end()


def _section_qss(c: dict) -> str:
    ty = theme.TOKENS["typography"]
    sp = theme.TOKENS["spacing"]
    return (
        "QLabel#settingsSectionTitle {"
        f"  color: {c['text']}; font-size: {ty['body_lg']}px; font-weight: 600;"
        "}"
        "QLabel#settingsSectionDesc, QLabel#settingRowHint {"
        f"  color: {c['text_sub']}; font-size: {ty['body_sm']}px;"
        "}"
        "QLabel#settingRowLabel {"
        f"  color: {c['text']}; font-size: {ty['body']}px;"
        "}"
        "QFrame#settingsRowSep {"
        f"  background: {c['border']}; max-height: 1px; min-height: 1px; border: none;"
        "}"
        f"QFrame#settingsSection {{ background: {c['panel']};"
        f"  border: {theme.TOKENS['elevation']['border']}px solid {c['border']};"
        f"  border-radius: {theme.TOKENS['radius']['lg']}px; }}"
        # 卡片里的纯容器（transparent_containers 打了标）不再自带底色
        "QWidget#settingsPlain { background: transparent; }"
    )


class SettingsSection(QFrame):
    """一组相关设置：圆角卡片 + 标题（可选）+ 说明（可选）+ 内容区 ``body``。"""

    def __init__(self, title: str = "", description: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("settingsSection")
        sp = theme.TOKENS["spacing"]
        self.body = QVBoxLayout()
        self.body.setSpacing(sp["sm"])
        outer = QVBoxLayout(self)
        outer.setContentsMargins(sp["md"], sp["md"], sp["md"], sp["md"])
        outer.setSpacing(sp["sm"])
        self.lbl_title = QLabel(title)
        self.lbl_title.setObjectName("settingsSectionTitle")
        self.lbl_title.setVisible(bool(title))
        self.lbl_desc = QLabel(description)
        self.lbl_desc.setObjectName("settingsSectionDesc")
        self.lbl_desc.setWordWrap(True)
        self.lbl_desc.setVisible(bool(description))
        outer.addWidget(self.lbl_title)
        outer.addWidget(self.lbl_desc)
        outer.addLayout(self.body)
        theme.style_when_theme(self, _section_qss)

    def add_row(self, row: QWidget) -> None:
        self.body.addWidget(row)

    def set_compact(self, compact: bool) -> None:
        """极窄侧栏：收掉卡片内边距，把宽度让给内容。"""
        lay = self.layout()
        if not hasattr(self, "_wide_margins"):
            self._wide_margins = lay.contentsMargins()
        if compact:
            lay.setContentsMargins(0, 0, 0, 0)
        else:
            lay.setContentsMargins(self._wide_margins)

    def add_separator(self) -> None:
        sep = QFrame()
        sep.setObjectName("settingsRowSep")
        sep.setFrameShape(QFrame.Shape.HLine)
        self.body.addWidget(sep)


class SettingRow(QWidget):
    """一行设置：左 = 名称 + 说明，右 = 控件；窄于 ``_STACK_BELOW`` 时改为上下排。"""

    _STACK_BELOW = 440

    def __init__(self, label: str, control: QWidget, hint: str = "",
                 wide: bool = False, parent=None):
        super().__init__(parent)
        self.control = control
        self._wide = wide
        self.lbl_label = QLabel(label)
        self.lbl_label.setObjectName("settingRowLabel")
        self.lbl_label.setWordWrap(True)
        self.lbl_hint = QLabel(hint)
        self.lbl_hint.setObjectName("settingRowHint")
        self.lbl_hint.setWordWrap(True)
        self.lbl_hint.setVisible(bool(hint))
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(theme.TOKENS["spacing"]["xxs"])
        left.addWidget(self.lbl_label)
        left.addWidget(self.lbl_hint)
        self._text_col = QWidget()
        self._text_col.setLayout(left)
        self._lay = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self._lay.setContentsMargins(0, 0, 0, 0)
        self._lay.setSpacing(theme.TOKENS["spacing"]["md"])
        self._lay.addWidget(self._text_col, 1)
        # wide=True：输入框类控件占右侧主要宽度（路径 / 地址 / 密钥）
        self._lay.addWidget(control, 2 if wide else 0,
                            Qt.AlignmentFlag.AlignVCenter)
        self.setMinimumWidth(0)
        theme.style_when_theme(self, _section_qss)

    def stacked(self) -> bool:
        return self._lay.direction() == QBoxLayout.Direction.TopToBottom

    def resizeEvent(self, event):  # noqa: N802 (Qt 命名)
        super().resizeEvent(event)
        want = self.width() < self._STACK_BELOW
        if want != self.stacked():
            self._lay.setDirection(QBoxLayout.Direction.TopToBottom if want
                                   else QBoxLayout.Direction.LeftToRight)
            self._lay.setStretch(0, 0 if want else 1)
            self._lay.setStretch(1, 0 if want else (2 if self._wide else 0))


def transparent_containers(root: QWidget) -> None:
    """把 root 下「纯容器」（恰为 QWidget 本类、无自定名）标成透明底。

    全局样式给所有 QWidget 铺了窗口底色，卡片里会露出灰块；输入控件等子类
    不受影响（只标 type 恰为 QWidget 的对象，样式规则按名字匹配）。
    """
    for w in root.findChildren(QWidget):
        if type(w) is QWidget and not w.objectName():
            w.setObjectName("settingsPlain")
    if type(root) is QWidget and not root.objectName():
        root.setObjectName("settingsPlain")
