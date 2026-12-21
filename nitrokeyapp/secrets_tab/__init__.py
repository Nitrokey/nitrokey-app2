import binascii
import json
import logging
import string
from base64 import b32decode, b32encode
from collections.abc import Callable
from datetime import datetime, timedelta
from enum import Enum
from secrets import choice, token_bytes

from PySide6.QtCore import QEvent, QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication, QKeyEvent, QKeySequence, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidgetItem,
    QMessageBox,
    QSpinBox,
    QWidget,
)

from nitrokeyapp.common_ui import CommonUi
from nitrokeyapp.device_data import DeviceData
from nitrokeyapp.i18n import translate
from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn
from nitrokeyapp.worker import Worker

from .data import Credential, OtherKind, OtpData, OtpKind
from .export_import_ui import ExportImportAction, open_export_import_ui
from .worker import SecretsWorker

# TODO:
# - handle expired OTP
# - confirm new PIN


logger = logging.getLogger(__name__)


def algorithm_tooltips() -> dict[str, str]:
    return {
        "Password only": translate("Passwords", "Stores only username, password and comment"),
        "TOTP": translate("Passwords", "Code that changes every 30 seconds, the usual website 2FA"),
        "HOTP": translate(
            "Passwords", "Code that changes on each use, only if the service asks for HOTP"
        ),
        "HMAC": translate(
            "Passwords",
            "Challenge-response for tools like KeePassXC, needs a 32-character Base32 secret",
        ),
        "REVERSE_HOTP": translate(
            "Passwords", "The Nitrokey verifies the code instead of generating it"
        ),
    }


class GeneratorRow(QWidget):
    """Generator options that adapt to the available width.

    In the narrow (default) view the options spread out evenly to fill the whole
    row. In the wide (full-screen) view they group together on the left, aligned
    under the field they belong to, with the free space collected on the right.

    A row whose options are narrow enough to sit under the field at any width
    has no use for the spread and can ask for the grouped layout throughout by
    passing bunch_width=0.
    """

    _BUNCH_WIDTH = 700
    _BUNCH_GAP = 28

    def __init__(
        self, items: list[QWidget], indent_source: QWidget, bunch_width: int | None = None
    ) -> None:
        super().__init__()
        self._items = items
        self._indent_source = indent_source
        self._bunch_width = self._BUNCH_WIDTH if bunch_width is None else bunch_width
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._bunched: bool | None = None
        self._indent = 0
        self._relayout(self.width() >= self._bunch_width)

    def _indent_for(self, bunched: bool) -> int:
        if not bunched:
            return 0
        return max(self._indent_source.x() - self.x(), 0)

    def _relayout(self, bunched: bool) -> None:
        self._bunched = bunched
        self._indent = self._indent_for(bunched)
        while self._layout.count():
            self._layout.takeAt(0)
        if bunched:
            if self._indent:
                self._layout.addSpacing(self._indent)
            for index, item in enumerate(self._items):
                if index:
                    self._layout.addSpacing(self._BUNCH_GAP)
                self._layout.addWidget(item)
            self._layout.addStretch()
        else:
            for index, item in enumerate(self._items):
                self._layout.addWidget(item)
                if index < len(self._items) - 1:
                    self._layout.addStretch()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        bunched = self.width() >= self._bunch_width
        if bunched != self._bunched or self._indent_for(bunched) != self._indent:
            self._relayout(bunched)


CLIPBOARD_CLEAR_TIMEOUT_MS = 10_000

HMAC_SECRET_BYTES = 20
HMAC_SECRET_CHARS = 32


def parse_base32(s: str) -> bytes:
    n = len(s) % 8
    if n:
        s += (8 - n) * "="
    return b32decode(s, casefold=True)


def is_base32(s: str) -> bool:
    try:
        parse_base32(s)
        return True
    except binascii.Error:
        return False


class SecretsTabState(Enum):
    Initial = 0
    ShowCred = 1
    AddCred = 2
    EditCred = 3

    NotAvailable = 99


