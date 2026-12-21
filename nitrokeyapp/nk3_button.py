import html
from collections.abc import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from nitrokeyapp.device_data import DeviceData
from nitrokeyapp.i18n import translate
from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn

FOLDED_WIDTH = 58
FOLDED_ICON_SIZE = 40
UNFOLDED_WIDTH = 178
UNFOLDED_ICON_SIZE = 32
ICON_SPACING = 4
FOLDED_LABEL_LINES = 3
UNFOLDED_LABEL_LINES = 2


class Nk3Button(QtWidgets.QToolButton):
    def __init__(self, data: DeviceData, on_click: Callable[[DeviceData], None]) -> None:
        super().__init__()

        self.setIcon(QtUtilsMixIn.get_qicon("nitrokey.svg"))

        self.data = data
        self.bootloader_data: DeviceData | None = None
        self.folded = False
        self.device_tooltip = ""

        self.clicked.connect(lambda: on_click(self.data))

        self.setCheckable(True)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)

        self.set_stylesheet_small()

        self.effect = QtWidgets.QGraphicsColorizeEffect(self)
        self.effect.setColor(QtGui.QColor(115, 215, 125))
        self.effect.setStrength(0)
        self.setGraphicsEffect(self.effect)

        anims = QtCore.QSequentialAnimationGroup()

        # self.animation = QtCore.QPropertyAnimation(effect, b"color")
        # self.animation.setStartValue(QtGui.QColor(QtCore.Qt.red))
        # self.animation.setEndValue(QtGui.QColor(155,155,155))

        anim1 = QtCore.QPropertyAnimation(self.effect, b"strength")
        anim1.setStartValue(0)
        anim1.setEndValue(1)
        anim1.setDuration(1000)
        anim1.setEasingCurve(QtCore.QEasingCurve.InOutCubic)  # type: ignore [attr-defined]

        anim2 = QtCore.QPropertyAnimation(self.effect, b"strength")
        anim2.setStartValue(1)
        anim2.setEndValue(0)
        anim2.setDuration(1000)
        anim2.setEasingCurve(QtCore.QEasingCurve.InOutCubic)  # type: ignore [attr-defined]

        anims.setLoopCount(30)
        anims.addAnimation(anim1)
        anims.addAnimation(anim2)

        self.animation = anims

    def set_stylesheet_big(self) -> None:
        self.setStyleSheet(
            """
            QToolButton {
                background-color: transparent;
                border: 1px solid transparent;
                margin: 0; margin-top: 6px;
                padding: 0.3em 0.5em;
                border-radius: 6px;
                font-weight: 600; font-size: 9pt;
                color: #768390;
            }
            QToolButton:hover {
                background-color: rgba(192, 57, 43, 0.18);
                color: #ff8070;
            }
            QToolButton:checked {
                background-color: rgba(192, 57, 43, 0.18);
                border: 1px solid rgba(192, 57, 43, 0.5);
                color: #ff8070;
                font-weight: 600; font-size: 9pt;
            }
        """
        )
        self.refresh_text()

    def set_stylesheet_small(self) -> None:
        self.setStyleSheet(
            """
            QToolButton {
                background-color: transparent;
                border: 1px solid transparent;
                margin: 0; margin-top: 6px;
                padding: 0.3em 0.5em;
                border-radius: 6px;
                font-weight: 600; font-size: 8pt;
                color: #768390;
            }
            QToolButton:hover {
                background-color: rgba(192, 57, 43, 0.18);
                color: #ff8070;
            }
            QToolButton:checked {
                background-color: rgba(192, 57, 43, 0.18);
                border: 1px solid rgba(192, 57, 43, 0.5);
                color: #ff8070;
                font-weight: 600; font-size: 8pt;
            }
        """
        )
        self.refresh_text()

    def start_touch(self) -> None:
        self.animation.start()
        self.setToolTip(translate("DeviceButton", "touch your Nitrokey 3"))

    def stop_touch(self) -> None:
        self.animation.stop()
        self.setToolTip(self.device_tooltip)
        self.effect.setStrength(0)

    def fold(self) -> None:
        self.folded = True
        self.setMinimumWidth(FOLDED_WIDTH)
        self.setMaximumWidth(FOLDED_WIDTH)
        self.setIconSize(QtCore.QSize(FOLDED_ICON_SIZE, FOLDED_ICON_SIZE))
        self.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.refresh_text()

    def unfold(self) -> None:
        self.folded = False
        self.setChecked(False)
        self.setMinimumWidth(UNFOLDED_WIDTH)
        self.setMaximumWidth(UNFOLDED_WIDTH)
        self.setIconSize(QtCore.QSize(UNFOLDED_ICON_SIZE, UNFOLDED_ICON_SIZE))
        self.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.refresh_text()

    def refresh_text(self) -> None:
        label = self.data.display_label
        if self.data.is_bootloader:
            text = "BL" if self.folded else self.data.name
        elif not label:
            text = self.data.uuid_prefix if self.folded else self.data.name.replace(": ", "\n")
        elif self.folded:
            text = "\n".join(self.wrap(label, FOLDED_LABEL_LINES))
        else:
            text = "\n".join(self.wrap(label, UNFOLDED_LABEL_LINES) + [self.data.uuid_prefix])
        # a single "&" would be taken as a keyboard shortcut marker
        self.setText(text.replace("&", "&&"))

        if label:
            self.device_tooltip = f"<p>{html.escape(label)}<br>{html.escape(self.data.name)}</p>"
        else:
            self.device_tooltip = self.data.name
        self.setToolTip(self.device_tooltip)

    def text_width(self) -> int:
        self.ensurePolished()
        padding = int(self.fontMetrics().height() * 0.5 + 0.5)
        width = (FOLDED_WIDTH if self.folded else UNFOLDED_WIDTH) - 2 * (padding + 1)
        if not self.folded:
            width -= UNFOLDED_ICON_SIZE + ICON_SPACING
        return width

    def wrap(self, label: str, max_lines: int) -> list[str]:
        width = self.text_width()
        lines: list[str] = []
        rest = label
        while len(lines) < max_lines - 1 and not self.fits(rest, width):
            end = self.line_end(rest, width)
            lines.append(rest[:end].strip())
            rest = rest[end:].strip()
        lines.append(self.elide(rest, width))
        return lines

    def fits(self, text: str, width: int) -> bool:
        layout = QtGui.QTextLayout(text.replace("&", "&&"), self.font())
        option = QtGui.QTextOption()
        option.setWrapMode(QtGui.QTextOption.WrapMode.ManualWrap)
        option.setTextDirection(self.layoutDirection())
        layout.setTextOption(option)
        layout.beginLayout()
        line = layout.createLine()
        natural = 0.0
        if line.isValid():
            line.setLineWidth(1_000_000)
            natural = line.naturalTextWidth()
        layout.endLayout()
        return natural <= width

    def line_end(self, text: str, width: int) -> int:
        graphemes = self.boundaries(text, QtCore.QTextBoundaryFinder.BoundaryType.Grapheme)
        words = self.boundaries(text, QtCore.QTextBoundaryFinder.BoundaryType.Line)
        for ends in ([end for end in words if end in graphemes], graphemes):
            fitting = [end for end in ends if end > 0 and self.fits(text[:end].rstrip(), width)]
            if fitting:
                return max(fitting)
        return graphemes[1]

    @staticmethod
    def boundaries(text: str, kind: QtCore.QTextBoundaryFinder.BoundaryType) -> list[int]:
        index = {}
        units = 0
        for i, char in enumerate(text):
            index[units] = i
            units += 2 if ord(char) > 0xFFFF else 1
        index[units] = len(text)

        finder = QtCore.QTextBoundaryFinder(kind, text)
        positions = [0]
        while (position := finder.toNextBoundary()) != -1:
            positions.append(index[position])
        return positions

    def elide(self, text: str, width: int) -> str:
        elided = text
        limit = width
        while limit > 0 and not self.fits(elided, width):
            elided = self.fontMetrics().elidedText(text, QtCore.Qt.TextElideMode.ElideRight, limit)
            limit -= 1
        return elided
