"""Draws plugin/images/icon.png: NickelDrop's icon, in a blue that shows on light and dark toolbars.

    calibre-debug make_icon.py
"""
import os
import sys

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from qt.core import QApplication, QColor, QImage, QPainter, QPainterPath, QPen, QPointF, QRectF, Qt  # noqa: E402

app = QApplication(sys.argv)
size = 128
image = QImage(size, size, QImage.Format.Format_ARGB32)
image.fill(Qt.GlobalColor.transparent)
p = QPainter(image)
p.setRenderHint(QPainter.RenderHint.Antialiasing)
p.scale(size / 64, size / 64)
p.setPen(QPen(QColor('#2f8fe0'), 5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
path = QPainterPath()
path.addRoundedRect(QRectF(12, 5, 40, 54), 7, 7)
for points in (((32, 15), (32, 34)), ((24.5, 26.5), (32, 34), (39.5, 26.5)), ((22, 43), (42, 43)), ((28, 51.5), (36, 51.5))):
    path.moveTo(QPointF(*points[0]))
    for q in points[1:]:
        path.lineTo(QPointF(*q))
p.drawPath(path)
p.end()
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'plugin', 'images', 'icon.png')
if not image.save(out, "PNG"):
    sys.exit(f"Not saved: {out}")
print(out)