class SecretsTab(QtUtilsMixIn, QWidget):
    # standard UI
    busy_state_changed = Signal(bool)
    error = Signal(str, Exception)
    start_touch = Signal()
    stop_touch = Signal()

    # worker triggers
    trigger_add_credential = Signal(DeviceData, Credential, bytes)
    trigger_check_device = Signal(DeviceData)
    trigger_delete_credential = Signal(DeviceData, Credential)
    trigger_generate_otp = Signal(DeviceData, Credential)
    trigger_refresh_credentials = Signal(DeviceData, bool)
    trigger_get_credential = Signal(DeviceData, Credential)
    trigger_edit_credential = Signal(DeviceData, Credential, bytes, bytes)
    trigger_backup_credential = Signal(DeviceData, bool, bool)
    trigger_restore_credential = Signal(DeviceData, str, str)

    def __init__(self, parent: QWidget) -> None:
        QWidget.__init__(self, parent)
        QtUtilsMixIn.__init__(self)

        self.common_ui = CommonUi()

        self.worker_thread = QThread()
        self._worker = SecretsWorker(self.common_ui, parent)
        self._worker.moveToThread(self.worker_thread)
        self.worker_thread.start()

        self.trigger_add_credential.connect(self._worker.add_credential)
        self.trigger_check_device.connect(self._worker.check_device)
        self.trigger_delete_credential.connect(self._worker.delete_credential)
        self.trigger_generate_otp.connect(self._worker.generate_otp)
        self.trigger_refresh_credentials.connect(self._worker.refresh_credentials)
        self.trigger_get_credential.connect(self._worker.get_credential)
        self.trigger_edit_credential.connect(self._worker.edit_credential)
        self.trigger_backup_credential.connect(self._worker.backup_credential)
        self.trigger_restore_credential.connect(self._worker.restore_credential)

        self._worker.pin_cache.pin_cleared.connect(self.common_ui.info.pin_cleared)
        self._worker.pin_cache.pin_cleared.connect(lambda: self.uncheck_checkbox(True))
        self._worker.credential_bkp.connect(self.save_credential_backup)
        self._worker.credential_restore.connect(self.on_credential_restored)

        self._worker.pin_cache.pin_cached.connect(self.common_ui.info.pin_cached)
        self.common_ui.info.pin_pressed.connect(self._worker.pin_cache.clear)

        self._worker.credential_added.connect(self.credential_added)
        self._worker.credential_deleted.connect(self.credential_deleted)
        self._worker.credentials_listed.connect(self.credentials_listed)
        self._worker.credential_edited.connect(self.credential_edited)
        self._worker.device_checked.connect(self.device_checked)
        self._worker.otp_generated.connect(self.otp_generated)
        self._worker.uncheck_checkbox.connect(self.uncheck_checkbox)

        self._worker.received_credential.connect(self.handle_receive_credential)
        self.next_credential_receiver: Callable[[Credential], None] | None = None

        self.data: DeviceData | None = None
        self.active_credential: Credential | None = None

        self.period: int = 0
        self.otp_timeout: datetime | None = None
        self.otp_timer = QTimer()
        self.otp_timer.timeout.connect(self.update_otp_timeout)
        self.otp_timer.setInterval(1000)

        self.clipboard = QGuiApplication.clipboard()
        self.originalText = self.clipboard.text()
        self.backup_content: str = ""
        self._check_generation = 0

        # self.ui === self -> this tricks mypy due to monkey-patching self
        self.ui = self.load_ui("secrets_tab.ui", self)
        self.setup_algorithm_selector()

        icon_copy = self.get_qicon("content_copy.svg")
        self.icon_copy = icon_copy
        icon_refresh = self.get_qicon("OTP_generate.svg")
        icon_edit = self.get_qicon("edit.svg")
        icon_visibility = self.get_qicon("visibility_off.svg")
        icon_generate = self.get_qicon("refresh.svg")

        loc = QLineEdit.ActionPosition.TrailingPosition
        self.action_username_copy = self.ui.username.addAction(icon_copy, loc)
        self.action_username_copy.triggered.connect(
            lambda: self.act_copy_line_edit(self.ui.username)
        )

        self.action_password_copy = self.ui.password.addAction(icon_copy, loc)
        self.action_password_copy.triggered.connect(
            lambda: self.act_copy_line_edit(self.ui.password)
        )

        self.action_password_show = self.ui.password.addAction(icon_visibility, loc)
        self.action_password_show.triggered.connect(self.act_password_show)

        self.action_password_generate = self.ui.password.addAction(icon_generate, loc)
        self.action_password_generate.triggered.connect(self.act_toggle_password_gen)
        self.action_password_generate.setToolTip(translate("Passwords", "Generate random password"))

        self._pw_gen_widget = self._create_password_gen_widget()
        self._pw_gen_widget.hide()
        form = self.ui.password.parentWidget().layout()
        assert isinstance(form, QFormLayout)
        pw_row = form.getWidgetPosition(self.ui.password)[0]  # type: ignore[index]
        form.insertRow(pw_row + 1, self._pw_gen_widget)

        self.action_comment_copy = self.ui.comment.addAction(icon_copy, loc)
        self.action_comment_copy.triggered.connect(lambda: self.act_copy_line_edit(self.ui.comment))

        self.action_otp_copy = self.ui.otp.addAction(icon_copy, loc)
        self.action_otp_copy.triggered.connect(lambda: self.act_copy_line_edit(self.ui.otp))

        self.action_otp_gen = self.ui.otp.addAction(icon_refresh, loc)
        self.action_otp_gen.triggered.connect(self.generate_otp)

        self.action_otp_edit = self.ui.otp.addAction(icon_edit, loc)
        self.action_otp_edit.triggered.connect(self.act_enable_otp_edit)

        self.action_hmac_gen = self.ui.otp.addAction(icon_generate, loc)
        self.action_hmac_gen.triggered.connect(self.act_toggle_hmac_gen)
        self.action_hmac_gen.setToolTip(translate("Passwords", "Generate random HMAC secret"))

        self._hmac_gen_widget = self._create_hmac_gen_widget()
        self._hmac_gen_widget.hide()
        otp_row = form.getWidgetPosition(self.ui.otp)[0]  # type: ignore[index]
        form.insertRow(otp_row + 1, self._hmac_gen_widget)

        self._pin_label_column(form)

        self._wheel_guarded: list[QWidget] = [self.ui.select_algorithm, self._pw_gen_length]
        for guarded in self._wheel_guarded:
            guarded.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            guarded.installEventFilter(self)

        self._gen_rows: dict[QLineEdit, QWidget] = {
            self.ui.password: self._pw_gen_widget,
            self.ui.otp: self._hmac_gen_widget,
        }
        qapp = QApplication.instance()
        if isinstance(qapp, QApplication):
            qapp.focusChanged.connect(self.act_focus_changed)

        self.line_actions = [
            self.action_username_copy,
            self.action_password_copy,
            self.action_password_show,
            self.action_password_generate,
            self.action_comment_copy,
            self.action_otp_copy,
            self.action_otp_edit,
            self.action_otp_gen,
            self.action_hmac_gen,
        ]
        self.line2copy_action = {
            self.ui.username: self.action_username_copy,
            self.ui.password: self.action_password_copy,
            self.ui.comment: self.action_comment_copy,
            self.ui.otp: self.action_otp_copy,
        }

        for field in self.line2copy_action:
            field.installEventFilter(self)

        self._clipboard_expected: dict[QLineEdit, str] = {}
        self._clipboard_timers: dict[QLineEdit, QTimer] = {}
        for field in self.line2copy_action:
            timer = QTimer(self)
            timer.setSingleShot(True)
            timer.setInterval(CLIPBOARD_CLEAR_TIMEOUT_MS)
            timer.timeout.connect(lambda f=field: self._clear_clipboard_for_field(f))
            self._clipboard_timers[field] = timer

        self.refresh_icons()

        self.ui.btn_add.pressed.connect(self.add_new_credential)
        self.ui.btn_backup.pressed.connect(self.backup_credentials)
        self.ui.btn_restore.pressed.connect(self.restore_credentials)
        self.ui.btn_abort.pressed.connect(lambda: self.show_secrets(True))
        self.ui.btn_save.pressed.connect(self.save_credential)
        self.ui.btn_edit.pressed.connect(self.prepare_edit_credential)

        self.ui.uri.textChanged.connect(self.check_credential)
        self.ui.name.textChanged.connect(self.check_credential)
        self.ui.username.textChanged.connect(self.check_credential)
        self.ui.password.textChanged.connect(self.check_credential)
        self.ui.otp.textChanged.connect(self.check_credential)
        self.ui.select_algorithm.currentIndexChanged.connect(self.check_credential)
        self.ui.select_algorithm.currentIndexChanged.connect(self.update_algorithm_tooltips)
        self.ui.comment.textChanged.connect(self.check_credential)

        self.ui.btn_refresh.pressed.connect(self.refresh_credential_list)
        self.ui.is_protected.stateChanged.connect(self.refresh_credential_list)
        self.ui.secrets_list.currentItemChanged.connect(self.credential_changed)
        self.ui.secrets_list.itemClicked.connect(self.credential_clicked)

        self.ui.btn_delete.pressed.connect(self.delete_credential)

        self.update_algorithm_tooltips()

        self.reset()

    @property
    def title(self) -> str:
        return translate("Passwords", "Passwords")

    @property
    def widget(self) -> QWidget:
        return self.ui

    @property
    def worker(self) -> Worker | None:
        return self._worker

    def reset(self) -> None:
        self.data = None
        self.active_credential = None

        self.reset_ui()

    @Slot()
    def invalidate(self) -> None:
        """Drop cached credentials so the next refresh reloads from the device.

        Used after an external change to the passwords app (e.g. a factory
        reset from the Settings tab) that this tab cannot observe directly.
        """
        self.active_credential = None
        self._worker.pin_cache.clear()
        self.data = None
        self.reset_ui()

    def reset_ui(self) -> None:
        self.ui.secrets_list.clear()

        self.show_secrets(True)

    def show_secrets(self, show: bool) -> None:
        self.ui.page_empty.hide()
        self.ui.page_compatible.setVisible(show)
        self.ui.page_incompatible.setVisible(not show)
        self.hide_credential()

    def refresh(self, data: DeviceData, force: bool = False) -> None:
        if data == self.data and not force:
            return
        self.data = data
        self._worker.pin_cache.clear()

        self.reset_ui()
        self.trigger_check_device.emit(self.data)

    @Slot(bool)
    def device_checked(self, compatible: bool) -> None:
        self.show_secrets(compatible)
        if compatible:
            self.refresh_credential_list()

    @Slot()
    def refresh_credential_list(self) -> None:
        assert self.data

        if not self.active_credential:
            current = self.get_current_credential()
            if current:
                self.active_credential = current

        pin_protected = self.ui.is_protected.isChecked()

        self.trigger_refresh_credentials.emit(self.data, pin_protected)

    @Slot(Credential)
    def credential_added(self, credential: Credential) -> None:
        self.active_credential = credential
        if credential.protected:
            self.ui.is_protected.setChecked(True)

        self.refresh_credential_list()

    @Slot(Credential)
    def credential_deleted(self, credential: Credential) -> None:
        self.active_credential = None
        self.refresh_credential_list()

    @Slot(Credential)
    def credential_edited(self, credential: Credential) -> None:
        self.active_credential = credential
        self.refresh_credential_list()

    @Slot(list)
    def credentials_listed(self, credentials: list[Credential]) -> None:
        self.reset_ui()

        active_item = None
        for credential in credentials:
            item = self.add_credential(credential)
            if self.active_credential and credential.id == self.active_credential.id:
                active_item = item
        self.ui.secrets_list.sortItems()
        if active_item:
            self.ui.secrets_list.setCurrentItem(active_item)

    @Slot(OtpData)
    def otp_generated(self, data: OtpData) -> None:
        self.ui.otp.setText(data.otp)
        self.common_ui.info.info.emit(translate("Passwords", "Secret is generated"))

        if data.validity:
            start, end = data.validity
            period = int((end - start).total_seconds())
            self.period = period
            self.ui.otp_timeout_progress.setMaximum(period)
            self.otp_timeout = end
            self.otp_timer.start()
            self.update_otp_timeout()

        self.ui.otp_timeout_progress.setVisible(data.validity is not None)
        self.ui.otp.show()

    @Slot()
    def backup_credentials(self) -> None:
        if not self.data:
            return
        self._open_export_import(
            ExportImportAction.EXPORT, translate("Passwords", "Export passwords")
        )

    @Slot(str)
    def save_credential_backup(self, credential_list_formatted: str) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            translate("Passwords", "Export Passwords"),
            "credential_export.json",
            translate("Passwords", "JSON Files (*.json)"),
        )
        if path:
            with open(path, "w") as f:
                f.write(credential_list_formatted)

    @Slot()
    def restore_credentials(self) -> None:
        if not self.data:
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            translate("Passwords", "Import Passwords"),
            "",
            translate("Passwords", "JSON Files (*.json)"),
        )
        if not path:
            return
        with open(path, "r") as f:
            self.backup_content = f.read()
        self._open_export_import(
            ExportImportAction.IMPORT,
            translate("Passwords", "Import passwords from {path}").format(path=path),
        )

    @Slot()
    def on_credential_restored(self) -> None:
        self.refresh_credential_list()

    def add_credential(self, credential: Credential) -> QListWidgetItem:
        icon = "lock" if credential.protected else "lock_open"
        item = QListWidgetItem(credential.name)
        item.setIcon(self.get_qicon(f"{icon}.svg"))
        item.setData(Qt.ItemDataRole.UserRole, credential)
        self.ui.secrets_list.addItem(item)
        return item

    def get_credential(self, item: QListWidgetItem) -> Credential:
        data = item.data(Qt.ItemDataRole.UserRole)
        assert isinstance(data, Credential)
        return data

    def get_current_credential(self) -> Credential | None:
        item = self.ui.secrets_list.currentItem()
        if not item:
            return None
        return self.get_credential(item)

    @Slot()
    def prepare_edit_credential(self) -> None:
        self.next_credential_receiver = self.edit_credential
        credential = self.active_credential
        self.trigger_get_credential.emit(self.data, credential)

    @Slot(Credential)
    def handle_receive_credential(self, credential: Credential) -> None:
        if self.next_credential_receiver:
            self.next_credential_receiver(credential)
            self.next_credential_receiver = None

    @Slot(Credential)
    def show_credential(self, credential: Credential) -> None:
        self.active_credential = credential

        # cache loaded credential into original credential in ListView
        item = self.ui.secrets_list.currentItem()
        if item is None:
            self.ui.credential_empty.show()
            self.ui.credential_show.hide()
            self.ui.btn_abort.hide()
            self.ui.btn_save.hide()
            self.ui.btn_delete.hide()
            self.ui.btn_edit.hide()
            return

        item.setData(Qt.ItemDataRole.UserRole, credential)

        self.set_password_show(show=False)
        for action in self.line_actions:
            action.setVisible(True)
        self.action_password_generate.setVisible(False)
        self._pw_gen_widget.hide()
        self._hmac_gen_widget.hide()
        self.hide_uri()

        self.ui.credential_empty.hide()
        self.ui.credential_show.show()

        self.ui.btn_abort.hide()
        self.ui.btn_save.hide()
        self.ui.btn_delete.hide()
        self.ui.btn_edit.show()

        self.ui.name.hide()
        self.ui.name_label.show()
        self.ui.name.setText(credential.name)
        self.ui.name_label.setText(credential.name)

        if credential.login:
            self.ui.username.setText(credential.login.decode(errors="replace"))
            self.action_username_copy.setEnabled(True)
        else:
            self.ui.username.clear()
            self.action_username_copy.setEnabled(False)

        if credential.password:
            self.ui.password.setText(credential.password.decode(errors="replace"))
            self.action_password_copy.setEnabled(True)
            self.action_password_show.setEnabled(True)
        else:
            self.ui.password.clear()
            self.action_password_copy.setEnabled(False)
            self.action_password_show.setEnabled(False)

        if credential.comment:
            self.ui.comment.setText(credential.comment.decode(errors="replace"))
            self.action_comment_copy.setEnabled(True)
        else:
            self.ui.comment.clear()
            self.action_comment_copy.setEnabled(False)

        self.ui.name.setReadOnly(True)
        self.ui.uri.setReadOnly(True)
        self.ui.username.setReadOnly(True)
        self.ui.password.setReadOnly(True)
        self.ui.comment.setReadOnly(True)

        self.ui.is_pin_protected.setChecked(credential.protected)
        self.ui.is_touch_protected.setChecked(credential.touch_required)

        self.ui.is_pin_protected.setEnabled(False)
        self.ui.is_touch_protected.setEnabled(False)

        self.hide_hmac_view()

        self.hide_otp()
        self.ui.algorithm_tab.setCurrentIndex(1)

        if credential.otp or credential.other:
            self.ui.algorithm_tab.show()
            self.ui.algorithm_edit.hide()
            self.ui.algorithm_show.show()
            self.action_hmac_gen.setVisible(False)

            self.ui.otp.show()
            self.ui.otp.setReadOnly(True)
            self.ui.algorithm.setText(str(credential.otp or credential.other) + ":")
            self.ui.otp.setPlaceholderText(translate("Passwords", "<hidden>"))

            if credential.otp:
                self.action_otp_copy.setVisible(True)
                self.action_otp_gen.setVisible(True)
            else:
                self.action_otp_copy.setVisible(False)
                self.action_otp_gen.setVisible(False)

            algo = str(credential.other)
            if algo == "HMAC":
                self.show_hmac_view()
            else:
                self.hide_hmac_view()

            self.action_otp_edit.setVisible(False)
        else:
            self.ui.algorithm_tab.hide()
            self.ui.algorithm_show.hide()
            self.ui.otp.hide()

    @Slot(Credential)
    def edit_credential(self, credential: Credential) -> None:
        item = self.ui.secrets_list.currentItem()
        item.setData(Qt.ItemDataRole.UserRole, credential)
        self.active_credential = credential

        self.ui.credential_empty.hide()
        self.ui.credential_show.show()

        self.ui.btn_abort.show()
        self.ui.btn_save.show()
        self.ui.btn_delete.show()
        self.ui.btn_edit.hide()

        self.set_password_show(show=False)
        for action in self.line_actions:
            action.setVisible(False)

        self.action_password_show.setEnabled(True)
        self.action_password_generate.setVisible(True)
        self.action_password_generate.setEnabled(True)
        self._pw_gen_widget.hide()
        self._hmac_gen_widget.hide()

        self.ui.name.show()
        self.ui.name_label.hide()
        self.ui.name.setText(credential.name)

        if credential.login:
            self.ui.username.setText(credential.login.decode(errors="replace"))
        else:
            self.ui.username.clear()

        if credential.password:
            self.ui.password.setText(credential.password.decode(errors="replace"))
        else:
            self.ui.password.clear()

        if credential.comment:
            self.ui.comment.setText(credential.comment.decode(errors="replace"))
        else:
            self.ui.comment.clear()
        self.ui.name.setReadOnly(False)
        self.ui.uri.setReadOnly(False)
        self.ui.username.setReadOnly(False)
        self.ui.password.setReadOnly(False)
        self.ui.comment.setReadOnly(False)

        self.ui.is_pin_protected.setChecked(credential.protected)
        self.ui.is_touch_protected.setChecked(credential.touch_required)

        self.ui.is_pin_protected.setEnabled(False)
        self.ui.is_touch_protected.setEnabled(True)

        self.hide_otp()

        self.ui.algorithm_tab.show()
        self.ui.algorithm_tab.setCurrentIndex(0)
        self.ui.select_algorithm.setMaxCount(3)
        self.update_algorithm_tooltips()
        self.ui.algorithm_show.hide()
        self.ui.algorithm_edit.show()
        self.ui.select_algorithm.show()
        self.ui.otp.show()

        # already existing otp requires confirmation to change
        if credential.otp or credential.other:
            self.ui.otp.setReadOnly(True)

            self._select_algorithm_by_id(str(credential.otp or credential.other))
            self.ui.select_algorithm.setEnabled(False)
            self.action_hmac_gen.setVisible(False)

            self.action_otp_copy.setVisible(False)
            self.action_otp_gen.setVisible(False)
            if credential.otp:
                self.action_otp_edit.setVisible(True)
                self.ui.otp.setPlaceholderText(translate("Passwords", "<hidden - click to edit>"))
            else:
                self.ui.algorithm_show.show()
                self.ui.algorithm_edit.hide()
                self.ui.algorithm.setText(str(credential.otp or credential.other) + ":")
                self.ui.algorithm.setToolTip(
                    algorithm_tooltips().get(str(credential.otp or credential.other), "")
                )
                self.action_otp_edit.setVisible(False)
                self.ui.otp.setPlaceholderText(translate("Passwords", "<cannot edit>"))

        # no otp there, just offer it as in add
        else:
            self.ui.otp.clear()
            self.ui.otp.setReadOnly(False)
            self.ui.otp.setPlaceholderText(translate("Passwords", "<empty>"))
            self._select_algorithm_by_id("Password only")
            self.ui.select_algorithm.setEnabled(True)

        self.check_credential()

        if credential.other == OtherKind.HMAC:
            self.show_hmac_view()
        else:
            self.hide_hmac_view()

    def act_enable_otp_edit(self) -> None:
        assert self.active_credential
        self.active_credential.new_secret = True

        self.ui.otp.setReadOnly(False)
        self.ui.select_algorithm.setEnabled(True)
        self.ui.otp.setPlaceholderText(translate("Passwords", "<empty>"))
        self.ui.otp.clear()

        self.check_credential()

    def show_uri(self) -> None:
        self.ui.uri_label.show()
        self.ui.uri.setText("")
        self.ui.uri.setReadOnly(False)
        self.ui.uri.show()

    def hide_uri(self) -> None:
        self.ui.uri_label.hide()
        self.ui.uri.setText("")
        self.ui.uri.setReadOnly(True)
        self.ui.uri.hide()

    @Slot()
    def add_new_credential(self) -> None:
        if not self.data:
            return

        self.active_credential = None

        self.ui.credential_empty.hide()
        self.ui.credential_show.show()
        self.show_uri()
        self.set_password_show(show=False)
        for action in self.line_actions:
            action.setVisible(False)
        self.action_password_show.setVisible(True)
        self.action_password_show.setEnabled(True)
        self.action_password_generate.setVisible(True)
        self.action_password_generate.setEnabled(True)
        self._pw_gen_widget.hide()
        self._hmac_gen_widget.hide()

        self.ui.name.show()
        self.ui.name_label.hide()
        self.ui.name.clear()

        self.ui.otp.clear()
        self.ui.otp.setPlaceholderText(translate("Passwords", "<empty>"))
        self.ui.username.clear()
        self.ui.password.clear()
        self.ui.comment.clear()

        self.ui.name.setReadOnly(False)
        self.ui.otp.setReadOnly(False)
        self.ui.username.setReadOnly(False)
        self.ui.password.setReadOnly(False)
        self.ui.comment.setReadOnly(False)

        self.ui.is_pin_protected.setChecked(False)
        self.ui.is_touch_protected.setChecked(False)

        self.ui.is_pin_protected.setEnabled(True)
        self.ui.is_touch_protected.setEnabled(True)

        self.hide_otp()
        self.ui.otp.show()
        self.ui.otp.setReadOnly(False)

        self.ui.algorithm_tab.show()
        self.ui.select_algorithm.setMaxCount(4)
        self.ui.select_algorithm.addItem("HMAC", "HMAC")
        self.update_algorithm_tooltips()
        self.ui.algorithm_tab.setCurrentIndex(0)
        self.ui.algorithm_edit.show()
        self.ui.algorithm_show.hide()

        self.ui.select_algorithm.show()
        self._select_algorithm_by_id("Password only")
        self.ui.select_algorithm.setEnabled(True)
        self.action_hmac_gen.setVisible(False)

        self.ui.btn_abort.show()
        self.ui.btn_delete.hide()
        self.ui.btn_edit.hide()
        self.ui.btn_save.show()

        self.check_credential()

    def setup_algorithm_selector(self) -> None:
        combo = self.ui.select_algorithm
        # The designer entries are stable identifiers, not translated input.
        # Store them separately from the visible label.
        for index in range(combo.count()):
            identifier = combo.itemText(index)
            combo.setItemData(index, identifier)
            if identifier == "Password only":
                combo.setItemText(index, translate("Passwords", "Password only"))

    def _select_algorithm_by_id(self, identifier: str) -> None:
        combo = self.ui.select_algorithm
        index = combo.findData(identifier)
        if index >= 0:
            combo.setCurrentIndex(index)

    def update_algorithm_tooltips(self) -> None:
        """(Re)apply the descriptions of the credential-kind selector.

        Every entry gets its own tooltip in the dropdown, and the selector
        itself describes whatever is currently picked. The entry list is
        rebuilt whenever HMAC is added or dropped, so the item data has to be
        set again each time.
        """
        combo = self.ui.select_algorithm
        tooltips = algorithm_tooltips()
        for idx in range(combo.count()):
            tooltip = tooltips.get(combo.itemData(idx))
            if tooltip:
                combo.setItemData(idx, tooltip, Qt.ItemDataRole.ToolTipRole)

        combo.setToolTip(tooltips.get(combo.currentData(), ""))

    @Slot()
    def check_credential(self) -> None:
        self._check_generation += 1
        generation = self._check_generation

        self.common_ui.info.info.emit("")

        tool_Tip = translate("Passwords", "Credential cannot be saved:")
        can_save = True
        check_secret = self.ui.otp.text().replace(" ", "").replace("-", "")

        name_len = len(str.encode(self.ui.name.text()))
        username_len = len(str.encode(self.ui.username.text()))
        password_len = len(str.encode(self.ui.password.text()))
        comment_len = len(str.encode(self.ui.comment.text()))

        algo = self.ui.select_algorithm.currentData()

        if len(self.ui.uri.text()) > 9:
            can_save = True
        else:
            if len(self.ui.name.text()) < 3:
                can_save = False
            if len(self.ui.name.text()) == 0:
                self.common_ui.info.info.emit(translate("Passwords", "Enter a Credential Name"))
                tool_Tip = tool_Tip + translate("Passwords", "\n- Enter a Credential Name")
            if len(self.ui.name.text()) >= 1 and len(self.ui.name.text()) < 3:
                self.common_ui.info.info.emit(
                    translate("Passwords", "Credential Name is too short")
                )
                tool_Tip = tool_Tip + translate("Passwords", "\n- Credential Name is too short")
            if name_len >= 128:
                can_save = False
                self.common_ui.info.info.emit(translate("Passwords", "Credential Name is too long"))
                tool_Tip = tool_Tip + translate("Passwords", "\n- Credential Name is too long")

            if username_len >= 128:
                can_save = False
                self.common_ui.info.info.emit(translate("Passwords", "Username is too long"))
                tool_Tip = tool_Tip + translate("Passwords", "\n- Username is too long")

            if password_len >= 128:
                can_save = False
                self.common_ui.info.info.emit(translate("Passwords", "Password is too long"))
                tool_Tip = tool_Tip + translate("Passwords", "\n- Password is too long")

            if comment_len >= 128:
                can_save = False
                self.common_ui.info.info.emit(translate("Passwords", "Comment is too long"))
                tool_Tip = tool_Tip + translate("Passwords", "\n- Comment is too long")

        if self.ui.select_algorithm.isEnabled():
            if algo == "Password only":
                self.ui.otp.setReadOnly(True)
                self.ui.otp.setPlaceholderText(translate("Passwords", "OTP not configured"))
                self.hide_hmac_view()
            else:
                self.ui.otp.setReadOnly(False)
                self.ui.otp.setPlaceholderText(translate("Passwords", "<empty>"))

                if algo == "HMAC":
                    self.show_hmac_view()
                    if len(check_secret) != HMAC_SECRET_CHARS:
                        can_save = False
                        msg = translate(
                            "Passwords", "The HMAC-Secret is not {length} chars long"
                        ).format(length=HMAC_SECRET_CHARS)
                        self.common_ui.info.info.emit(msg)
                        tool_Tip = tool_Tip + f"\n- {msg}"
                else:
                    self.hide_hmac_view()

                if algo != "None" and len(check_secret) != len(check_secret.encode()):
                    can_save = False
                    self.common_ui.info.info.emit(
                        translate("Passwords", "Invalid character in Secret")
                    )
                    tool_Tip = tool_Tip + translate("Passwords", "\n- Invalid character in Secret")
                elif not is_base32(check_secret) and len(check_secret) > 1:
                    can_save = False
                    self.common_ui.info.info.emit(translate("Passwords", "Secret is not in Base32"))
                    tool_Tip = tool_Tip + translate("Passwords", "\n- Secret is not in Base32")

            if algo != "Password only" and len(check_secret) != len(check_secret.encode()):
                can_save = False
                self.common_ui.info.info.emit(translate("Passwords", "Invalid character in Secret"))
                tool_Tip = tool_Tip + translate("Passwords", "\n- Invalid character in Secret")
            elif not is_base32(check_secret) and len(check_secret) > 1:
                can_save = False
                self.common_ui.info.info.emit(translate("Passwords", "Secret is not valid Base32"))
                tool_Tip = tool_Tip + translate("Passwords", "\n- Secret is not valid Base32")

            if algo != "Password only" and len(check_secret) < 1:
                can_save = False
                self.common_ui.info.info.emit(translate("Passwords", "Enter a Secret"))
                tool_Tip = tool_Tip + translate("Passwords", "\n- Enter a Secret")

        if generation != self._check_generation:
            return

        self.ui.btn_save.setEnabled(can_save)
        if can_save:
            tool_Tip = translate("Passwords", "Credential Save")

        self.ui.btn_save.setToolTip(tool_Tip)

    def act_copy_line_edit(self, obj: QLineEdit) -> None:
        copied_text = obj.text()
        self.clipboard.setText(copied_text)
        self.common_ui.info.info.emit(translate("Passwords", "contents copied to clipboard"))
        self.line2copy_action[obj].setIcon(self.get_qicon("done.svg"))
        QTimer.singleShot(
            5000, lambda: self.line2copy_action[obj].setIcon(self.get_qicon("content_copy.svg"))
        )
        self._clipboard_expected[obj] = copied_text
        self._clipboard_timers[obj].start()

    def _clear_clipboard_for_field(self, field: QLineEdit) -> None:
        expected = self._clipboard_expected.pop(field, None)
        if expected is not None and self.clipboard.text() == expected:
            self.clipboard.clear()

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.Wheel
            and isinstance(obj, QWidget)
            and any(obj is guarded for guarded in self._wheel_guarded)
            and not obj.hasFocus()
        ):
            viewport = self._scrollable_viewport(obj)
            if viewport is not None:
                QApplication.sendEvent(viewport, event)
            return True
        if (
            event.type() == QEvent.Type.KeyPress
            and isinstance(obj, QLineEdit)
            and isinstance(event, QKeyEvent)
            and event.matches(QKeySequence.StandardKey.Copy)
        ):
            selected = obj.selectedText()
            if selected and obj in self._clipboard_timers:
                self._clipboard_expected[obj] = selected
                self._clipboard_timers[obj].start()
        return False

    @staticmethod
    def _scrollable_viewport(widget: QWidget) -> QWidget | None:
        """The viewport of the scroll area the widget sits in, if any."""
        parent = widget.parentWidget()
        while parent is not None:
            if isinstance(parent, QAbstractScrollArea):
                return parent.viewport()
            parent = parent.parentWidget()
        return None

    def refresh_icons(self) -> None:
        """re-resolve all themed icons, e.g. after a light/dark mode switch"""
        self.ui.btn_abort.setIcon(self.get_qicon("close.svg"))
        self.ui.btn_delete.setIcon(self.get_qicon("delete.svg"))
        self.ui.btn_edit.setIcon(self.get_qicon("edit.svg"))
        self.ui.btn_refresh.setIcon(self.get_qicon("refresh.svg"))
        self.ui.btn_backup.setIcon(self.get_qicon("export.svg"))
        self.ui.btn_restore.setIcon(self.get_qicon("import.svg"))
        self.update_password_action_sizes()

        icon_copy = self.get_qicon("content_copy.svg")
        self.action_username_copy.setIcon(icon_copy)
        self.action_password_copy.setIcon(icon_copy)
        self.action_comment_copy.setIcon(icon_copy)
        self.action_otp_copy.setIcon(icon_copy)
        self.action_otp_edit.setIcon(self.get_qicon("edit.svg"))
        self.action_hmac_gen.setIcon(self.get_qicon("refresh.svg"))

        shown = self.ui.password.echoMode() == QLineEdit.Normal  # type: ignore [attr-defined]
        self.set_password_show(shown)

    def update_password_action_sizes(self) -> None:
        """Reserve the same width for both columns, including translated labels."""
        buttons = (self.ui.btn_refresh, self.ui.btn_add, self.ui.btn_backup, self.ui.btn_restore)
        for button in buttons:
            button.ensurePolished()
        width = max(button.sizeHint().width() for button in buttons)
        grid = self.ui.findChild(QGridLayout, "password_action_grid")
        assert grid is not None
        for column in range(2):
            grid.setColumnMinimumWidth(column, width)

    def act_password_show(self) -> None:
        self.set_password_show(self.ui.password.echoMode() == QLineEdit.Password)  # type: ignore [attr-defined]

    def act_toggle_password_gen(self) -> None:
        self._pw_gen_widget.show()
        self.ui.password.setFocus()
        self.act_password_generate()

    def act_password_gen_setting_changed(self) -> None:
        if self._pw_gen_widget.isVisible():
            self.act_password_generate()

    def act_password_generate(self) -> None:
        alphabet = ""
        if self._pw_gen_letters.isChecked():
            alphabet += string.ascii_letters
        if self._pw_gen_digits.isChecked():
            alphabet += string.digits
        if self._pw_gen_punctuation.isChecked():
            alphabet += "!#$%&()*+,-.:;<=>?@[]^_{|}~"
        if not alphabet:
            self.common_ui.info.info.emit(
                translate("Passwords", "Select at least one character group to generate a password")
            )
            return
        password = "".join(choice(alphabet) for _ in range(self._pw_gen_length.value()))
        self.ui.password.setText(password)
        self.set_password_show(show=True)

    @Slot(QWidget, QWidget)
    def act_focus_changed(self, old: QWidget | None, new: QWidget | None) -> None:
        """Fold an open generator row away once the user works somewhere else.

        The row stays put while the focus is in its own field or on one of its
        own options; the trailing icons of a QLineEdit take no focus, so the
        generate button keeps working while the row is open.
        """
        if new is None:
            return
        for field, row in self._gen_rows.items():
            if row.isHidden():
                continue
            if new is not field and not row.isAncestorOf(new):
                row.hide()

    @staticmethod
    def _pin_label_column(form: QFormLayout) -> None:
        widgets = [
            item.widget()
            for row in range(form.rowCount())
            if (item := form.itemAt(row, QFormLayout.ItemRole.LabelRole)) is not None
            and item.widget() is not None
        ]
        if not widgets:
            return
        width = max(widget.sizeHint().width() for widget in widgets)
        for widget in widgets:
            widget.setMinimumWidth(width)

    def _create_password_gen_widget(self) -> QWidget:
        self._pw_gen_letters = QCheckBox(translate("Passwords", "Letters"))
        self._pw_gen_letters.setChecked(True)
        self._pw_gen_digits = QCheckBox(translate("Passwords", "Digits"))
        self._pw_gen_digits.setChecked(True)
        self._pw_gen_punctuation = QCheckBox(translate("Passwords", "Symbols"))
        self._pw_gen_punctuation.setChecked(True)

        self._pw_gen_length = QSpinBox()
        self._pw_gen_length.setRange(1, 64)
        self._pw_gen_length.setValue(20)
        self._pw_gen_length.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)

        self._pw_gen_letters.stateChanged.connect(self.act_password_gen_setting_changed)
        self._pw_gen_digits.stateChanged.connect(self.act_password_gen_setting_changed)
        self._pw_gen_punctuation.stateChanged.connect(self.act_password_gen_setting_changed)
        self._pw_gen_length.valueChanged.connect(self.act_password_gen_setting_changed)

        length_group = QWidget()
        length_group.setObjectName("pw_gen_length_group")
        length_group.setStyleSheet("QWidget#pw_gen_length_group { background: transparent; }")
        length_layout = QHBoxLayout(length_group)
        length_layout.setContentsMargins(0, 0, 0, 0)
        length_layout.addWidget(QLabel(translate("Passwords", "Length:")))
        length_layout.addWidget(self._pw_gen_length)

        return GeneratorRow(
            [length_group, self._pw_gen_letters, self._pw_gen_digits, self._pw_gen_punctuation],
            self.ui.password,
        )

    def act_toggle_hmac_gen(self) -> None:
        self._hmac_gen_widget.show()
        self.ui.otp.setFocus()
        self.generate_hmac()

    def _create_hmac_gen_widget(self) -> QWidget:
        """The password-generator options row, restated for an HMAC secret.

        Nothing in it can be changed: the slot takes a fixed HMAC_SECRET_BYTES
        byte key, and every one of those bytes is drawn at random, so the row
        only states the length the secret comes out at.
        """
        length_group = QWidget()
        length_group.setObjectName("hmac_gen_length_group")
        length_group.setStyleSheet("QWidget#hmac_gen_length_group { background: transparent; }")
        length_group.setToolTip(
            translate(
                "Passwords",
                "A challenge-response secret is a fixed {byte_count} bytes, which is "
                "exactly {char_count} Base32 characters.",
            ).format(byte_count=HMAC_SECRET_BYTES, char_count=HMAC_SECRET_CHARS)
        )
        length_layout = QHBoxLayout(length_group)
        length_layout.setContentsMargins(0, 0, 0, 0)
        length_layout.addWidget(QLabel(translate("Passwords", "Length:")))
        length_layout.addWidget(QLabel(str(HMAC_SECRET_CHARS)))

        return GeneratorRow([length_group], self.ui.otp, bunch_width=0)

    def set_password_show(self, show: bool = True) -> None:
        icon_show = self.get_qicon("visibility.svg")
        icon_hide = self.get_qicon("visibility_off.svg")
        icon = icon_show if show else icon_hide
        mode = QLineEdit.Normal if show else QLineEdit.Password  # type: ignore [attr-defined]
        self.ui.password.setEchoMode(mode)
        self.action_password_show.setIcon(icon)

    def hide_credential(self) -> None:
        self.ui.credential_empty.show()
        self.ui.credential_show.hide()

        self._pw_gen_widget.hide()
        self._hmac_gen_widget.hide()

        self.ui.btn_abort.hide()
        self.ui.btn_delete.hide()
        self.ui.btn_edit.hide()
        self.ui.btn_save.hide()

        self.ui.secrets_list.clearSelection()
        self.active_credential = None

    def show_hmac_view(self) -> None:
        name_hmac = "HmacSlot2"

        if self.active_credential is None:
            self.action_otp_copy.setVisible(True)
            self.action_hmac_gen.setVisible(True)
            self.ui.name_label.setText(name_hmac)
            self.ui.name.setText(name_hmac)
        else:
            self.action_hmac_gen.setVisible(False)
            self.action_otp_copy.setVisible(False)
            self._hmac_gen_widget.hide()

        self.ui.name.hide()
        self.ui.name_label.show()

        self.ui.username_label.hide()
        self.ui.username.hide()

        self.ui.password_label.hide()
        self.ui.password.hide()
        self._pw_gen_widget.hide()

        self.ui.comment_label.hide()
        self.ui.comment.hide()

    def hide_hmac_view(self) -> None:
        if self.active_credential is None and self.ui.name_label.text() == "HmacSlot2":
            self.ui.name_label.clear()
            self.ui.name_label.hide()
            self.ui.name.clear()
            self.ui.name.show()
            self.ui.otp.clear()

        self.action_hmac_gen.setVisible(False)
        self._hmac_gen_widget.hide()

        self.ui.username_label.show()
        self.ui.username.show()

        self.ui.password_label.show()
        self.ui.password.show()

        self.ui.comment_label.show()
        self.ui.comment.show()

    @Slot()
    def hide_otp(self) -> None:
        self.otp_timeout = None
        self.otp_timer.stop()
        self.ui.otp_timeout_progress.hide()
        self.ui.otp.clear()
        self.ui.otp.setPlaceholderText(translate("Passwords", "<hidden>"))

    @Slot()
    def update_otp_timeout(self) -> None:
        self.ui.otp_timeout_progress.show()
        if not self.otp_timeout:
            return
        timeout = int((self.otp_timeout - datetime.now()).total_seconds())
        hidden_timeout = int(
            (self.otp_timeout + timedelta(seconds=self.period) - datetime.now()).total_seconds()
        )
        if hidden_timeout >= 0:
            self.ui.otp_timeout_progress.setValue(timeout)
        else:
            self.hide_otp()

    @Slot(QListWidgetItem)
    def credential_clicked(self, item: QListWidgetItem | None) -> None:
        if self.data:
            assert item
            credential = self.get_credential(item)
            # if credential was already loaded, don't do it again
            if not credential.loaded:
                self.next_credential_receiver = self.show_credential
                self.trigger_get_credential.emit(self.data, credential)
            else:
                self.show_credential(credential)

    @Slot(QListWidgetItem, QListWidgetItem)
    def credential_changed(
        self, current: QListWidgetItem | None, old: QListWidgetItem | None
    ) -> None:
        if current and self.data:
            pass
        else:
            self.hide_credential()

    @Slot()
    def delete_credential(self) -> None:
        assert self.data
        credential = self.get_current_credential()
        assert credential

        msg_box = QMessageBox(self)
        msg_box.setIcon(QMessageBox.Icon.Warning)
        msg_box.setWindowTitle(translate("Passwords", "Delete Credential"))
        msg_box.setText(
            translate("Passwords", "Delete '{name}' from the device?").format(name=credential.name)
        )
        msg_box.setInformativeText(translate("Passwords", "This action cannot be undone."))
        delete_btn = msg_box.addButton(
            translate("Passwords", "Delete"), QMessageBox.ButtonRole.DestructiveRole
        )
        msg_box.addButton(QMessageBox.StandardButton.Cancel)
        msg_box.setDefaultButton(QMessageBox.StandardButton.Cancel)
        msg_box.exec()

        if msg_box.clickedButton() == delete_btn:
            self.trigger_delete_credential.emit(self.data, credential)

    @Slot()
    def save_credential(self) -> None:
        name = self.ui.name.text()
        username = self.ui.username.text()
        password = self.ui.password.text()
        comment = self.ui.comment.text()
        user_presence = self.ui.is_touch_protected.isChecked()
        pin_protected = self.ui.is_pin_protected.isChecked()
        kind_str = self.ui.select_algorithm.currentData()
        uri = self.ui.uri.text()

        if len(name) < 3:
            return

        kind, otherKind, otp_secret, secret = None, None, None, None
        # only save otp, if enabled
        if self.ui.select_algorithm.isEnabled():
            try:
                if kind_str == "HMAC" or kind_str == "REVERSE_HOTP":
                    otherKind = OtherKind.from_str(kind_str)
                else:
                    kind = OtpKind.from_str(kind_str)
                otp_secret = self.ui.otp.text().replace(" ", "").replace("-", "")
                secret = parse_base32(otp_secret)
            except RuntimeError:
                pass

        cred = Credential(
            id=name.encode(),
            otp=kind,
            other=otherKind,
            login=username.encode(),
            password=password.encode(),
            comment=comment.encode(),
            protected=pin_protected,
            touch_required=user_presence,
            uri=uri,
            new_secret=self.ui.select_algorithm.isEnabled()
            and self.ui.select_algorithm.currentData() != "Password only",
        )

        if self.active_credential is None:
            self.trigger_add_credential.emit(self.data, cred, secret)
        else:
            self.trigger_edit_credential.emit(self.data, cred, secret, self.active_credential.id)

    @Slot()
    def generate_otp(self) -> None:
        assert self.data
        credential = self.get_current_credential()
        assert credential
        self.trigger_generate_otp.emit(self.data, credential)

    @Slot(bool)
    def uncheck_checkbox(self, uncheck: bool) -> None:
        if uncheck:
            self.ui.is_protected.setChecked(False)

    @Slot()
    def generate_hmac(self) -> None:
        secret = b32encode(token_bytes(HMAC_SECRET_BYTES))
        self.ui.otp.setText(secret.decode())

    def _open_export_import(self, action: ExportImportAction, title: str) -> None:
        ui = open_export_import_ui(action, title, self.icon_copy, self)
        ui.update_status(translate("Passwords", "Idle"))

        self._worker.passphrase_ready.connect(ui.update_passphrase)
        self._worker.backup_progress.connect(ui.update_fields)
        self._worker.restore_progress.connect(ui.update_fields)
        self._worker.credential_bkp.connect(
            lambda _: ui.update_status(translate("Passwords", "Export complete"))
        )
        self._worker.credential_restore.connect(
            lambda: ui.update_status(translate("Passwords", "Import complete"))
        )

        def on_begin(cleartext: bool, passphrase: str, action_name: ExportImportAction) -> None:
            if action_name == ExportImportAction.EXPORT:
                ui.update_status(
                    translate("Passwords", "Working... Press your Nitrokey if it blinks.")
                )
                self.trigger_backup_credential.emit(self.data, True, cleartext)
            else:
                try:
                    tempdata = json.loads(self.backup_content)
                    process_restore = True
                    if "EncryptedCXF" in tempdata and not passphrase:
                        ui.update_status(
                            translate(
                                "Passwords", "The file is encrypted. Please enter the passphrase."
                            )
                        )
                        process_restore = False
                    elif "EncryptedCXF" not in tempdata and passphrase:
                        ui.update_status(
                            translate(
                                "Passwords", "The file is not encrypted. Ignoring passphrase."
                            )
                        )
                        passphrase = ""
                    if process_restore:
                        ui.update_status(
                            translate("Passwords", "Working... Press your Nitrokey if it blinks.")
                        )
                        self.trigger_restore_credential.emit(
                            self.data, self.backup_content, passphrase
                        )
                except json.JSONDecodeError as e:
                    ui.update_status(translate("Passwords", "Invalid import file {e}").format(e=e))

        ui.begin(on_begin)
