# SPDX-License-Identifier: GPL-3.0-only
"""时间轴对齐：让下方时间类分析图（语谱图 / 音高 / 共振峰 / 音色）的绘图区
与上方波形的绘图区左右对齐，两处播放线落在同一条竖线上。

做法：以波形 ViewBox 在窗口中的左右边界为基准，测量目标图 ViewBox 的左右边界，
把差值加到目标 PlotItem 布局的左 / 右内边距上（只加不减；基准边距首次记录）。
迭代式：每次只补当前差值，收敛后差值为 0，不会来回抖动。
"""
from __future__ import annotations

import pyqtgraph as pg
from PyQt6.QtWidgets import QWidget

#: 时间类控件里承载时间轴的绘图属性名（按出现即对齐）
# 音色视图的 MFCC / HNR 是左右分栏小图，横向并不与波形同宽，故不参与对齐
TIME_PLOT_ATTRS = ("plot_widget",)

_BASE = "_acouscope_base_margins"


def time_plots(widget) -> list[pg.PlotWidget]:
    out = []
    for name in TIME_PLOT_ATTRS:
        pw = getattr(widget, name, None)
        if isinstance(pw, pg.PlotWidget):
            out.append(pw)
    return out


def vb_span(pw: pg.PlotWidget, ref: QWidget) -> tuple[int, int] | None:
    """绘图区 ViewBox 在 ref 坐标系下的 (左, 右)；不可见或无几何时 None。"""
    if not pw.isVisible() or pw.width() <= 0:
        return None
    vb = pw.getPlotItem().getViewBox()
    r = vb.sceneBoundingRect()
    if r.width() <= 0:
        return None
    tl = pw.mapTo(ref, pw.mapFromScene(r.topLeft()))
    br = pw.mapTo(ref, pw.mapFromScene(r.bottomRight()))
    return tl.x(), br.x()


def align_to(reference: pg.PlotWidget, target: pg.PlotWidget, ref: QWidget) -> bool:
    """把 target 的绘图区左右边界补齐到 reference；返回是否改动了边距。"""
    a = vb_span(reference, ref)
    b = vb_span(target, ref)
    if a is None or b is None:
        return False
    lay = target.getPlotItem().layout
    base = getattr(target, _BASE, None)
    if base is None:
        m = lay.getContentsMargins()
        base = tuple(float(v) for v in m)
        setattr(target, _BASE, base)
    l, t, r, btm = lay.getContentsMargins()
    dl = a[0] - b[0]          # >0：目标绘图区比波形靠左 → 左边多留白
    dr = b[1] - a[1]          # >0：目标绘图区比波形靠右 → 右边多留白
    new_l = max(base[0], l + dl)
    new_r = max(base[2], r + dr)
    if abs(new_l - l) < 1 and abs(new_r - r) < 1:
        return False
    lay.setContentsMargins(new_l, t, new_r, btm)
    return True


def match_x_range(reference: pg.PlotWidget, target: pg.PlotWidget) -> None:
    """目标图横轴范围取波形当前范围（无额外留白），首次构建时调用。"""
    lo, hi = reference.getPlotItem().getViewBox().viewRange()[0]
    target.getPlotItem().getViewBox().setXRange(lo, hi, padding=0)


def reset(target: pg.PlotWidget) -> None:
    """恢复首次记录的基准边距（测试 / 控件复用用）。"""
    base = getattr(target, _BASE, None)
    if base is not None:
        target.getPlotItem().layout.setContentsMargins(*base)
