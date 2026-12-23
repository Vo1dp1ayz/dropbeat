"""The equalizer window: on/off, genre presets (with a grey hint like "Rap (Bass)"), and 10 sliders."""
from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPalette, QPen
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton, QSlider,
                               QStyle, QStyledItemDelegate, QStyleOptionComboBox, QStylePainter, QVBoxLayout,
                               QWidget)

from . import eq, theme

HINT_ROLE = Qt.UserRole + 1
CUSTOM = "Custom"


def _grey(widget) -> QColor:
    c = QColor(widget.palette().color(QPalette.Text))
    c.setAlphaF(0.45)
    return c


def _draw_name_and_hint(painter: QPainter, rect: QRect, name: str, hint: str, text_color: QColor, grey: QColor, font):
    painter.save()
    painter.setFont(font)
    painter.setPen(text_color)
    fm = painter.fontMetrics()
    painter.drawText(rect, Qt.AlignVCenter | Qt.AlignLeft, name)
    if hint:
        painter.setPen(grey)
        r = QRect(rect)
        r.setLeft(rect.left() + fm.horizontalAdvance(name + "  "))
        painter.drawText(r, Qt.AlignVCenter | Qt.AlignLeft, f"({hint})")
    painter.restore()


class HintDelegate(QStyledItemDelegate):
    """Draws each preset in the dropdown as  Name (hint)  with the hint in grey."""

    def paint(self, painter, option, index):
        self.initStyleOption(option, index)
        name, hint = option.text, index.data(HINT_ROLE) or ""
        option.text = ""
        option.widget.style().drawControl(QStyle.CE_ItemViewItem, option, painter, option.widget)
        selected = bool(option.state & QStyle.State_Selected)
        color = option.palette.color(QPalette.HighlightedText if selected else QPalette.Text)
        grey = QColor(color)
        grey.setAlphaF(0.5)
        _draw_name_and_hint(painter, option.rect.adjusted(10, 0, -6, 0), name, hint, color, grey, option.font)

    def sizeHint(self, option, index):
        s = super().sizeHint(option, index)
        return QSize(s.width() + option.fontMetrics.horizontalAdvance(f"  ({index.data(HINT_ROLE) or ''})") + 20,
                     max(s.height(), 30))


