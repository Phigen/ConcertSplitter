import math
from PySide6.QtCore import Qt, QPointF, QRectF, Signal
from PySide6.QtGui import ( QPainterPath, 
    QColor,
    QCursor,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtWidgets import  QApplication, QSizePolicy, QWidget


def compute_smart_square_crop(image: QImage) -> tuple[int, int, int, int]:
    """Calcule le cadrage carré 1:1 le plus riche en détails."""
    width = image.width()
    height = image.height()
    side = min(width, height)
    if side <= 0:
        return 0, 0, 0, 0
    if width == height:
        return 0, 0, side, side

    if width > height:
        max_x = width - side
        preferred_x = max_x // 2
        preferred_y = None
        candidates = [(x, 0) for x in sorted({0, preferred_x, max_x})]
    else:
        max_y = height - side
        preferred_x = None
        preferred_y = max_y // 3
        candidates = [(0, y) for y in sorted({0, preferred_y, max_y // 2, max_y})]

    rgb_img = image.convertToFormat(QImage.Format.Format_RGB32)
    grid_size = min(24, side)

    def detail_score(crop_x: int, crop_y: int) -> float:
        samples = []
        for grid_y in range(grid_size):
            sample_y = crop_y + min(side - 1, int((grid_y + 0.5) * side / grid_size))
            row = []
            for grid_x in range(grid_size):
                sample_x = crop_x + min(side - 1, int((grid_x + 0.5) * side / grid_size))
                rgb = rgb_img.pixel(sample_x, sample_y)
                r = (rgb >> 16) & 0xFF
                g = (rgb >> 8) & 0xFF
                b = rgb & 0xFF
                luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
                row.append(luminance)
            samples.append(row)

        values = [val for row in samples for val in row]
        mean = sum(values) / len(values)
        variance = sum((val - mean) ** 2 for val in values) / len(values)
        contrast = math.sqrt(variance)
        detail_total = 0.0
        detail_count = 0
        for grid_y, row in enumerate(samples):
            for grid_x, value in enumerate(row):
                if grid_x:
                    detail_total += abs(value - row[grid_x - 1])
                    detail_count += 1
                if grid_y:
                    detail_total += abs(value - samples[grid_y - 1][grid_x])
                    detail_count += 1
        average_detail = detail_total / max(1, detail_count)
        return average_detail + 0.1 * contrast

    best_crop = candidates[0]
    best_score = float("-inf")
    for crop_x, crop_y in candidates:
        score = detail_score(crop_x, crop_y)
        if (crop_x == preferred_x and preferred_x is not None) or (
            crop_y == preferred_y and preferred_y is not None
        ):
            score += 0.75
        if score > best_score:
            best_crop = (crop_x, crop_y)
            best_score = score

    return best_crop[0], best_crop[1], side, side


def compute_cover_crop_rect(
    width: int, height: int, crop_state: tuple[float, float, float]
) -> tuple[int, int, int, int]:
    base_side = min(width, height)
    if base_side <= 0:
        return 0, 0, 0, 0
    offset_x, offset_y, zoom = crop_state
    zoom = min(2.0, max(1.0, float(zoom)))
    crop_side = max(1, min(base_side, int(round(base_side / zoom))))
    max_x = width - crop_side
    max_y = height - crop_side
    offset_x = min(1.0, max(-1.0, float(offset_x)))
    offset_y = min(1.0, max(-1.0, float(offset_y)))
    crop_x = int(round(max_x * (offset_x + 1.0) / 2.0))
    crop_y = int(round(max_y * (offset_y + 1.0) / 2.0))
    crop_x = min(max_x, max(0, crop_x))
    crop_y = min(max_y, max(0, crop_y))
    return crop_x, crop_y, crop_side, crop_side


def compute_cover_crop_from_file(
    image_path: str, crop_state: tuple[float, float, float]
) -> tuple[int, int, int]:
    img = QImage(image_path)
    if img.isNull():
        raise ValueError(f"Pochette invalide ou illisible : {image_path}")
    cx, cy, cside, _ = compute_cover_crop_rect(img.width(), img.height(), crop_state)
    return cx, cy, cside


class CoverCanvasWidget(QWidget):
    """Aperçu carré 1:1 interactif (glisser pour cadrer, molette pour zoomer)."""

    cropChanged = Signal(float, float, float)

    def __init__(self, size: int = 96, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.setToolTip(
            "Glisser : cadrer la pochette • Molette : zoomer • Double-clic : recentrer"
        )
        self._image: QImage | None = None
        self._offset_x = 0.0
        self._offset_y = 0.0
        self._zoom = 1.0
        self._drag_start = None

    def get_crop_state(self) -> tuple[float, float, float]:
        return (self._offset_x, self._offset_y, self._zoom)

    def set_crop_state(self, offset_x: float, offset_y: float, zoom: float, emit_signal: bool = False):
        self._offset_x = min(1.0, max(-1.0, float(offset_x)))
        self._offset_y = min(1.0, max(-1.0, float(offset_y)))
        self._zoom = min(2.0, max(1.0, float(zoom)))
        self.update()
        if emit_signal:
            self.cropChanged.emit(self._offset_x, self._offset_y, self._zoom)

    def set_image(self, image: QImage | None, reset_crop: bool = True):
        self._image = (
            image.convertToFormat(QImage.Format.Format_RGBA8888)
            if image is not None and not image.isNull()
            else None
        )
        if reset_crop:
            if self._image is None:
                self._offset_x, self._offset_y, self._zoom = 0.0, 0.0, 1.0
            else:
                cx, cy, side, _ = compute_smart_square_crop(self._image)
                max_x = self._image.width() - side
                max_y = self._image.height() - side
                self._offset_x = (2.0 * cx / max_x - 1.0) if max_x else 0.0
                self._offset_y = (2.0 * cy / max_y - 1.0) if max_y else 0.0
                self._zoom = 1.0
        self.update()

    def get_image(self) -> QImage | None:
        return self._image

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        w, h = self.width(), self.height()
        side = min(w, h)
        left = (w - side) / 2.0
        top = (h - side) / 2.0

        painter.fillRect(QRectF(left, top, side, side), QColor(26, 31, 41))

        if self._image is None:
            pen = QPen(QColor(173, 189, 209, 204))
            pen.setWidthF(max(1.0, side / 32.0))
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            cx = left + side / 2.0
            cy = top + side / 2.0
            painter.drawEllipse(QPointF(cx, cy), side * 0.28, side * 0.28)
            painter.drawEllipse(QPointF(cx, cy), side * 0.07, side * 0.07)
            return

        cx, cy, cside, _ = compute_cover_crop_rect(
            self._image.width(), self._image.height(), self.get_crop_state()
        )
        if cside <= 0:
            return
        cropped = self._image.copy(cx, cy, cside, cside)
        pixmap = QPixmap.fromImage(cropped)
        painter.drawPixmap(QRectF(left, top, side, side), pixmap, QRectF(0, 0, cside, cside))

        # Cadre discret natif
        painter.setPen(QPen(QColor(255, 255, 255, 45), 1.0))
        painter.drawRect(QRectF(left + 0.5, top + 0.5, side - 1.0, side - 1.0))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._image is not None:
            self._drag_start = (event.position().x(), event.position().y(), self._offset_x, self._offset_y)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._image is not None:
            self.set_crop_state(0.0, 0.0, self._zoom, emit_signal=True)
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_start is not None and self._image is not None:
            sx, sy, ox, oy = self._drag_start
            _, _, cside, _ = compute_cover_crop_rect(
                self._image.width(), self._image.height(), self.get_crop_state()
            )
            canvas_size = max(1, min(self.width(), self.height()))
            max_x = self._image.width() - cside
            max_y = self._image.height() - cside
            new_ox, new_oy = ox, oy
            if max_x > 0:
                new_ox = min(
                    1.0,
                    max(-1.0, ox - 2.0 * (event.position().x() - sx) * cside / (canvas_size * max_x)),
                )
            if max_y > 0:
                new_oy = min(
                    1.0,
                    max(-1.0, oy - 2.0 * (event.position().y() - sy) * cside / (canvas_size * max_y)),
                )
            self._offset_x, self._offset_y = new_ox, new_oy
            self.update()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._drag_start is not None:
            self._drag_start = None
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self.cropChanged.emit(self._offset_x, self._offset_y, self._zoom)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
        if self._image is None:
            return
        delta = event.angleDelta().y()
        if delta == 0:
            return
        step = 0.1 if delta > 0 else -0.1
        new_zoom = round(min(2.0, max(1.0, self._zoom + step)), 2)
        if new_zoom != self._zoom:
            self.set_crop_state(self._offset_x, self._offset_y, new_zoom, emit_signal=True)
        event.accept()


class WaveformWidget(QWidget):
    """Onde sonore interactive haute précision (12 000 points) en QPainter."""

    trackSelected = Signal(int)
    cursorClicked = Signal(float)
    middleClicked = Signal(float)
    splitRequested = Signal(int, float)
    createTrackRequested = Signal(float, float, int)
    deleteTrackRequested = Signal(int)
    edgeDragStarted = Signal()
    edgeDragged = Signal(int, float, float)
    edgeDragFinished = Signal()
    zoomChanged = Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(80)
        self.setMaximumHeight(92)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMouseTracking(True)
        self.setToolTip(
            "Clic gauche : sélectionner • Double-clic : scinder • Clic droit : supprimer ce passage\n"
            "Ctrl+molette : zoom • Shift+molette : défiler • "
            "←/→ : déplacer le curseur (±1 s, Shift ±0,1 s) • S : scinder au curseur"
        )

        self.peaks: list[float] = []
        self.total_duration: float = 0.0
        self.segments: list[tuple[float, float, str, bool]] = []
        self.markers: list[float] = []
        self.selected_track_idx: int = -1

        self.wave_zoom: float = 1.0
        self.wave_offset: float = 0.0
        self.last_click_time: float | None = None
        self.playback_position: float | None = None
        self.hover_snap_time: float | None = None

        self._dragging_edge: str | None = None
        self._hover_edge: str | None = None

    def reset_view(self):
        self.wave_zoom = 1.0
        self.wave_offset = 0.0
        self._dragging_edge = None
        self._hover_edge = None
        self.hover_snap_time = None
        self.zoomChanged.emit(self.wave_zoom)
        self.update()

    def get_visible_time_range(self) -> tuple[float, float]:
        if self.total_duration <= 0:
            return 0.0, 0.0
        self.wave_zoom = min(20.0, max(1.0, self.wave_zoom))
        visible_duration = self.total_duration / self.wave_zoom
        scrollable = max(0.0, self.total_duration - visible_duration)
        self.wave_offset = min(1.0, max(0.0, self.wave_offset))
        view_start = self.wave_offset * scrollable
        return view_start, view_start + visible_duration

    def zoom_to_track(self, idx: int):
        if not (0 <= idx < len(self.segments)) or self.total_duration <= 0:
            return
        start, end, _, _ = self.segments[idx]
        view_start = max(0.0, start - 10.0)
        view_end = min(self.total_duration, end + 10.0)
        target_duration = max(1.0, view_end - view_start)
        self.wave_zoom = min(20.0, max(1.0, self.total_duration / target_duration))
        visible_duration = self.total_duration / self.wave_zoom
        centered_start = (start + end - visible_duration) / 2.0
        scrollable = max(0.0, self.total_duration - visible_duration)
        self.wave_offset = min(1.0, max(0.0, centered_start / scrollable)) if scrollable > 0 else 0.0
        self.zoomChanged.emit(self.wave_zoom)
        self.update()

    def follow_playback(self, position: float):
        self.playback_position = position
        if self.wave_zoom > 1.0 and self.total_duration > 0:
            v_start, v_end = self.get_visible_time_range()
            v_dur = v_end - v_start
            if position > v_start + v_dur * 0.8:
                scrollable = max(0.0, self.total_duration - v_dur)
                target_start = position - v_dur * 0.8
                self.wave_offset = min(1.0, max(0.0, target_start / scrollable)) if scrollable > 0 else 0.0
        self.update()

    def find_nearest_silence_dip(self, target_time: float, window_sec: float = 2.0) -> float | None:
        if not self.peaks or self.total_duration <= 0:
            return None
        sample_count = len(self.peaks)
        half_window = window_sec / max(1.0, self.wave_zoom * 0.5)
        start_time = max(0.0, target_time - half_window)
        end_time = min(self.total_duration, target_time + half_window)
        start_idx = max(0, int(start_time / self.total_duration * sample_count))
        end_idx = min(sample_count, int(end_time / self.total_duration * sample_count) + 1)

        amplitudes = []
        for idx in range(start_idx, end_idx):
            amp = float(self.peaks[idx])
            if math.isfinite(amp):
                amplitudes.append((idx, amp))
        if not amplitudes:
            return None

        mean_amp = sum(a for _, a in amplitudes) / len(amplitudes)
        min_idx, min_amp = min(amplitudes, key=lambda s: s[1])
        if mean_amp <= 0 or min_amp >= 0.45 * mean_amp:
            return None

        dip_time = min_idx / sample_count * self.total_duration
        for s, e, _, _ in self.segments:
            if min(abs(dip_time - s), abs(dip_time - e)) < 0.15:
                return None
        return dip_time

    def _detect_edge_near_x(self, x_pos: float) -> str | None:
        if not (0 <= self.selected_track_idx < len(self.segments)) or self.total_duration <= 0:
            return None
        w = max(1, self.width())
        v_start, v_end = self.get_visible_time_range()
        v_dur = max(0.1, v_end - v_start)
        s, e, _, _ = self.segments[self.selected_track_idx]
        xs = ((s - v_start) / v_dur) * w
        xe = ((e - v_start) / v_dur) * w
        if abs(x_pos - xs) <= 8:
            return "start"
        if abs(x_pos - xe) <= 8:
            return "end"
        return None

    def paintEvent(self, _event):
        painter = QPainter(self)
        _app=QApplication.instance(); is_light=(_app.styleHints().colorScheme()==Qt.ColorScheme.Light) if _app else False
        painter.setRenderHint(QPainter.RenderHint.Antialiasing,True)
        _cp=QPainterPath(); _cp.addRoundedRect(0.5,0.5,self.width()-1.0,self.height()-1.0,8.0,8.0); painter.setClipPath(_cp)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        w = float(self.width())
        h = float(self.height())
        cy = h / 2.0

        # Fond sombre contrasté
        painter.fillRect(QRectF(0, 0, w, h), (QColor(235,240,246) if is_light else QColor(23,28,38)))

        # Bordure fine
        painter.setPen(QPen(QColor(255, 255, 255, 38), 1.0))
        painter.drawRect(QRectF(0.5, 0.5, w - 1.0, h - 1.0))

        # Ligne centrale
        painter.setPen(QPen(QColor(255, 255, 255, 30), 1.0))
        painter.drawLine(QPointF(0, cy), QPointF(w, cy))

        if not self.peaks or self.total_duration <= 0:
            return

        v_start, v_end = self.get_visible_time_range()
        v_dur = max(0.1, v_end - v_start)

        def time_to_x(t: float) -> float:
            return ((t - v_start) / v_dur) * w

        # Zones des pistes
        painter.setPen(Qt.PenStyle.NoPen)
        for idx, (s, e, _, _) in enumerate(self.segments):
            if e < v_start or s > v_end:
                continue
            x1 = max(0.0, time_to_x(s))
            x2 = min(w, time_to_x(e))
            if idx == self.selected_track_idx:
                painter.setBrush(QColor(5, 133, 199, 76))
            else:
                painter.setBrush(QColor(255, 255, 255, 13 if idx % 2 == 0 else 3))
            painter.drawRect(QRectF(x1, 0, max(1.0, x2 - x1), h))

        # Barres d'amplitude
        n = len(self.peaks)
        i_start = max(0, int((v_start / self.total_duration) * n))
        i_end = min(n, int((v_end / self.total_duration) * n) + 1)
        visible_peaks = self.peaks[i_start:i_end]
        m = len(visible_peaks)

        if m > 0:
            bar_w = max(1.5, (w / m) * 0.75)
            s_sel, e_sel = (-1.0, -1.0)
            if 0 <= self.selected_track_idx < len(self.segments):
                s_sel, e_sel, _, _ = self.segments[self.selected_track_idx]

            color_normal = QColor(77, 163, 255)
            color_selected = QColor(148, 224, 255)

            for j, amp in enumerate(visible_peaks):
                x = (j / m) * w
                t_pos = v_start + (j / m) * v_dur
                is_sel = s_sel <= t_pos <= e_sel
                painter.setBrush(color_selected if is_sel else color_normal)
                bar_h = max(2.0, amp * (h - 14.0))
                painter.drawRect(QRectF(x, cy - bar_h / 2.0, bar_w, bar_h))

        # Repères verticaux rouges de découpe
        for idx, (s, e, _, _) in enumerate(self.segments):
            for edge_name, t_edge in (("start", s), ("end", e)):
                if v_start <= t_edge <= v_end:
                    xe = time_to_x(t_edge)
                    is_active = idx == self.selected_track_idx and (
                        self._dragging_edge == edge_name or self._hover_edge == edge_name
                    )
                    pen = QPen(QColor(255, 204, 51) if is_active else QColor(245, 89, 89))
                    pen.setWidthF(3.0 if is_active else 1.5)
                    painter.setPen(pen)
                    painter.drawLine(QPointF(xe, 0), QPointF(xe, h))

        # Marqueurs verts pointillés avec fanion
        marker_color = QColor(46, 194, 126)
        marker_pen = QPen(marker_color, 1.5)
        marker_pen.setDashPattern([1.5, 2.5])
        for marker in self.markers:
            if v_start <= marker <= v_end:
                xm = time_to_x(marker)
                painter.setPen(marker_pen)
                painter.drawLine(QPointF(xm, 8), QPointF(xm, h))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(marker_color)
                flag = QPainterPath()
                flag.moveTo(xm - 4, 0)
                flag.lineTo(xm + 4, 0)
                flag.lineTo(xm, 7)
                flag.closeSubpath()
                painter.drawPath(flag)

        # Repère d'aimantation au survol
        if self.hover_snap_time is not None and v_start <= self.hover_snap_time <= v_end:
            xsnap = time_to_x(self.hover_snap_time)
            snap_color = QColor(0x62, 0xA0, 0xEA)
            snap_pen = QPen(snap_color, 1.2)
            snap_pen.setDashPattern([2.0, 3.0])
            painter.setPen(snap_pen)
            painter.drawLine(QPointF(xsnap, 0), QPointF(xsnap, h))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(snap_color)
            painter.drawEllipse(QPointF(xsnap, 6), 3.0, 3.0)

        # Repère fixe du dernier clic (ambre)
        if self.last_click_time is not None and v_start <= self.last_click_time <= v_end:
            xc = time_to_x(self.last_click_time)
            click_color = QColor(255, 217, 89, 230)
            click_pen = QPen(click_color, 1.5)
            click_pen.setDashPattern([4.0, 3.0])
            painter.setPen(click_pen)
            painter.drawLine(QPointF(xc, 0), QPointF(xc, h))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(click_color)
            diamond = QPainterPath()
            diamond.moveTo(xc, 0)
            diamond.lineTo(xc + 4, 5)
            diamond.lineTo(xc, 10)
            diamond.lineTo(xc - 4, 5)
            diamond.closeSubpath()
            painter.drawPath(diamond)

        # Curseur de lecture animé en temps réel (vert émeraude)
        if self.playback_position is not None and v_start <= self.playback_position <= v_end:
            xp = time_to_x(self.playback_position)
            play_color = QColor(46, 217, 115)
            painter.setPen(QPen(play_color, 2.2))
            painter.drawLine(QPointF(xp, 0), QPointF(xp, h))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(play_color)
            tri = QPainterPath()
            tri.moveTo(xp - 5, 0)
            tri.lineTo(xp + 5, 0)
            tri.lineTo(xp, 7)
            tri.closeSubpath()
            painter.drawPath(tri)
        painter.setClipping(False); painter.setBrush(Qt.BrushStyle.NoBrush); painter.setPen(QPen(QColor(210,210,215) if is_light else QColor(56,56,56),1.0)); painter.drawRoundedRect(0.5,0.5,self.width()-1.0,self.height()-1.0,8.0,8.0)


    def leaveEvent(self, _event):
        self.hover_snap_time = None
        if not self._dragging_edge:
            self._hover_edge = None
            self.unsetCursor()
        self.update()

    def mouseMoveEvent(self, event):
        if not self.segments or self.total_duration <= 0:
            return
        w = max(1, self.width())
        x = event.position().x()
        alt_pressed = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        v_start, v_end = self.get_visible_time_range()

        if self._dragging_edge and 0 <= self.selected_track_idx < len(self.segments):
            new_t = max(0.0, min(self.total_duration, v_start + (x / w) * (v_end - v_start)))
            if not alt_pressed:
                snap_t = self.find_nearest_silence_dip(new_t, window_sec=1.5)
                if snap_t is not None:
                    new_t = snap_t
            self.hover_snap_time = None
            idx = self.selected_track_idx
            s, e, title, enabled = self.segments[idx]
            if self._dragging_edge == "start":
                min_s = self.segments[idx - 1][1] if idx > 0 else 0.0
                s = min(e - 1.0, max(min_s, new_t))
            else:
                max_e = self.segments[idx + 1][0] if idx + 1 < len(self.segments) else self.total_duration
                e = max(s + 1.0, min(max_e, new_t))
            self.segments[idx] = (s, e, title, enabled)
            self.edgeDragged.emit(idx, s, e)
            self.update()
            return

        edge = self._detect_edge_near_x(x)
        if edge != self._hover_edge:
            self._hover_edge = edge
            if edge:
                self.setCursor(QCursor(Qt.CursorShape.SizeHorCursor))
            else:
                self.unsetCursor()
            self.update()

        hover_time = max(0.0, min(self.total_duration, v_start + (x / w) * (v_end - v_start)))
        snap_time = None
        if self._hover_edge is None and not alt_pressed:
            snap_time = self.find_nearest_silence_dip(hover_time, window_sec=2.0)
        if snap_time != self.hover_snap_time:
            self.hover_snap_time = snap_time
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._dragging_edge:
            self._dragging_edge = None
            self.edgeDragFinished.emit()
            self.update()

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self.segments or self.total_duration <= 0:
            return
        self._dragging_edge = None
        w = max(1, self.width())
        v_start, v_end = self.get_visible_time_range()
        click_time = max(v_start, min(v_end, v_start + (event.position().x() / w) * (v_end - v_start)))
        alt_pressed = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)

        snap_time = None if alt_pressed else self.hover_snap_time
        if not alt_pressed and snap_time is None:
            snap_time = self.find_nearest_silence_dip(click_time, window_sec=2.0)

        for idx, (s, e, _, _) in enumerate(self.segments):
            if s + 0.5 < click_time < e - 0.5:
                cut_time = (
                    snap_time
                    if not alt_pressed and snap_time is not None and s + 0.5 < snap_time < e - 0.5
                    else click_time
                )
                self.splitRequested.emit(idx, cut_time)
                return

        # Double-clic dans une zone vide : créer une piste
        gap_start, gap_end, insert_pos = 0.0, self.total_duration, len(self.segments)
        for idx, (s, e, _, _) in enumerate(self.segments):
            if click_time < s:
                gap_end = s
                insert_pos = idx
                break
            gap_start = e
        if gap_end - gap_start >= 1.0:
            self.createTrackRequested.emit(gap_start, gap_end, insert_pos)

    def mousePressEvent(self, event):
        if not self.segments or self.total_duration <= 0:
            return
        w = max(1, self.width())
        x = event.position().x()
        v_start, v_end = self.get_visible_time_range()
        click_time = max(v_start, min(v_end, v_start + (x / w) * (v_end - v_start)))

        if event.button() == Qt.MouseButton.LeftButton:
            edge = self._detect_edge_near_x(x)
            if edge:
                self.edgeDragStarted.emit()
                self._dragging_edge = edge
                self.hover_snap_time = None
                self.update()
                return

        if event.button() == Qt.MouseButton.RightButton:
            for idx, (s, e, _, _) in enumerate(self.segments):
                if s <= click_time <= e:
                    self.deleteTrackRequested.emit(idx)
                    return

        self.last_click_time = click_time
        self.cursorClicked.emit(click_time)
        self.update()

        if event.button() == Qt.MouseButton.MiddleButton:
            self.middleClicked.emit(click_time)
            return

        for idx, (s, e, _, _) in enumerate(self.segments):
            if s <= click_time <= e:
                if idx != self.selected_track_idx:
                    self.trackSelected.emit(idx)
                break

    def wheelEvent(self, event):
        if self.total_duration <= 0:
            return
        mods = event.modifiers()
        ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
        shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

        delta_y = event.angleDelta().y()
        delta_x = event.angleDelta().x()
        v_start, v_end = self.get_visible_time_range()
        visible_duration = v_end - v_start
        w = max(1, self.width())

        if ctrl and delta_y != 0:
            scroll = -1.0 if delta_y > 0 else 1.0
            anchor_x = min(1.0, max(0.0, event.position().x() / w))
            anchor_time = v_start + anchor_x * visible_duration
            new_zoom = min(20.0, max(1.0, self.wave_zoom * (1.2 ** -scroll)))
            new_visible_duration = self.total_duration / new_zoom
            scrollable = max(0.0, self.total_duration - new_visible_duration)
            new_start = anchor_time - anchor_x * new_visible_duration
            self.wave_zoom = new_zoom
            self.wave_offset = min(1.0, max(0.0, new_start / scrollable)) if scrollable > 0 else 0.0
            self.zoomChanged.emit(self.wave_zoom)
            self.update()
            event.accept()
        elif self.wave_zoom > 1.0 and (shift or delta_x != 0):
            raw = delta_x if delta_x != 0 else delta_y
            scroll = -1.0 if raw > 0 else 1.0
            self.wave_offset = min(1.0, max(0.0, self.wave_offset + scroll * 0.05))
            self.update()
            event.accept()
