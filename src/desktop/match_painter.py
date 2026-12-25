"""Paint recognition marks in preview or game client coordinates."""
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QGuiApplication, QImage, QPainter, QPen


def paint_matches(painter, width, height, matches, *, compact=False):
    labels = []
    if isinstance(QGuiApplication.instance(), QGuiApplication):
        font = QFont('Microsoft YaHei UI')
        font.setPixelSize(14 if compact else 16)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        metrics = painter.fontMetrics()
    else:
        # Offline, non-GUI callers can still render the geometry.
        metrics = None

    for (x, y, x2, y2), text, color in reversed(matches):
        painter.setPen(QPen(QColor(*color), 2))
        left, top = round(x * width), round(y * height)
        right, bottom = round(x2 * width), round(y2 * height)
        painter.drawRect(left, top, max(1, right - left), max(1, bottom - top))
        if not text or not metrics:
            continue
        text = metrics.elidedText(text, Qt.TextElideMode.ElideRight, max(1, width // 2 - 8))
        w, h = metrics.horizontalAdvance(text) + 8, metrics.height() + 2
        for row in (top - h - 1, bottom + 2, top + 1):
            rect = QRect(min(left, width - w), row, w, h)
            if 0 <= row <= height - h and not any(rect.intersects(r) for r, _ in labels):
                labels.append((rect, text))
                break

    painter.setPen(QColor(240, 255, 247))
    for rect, text in labels:
        painter.fillRect(rect, QColor(6, 27, 23, 238))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, text)


def paint_image(image, matches):
    if not matches:
        return
    h, w = image.shape[:2]
    surface = QImage(image.data, w, h, image.strides[0], QImage.Format.Format_BGR888)
    with QPainter(surface) as painter:
        paint_matches(painter, w, h, matches, compact=True)