class PresetBox(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setItemDelegate(HintDelegate(self))
        for name, hint, _ in eq.PRESETS:
            self.addItem(name)
            self.setItemData(self.count() - 1, hint, HINT_ROLE)
        self.addItem(CUSTOM)
        self.setItemData(self.count() - 1, "Your own", HINT_ROLE)
        self.setMinimumWidth(230)

    def paintEvent(self, event):
        p = QStylePainter(self)
        opt = QStyleOptionComboBox()
        self.initStyleOption(opt)
        opt.currentText = ""
        p.drawComplexControl(QStyle.CC_ComboBox, opt)
        rect = self.style().subControlRect(QStyle.CC_ComboBox, opt, QStyle.SC_ComboBoxEditField, self)
        hint = self.currentData(HINT_ROLE) or ""
        color = self.palette().color(QPalette.ButtonText)
        _draw_name_and_hint(p, rect.adjusted(4, 0, 0, 0), self.currentText(), hint, color, _grey(self), self.font())


class EqSlider(QSlider):
    """A slim vertical slider drawn by hand: a thin track, a mark at 0, a glowing bar from 0 to the knob.
    Double-click puts it back to 0."""

    KNOB = 14

    def __init__(self, accent: QColor, parent=None):
        super().__init__(Qt.Vertical, parent)
        self.accent = accent
        self.setMinimumWidth(30)
        self.setCursor(Qt.PointingHandCursor)

    def _y(self, value: int) -> float:
        span = self.height() - self.KNOB
        frac = (value - self.minimum()) / max(1, self.maximum() - self.minimum())
        return self.KNOB / 2 + (1 - frac) * span

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        x = self.width() / 2
        text = self.palette().color(QPalette.WindowText)
        track = QColor(text)
        track.setAlphaF(0.12)
        p.setPen(QPen(track, 3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x, self.KNOB / 2), QPointF(x, self.height() - self.KNOB / 2))
        zero, here = self._y(0), self._y(self.value())
        mark = QColor(text)
        mark.setAlphaF(0.35)
        p.setPen(QPen(mark, 1))
        p.drawLine(QPointF(x - 7, zero), QPointF(x + 7, zero))
        fill = QColor(self.accent)
        fill.setAlphaF(0.85 if self.isEnabled() else 0.3)
        p.setPen(QPen(fill, 3, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(x, zero), QPointF(x, here))
        p.setPen(Qt.NoPen)
        glow = QColor(self.accent)
        glow.setAlphaF(0.18)
        p.setBrush(glow)
        p.drawEllipse(QPointF(x, here), self.KNOB / 2 + 4, self.KNOB / 2 + 4)
        p.setBrush(fill if self.value() else QColor(text))
        p.drawEllipse(QPointF(x, here), self.KNOB / 2, self.KNOB / 2)
        p.end()

    def _value_at(self, y: float) -> int:
        span = self.height() - self.KNOB
        frac = 1 - (y - self.KNOB / 2) / max(1, span)
        return round(self.minimum() + max(0.0, min(1.0, frac)) * (self.maximum() - self.minimum()))

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.setValue(self._value_at(event.position().y()))
            self.setSliderDown(True)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self.setValue(self._value_at(event.position().y()))

    def mouseReleaseEvent(self, event):
        self.setSliderDown(False)

    def mouseDoubleClickEvent(self, event):
        self.setValue(0)


class EqualizerWindow(QDialog):
    changed = Signal(bool, list, str)  # on, gains, preset name

    def __init__(self, enabled: bool, preset: str, gains: list[float], parent=None):
        super().__init__(parent)
        self.setWindowTitle("Equalizer")
        self.setObjectName("eqWindow")
        self._updating = False
        # see-through glass, the same as the main window
        self.setAttribute(Qt.WA_TranslucentBackground)
        lk = theme.look(parent.settings) if parent is not None and hasattr(parent, "settings") else theme.look({})
        self.backdrop = theme.Backdrop()
        self.backdrop.set_look(lk)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.backdrop)
        accent = QColor(lk["accent"])

        title = QLabel("Equalizer")
        title.setObjectName("title")
        self.on = QCheckBox("On")
        self.on.setChecked(enabled)
        self.presets = PresetBox()
        reset = QPushButton("Reset")
        reset.setToolTip("Back to Flat")
        top = QHBoxLayout()
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.on)
        top.addSpacing(8)
        top.addWidget(self.presets)
        top.addWidget(reset)

        bands = QHBoxLayout()
        bands.setSpacing(6)
        self.sliders, self.values = [], []
        for label in eq.BAND_LABELS:
            col = QVBoxLayout()
            col.setSpacing(4)
            value = QLabel("0")
            value.setObjectName("eqValue")
            value.setAlignment(Qt.AlignCenter)
            value.setMinimumWidth(38)
            s = EqSlider(accent)
            s.setRange(int(-eq.MAX_GAIN * 2), int(eq.MAX_GAIN * 2))  # half-dB steps
            s.setMinimumHeight(170)
            s.setPageStep(2)
            s.valueChanged.connect(self._slider_moved)
            freq = QLabel(label)
            freq.setObjectName("eqFreq")
            freq.setAlignment(Qt.AlignCenter)
            col.addWidget(value)
            col.addWidget(s, 1, Qt.AlignHCenter)
            col.addWidget(freq)
            bands.addLayout(col)
            self.sliders.append(s)
            self.values.append(value)

        hint = QLabel("Boosted presets play a little quieter so they stay clean, so turn the volume up a notch.  "
                      "Double-click a slider to reset it.")
        hint.setObjectName("eqHint")
        hint.setWordWrap(True)

        layout = QVBoxLayout(self.backdrop)
        layout.setContentsMargins(26, 22, 26, 20)
        layout.setSpacing(16)
        layout.addLayout(top)
        layout.addLayout(bands)
        layout.addWidget(hint)

        self._set_sliders(gains)
        self.presets.setCurrentText(preset if preset in eq.PRESET_NAMES else CUSTOM)
        self.presets.currentTextChanged.connect(self._preset_picked)
        self.on.toggled.connect(lambda _: self._emit())
        reset.clicked.connect(lambda: self.presets.setCurrentText("Flat"))
        self._update_enabled()

    def gains(self) -> list[float]:
        return [s.value() / 2 for s in self.sliders]

    def _set_sliders(self, gains):
        self._updating = True
        for s, v, g in zip(self.sliders, self.values, gains):
            s.setValue(int(round(g * 2)))
            v.setText(f"{g:+g}" if g else "0")
        self._updating = False

    def _preset_picked(self, name):
        if name != CUSTOM:
            self._set_sliders(eq.preset_gains(name))
            if name != "Flat":
                self.on.setChecked(True)
        self._emit()

    def _slider_moved(self, _):
        for s, v in zip(self.sliders, self.values):
            g = s.value() / 2
            v.setText(f"{g:+g}" if g else "0")
        if self._updating:
            return
        self.presets.blockSignals(True)
        self.presets.setCurrentText(CUSTOM)
        self.presets.blockSignals(False)
        self.presets.update()
        self.on.setChecked(True)
        self._emit()

    def _update_enabled(self):
        for s in self.sliders:
            s.setEnabled(True)

    def set_look(self, lk: dict):
        self.backdrop.set_look(lk)
        for s in self.sliders:
            s.accent = QColor(lk["accent"])
            s.update()

    def _emit(self):
        self.changed.emit(self.on.isChecked(), self.gains(), self.presets.currentText())
