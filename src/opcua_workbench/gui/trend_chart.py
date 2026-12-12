"""A minimal trend chart: it only paints the series it is given.

The widget never reads, subscribes or resamples. It paints the points of one
:class:`~opcua_workbench.trend.TrendSeries` and states the count, the range and
whether the x axis is time or row order, so a plot can never imply more data than
the read returned.
"""

from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..trend import TrendSeries

_PADDING = 8.0
_LABEL_HEIGHT = 16.0


class TrendChart(QWidget):
    """Paints one trend series; empty when there is nothing to plot."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._series = TrendSeries(node_id="")
        self.setMinimumHeight(120)
        self.setAccessibleName("Trend chart: no series loaded")

    # -- facts ------------------------------------------------------------
    def series(self) -> TrendSeries:
        return self._series

    def set_series(self, series: TrendSeries) -> None:
        self._series = series
        self.setAccessibleName(
            f"Trend chart of {series.node_id or 'no node'}: {series.describe()}"
        )
        self.update()

    # -- painting ---------------------------------------------------------
    def _points(self, area: QRectF) -> list[QPointF]:
        series = self._series
        if len(series.points) < 2:
            return []
        minimum = series.minimum()
        maximum = series.maximum()
        if minimum is None or maximum is None:
            return []
        span = maximum - minimum
        count = len(series.points)
        usable = area.height()
        points: list[QPointF] = []
        for index, point in enumerate(series.points):
            x = area.left() + area.width() * (index / (count - 1))
            ratio = 0.5 if span == 0 else (point.value - minimum) / span
            y = area.bottom() - usable * ratio
            points.append(QPointF(x, y))
        return points

    def paintEvent(self, event) -> None:  # noqa: ARG002 - Qt signature
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        text_color = self.palette().color(self.foregroundRole())
        painter.setPen(QPen(text_color, 1))
        area = QRectF(
            _PADDING,
            _PADDING,
            max(0.0, self.width() - 2 * _PADDING),
            max(0.0, self.height() - 2 * _PADDING - _LABEL_HEIGHT),
        )
        points = self._points(area)
        if len(points) < 2:
            painter.drawText(
                self.rect().adjusted(0, 0, 0, 0),
                Qt.AlignmentFlag.AlignCenter,
                "No trend: two numeric values are needed.",
            )
            return
        accent = QColor(self.palette().color(self.foregroundRole()))
        painter.setPen(QPen(accent, 2))
        painter.drawPolyline(points)
        painter.setPen(QPen(accent, 1))
        minimum = self._series.minimum() or 0.0
        maximum = self._series.maximum() or 0.0
        painter.drawText(
            QRectF(_PADDING, self.height() - _LABEL_HEIGHT - _PADDING, area.width(), _LABEL_HEIGHT),
            Qt.AlignmentFlag.AlignLeft,
            f"{minimum:g} … {maximum:g}",
        )
        painter.drawText(
            QRectF(_PADDING, self.height() - _LABEL_HEIGHT - _PADDING, area.width(), _LABEL_HEIGHT),
            Qt.AlignmentFlag.AlignRight,
            self._series.describe(),
        )


__all__ = ["TrendChart"]
