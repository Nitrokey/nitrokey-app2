import logging
from enum import Enum

from fido2.ctap2.base import Info
from nitrokey.nk3.secrets_app import SelectResponse
from nitrokey.trussed import Model, Transport, TrussedDevice
from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtGui import QAction, QBrush, QColor, QFont
from PySide6.QtWidgets import QLineEdit, QTreeWidgetItem, QWidget

from nitrokeyapp.common_ui import CommonUi
from nitrokeyapp.device_data import DeviceData
from nitrokeyapp.device_label import LABEL_MAX_BYTES, validate_label
from nitrokeyapp.i18n import translate
from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn
from nitrokeyapp.worker import Worker

from .worker import SettingsWorker

logger = logging.getLogger(__name__)


class State(Enum):
    Initial = 0
    Fido = 1
    FidoPin = 2
    FidoReset = 3

    Passwords = 4
    PasswordsPin = 5
    PasswordsReset = 6

    Device = 7
    DeviceLabel = 8

    NotAvailable = 99


PIN_ICON = QtUtilsMixIn.get_qicon("dialpad.svg")
RESET_ICON = QtUtilsMixIn.get_qicon("refresh.svg")
SHOW_ICON = QtUtilsMixIn.get_qicon("visibility.svg")
HIDE_ICON = QtUtilsMixIn.get_qicon("visibility_off.svg")


def translated_settings() -> dict[State, dict]:
    return {
        State.Device: {
            "parent": None,
            "icon": None,
            "name": translate("Settings", "Device"),
            "desc": translate("Settings", "Settings that apply to the whole Nitrokey."),
        },
        State.DeviceLabel: {
            "parent": State.Device,
            "icon": None,
            "name": translate("Settings", "Label"),
            "desc": translate(
                "Settings",
                "Give this Nitrokey a name to tell it apart from your other Nitrokeys. "
                "Besides letters and numbers, you can also paste in emoji. The label is "
                "stored on the Nitrokey and shown in the device list. It can be up to "
                "{LABEL_MAX_BYTES} bytes long.<br><br><b>Leave the field empty to remove "
                "the label.</b>",
            ).format(LABEL_MAX_BYTES=LABEL_MAX_BYTES),
        },
        State.Fido: {
            "parent": None,
            "icon": None,
            "name": "FIDO2",
            "desc": translate(
                "Settings",
                "FIDO2 is an authentication standard that enables secure and passwordless "
                "access to online services. It uses public key cryptography to provide "
                "strong authentication and protect against phishing and other security "
                "threats.",
            ),
        },
        State.FidoPin: {
            "parent": State.Fido,
            "icon": PIN_ICON,
            "name": translate("Settings", "Pin Change"),
        },
        State.FidoReset: {
            "parent": State.Fido,
            "icon": RESET_ICON,
            "name": translate("Settings", "Factory Reset"),
            "desc": translate(
                "Settings",
                "During a FIDO reset, the password is not set. All previously set "
                "credentials are removed. Any existing authentication data, such as U2F, "
                "Passkeys and FIDO2 authentication factors are deleted. After the reset, "
                "the user will need to re-register or re-enroll their authentication "
                "credentials to access the system or service again.",
            ),
        },
        State.Passwords: {
            "parent": None,
            "icon": None,
            "name": translate("Settings", "Passwords"),
            "desc": translate(
                "Settings",
                "Within Passwords various credentials and 2FAs like OTPs can be stored and "
                "managed. Supported are: Plain usernames using a password, HOTPs, TOTPs, "
                "ReverseHOTPs and HMAC.",
            ),
        },
        State.PasswordsPin: {
            "parent": State.Passwords,
            "icon": PIN_ICON,
            "name": translate("Settings", "Pin Change"),
        },
        State.PasswordsReset: {
            "parent": State.Passwords,
            "icon": RESET_ICON,
            "name": translate("Settings", "Factory Reset"),
            "desc": translate(
                "Settings",
                "This operation will inevitably remove all your credentials in Passwords!",
            ),
        },
    }


class SettingsTab(QtUtilsMixIn, QWidget):
    # standard UI
    busy_state_changed = Signal(bool)
    error = Signal(str, Exception)
    start_touch = Signal()
    stop_touch = Signal()

    # worker triggers
    trigger_fido_status = Signal(DeviceData)
    trigger_passwords_status = Signal(DeviceData)

    trigger_passwords_change_pw = Signal(DeviceData, str, str)
    trigger_fido_change_pw = Signal(DeviceData, str, str)

    trigger_fido_reset = Signal(DeviceData)
    trigger_passwords_reset = Signal(DeviceData)

    trigger_set_label = Signal(DeviceData, str)

    device_label_changed = Signal(DeviceData)

    def __init__(self, parent: QWidget | None = None) -> None:
        QWidget.__init__(self, parent)
        QtUtilsMixIn.__init__(self)

        self.data: DeviceData | None = None
        self.common_ui = CommonUi()

        self.worker_thread = QThread()
        self._worker = SettingsWorker(self.common_ui)
        self._worker.moveToThread(self.worker_thread)
        self.worker_thread.start()

        # outgoing signals
        self.trigger_fido_status.connect(self._worker.fido_status)
        self.trigger_passwords_status.connect(self._worker.passwords_status)
        self.trigger_passwords_change_pw.connect(self._worker.passwords_change_pw)
        self.trigger_fido_change_pw.connect(self._worker.fido_change_pw)
        self.trigger_fido_reset.connect(self._worker.fido_reset)
        self.trigger_passwords_reset.connect(self._worker.passwords_reset)
        self.trigger_set_label.connect(self._worker.set_label)

        # incoming signals
        self._worker.status_fido.connect(self.handle_status_fido)
        self._worker.info_passwords.connect(self.handle_info_passwords)

        self._worker.change_pw_fido.connect(self.handle_pin_change)
        self._worker.change_pw_passwords.connect(self.handle_pin_change)

        self._worker.reset_fido.connect(self.handle_reset)
        self._worker.reset_passwords.connect(self.handle_reset)

        self._worker.label_set.connect(self.handle_label_set)

        self.ui = self.load_ui("settings_tab.ui", self)

        self.ui.btn_abort.pressed.connect(self.abort)
        self.ui.btn_save.pressed.connect(self.save_action)
        self.ui.btn_reset.pressed.connect(self.reset_action)

        self.items = {}
        self.settings = translated_settings()

        # top-lvl items
        for state, data in self.settings.items():
            if data.get("parent") is None:
                item = QTreeWidgetItem(self.ui.settings_tree)
                item.setText(0, data["name"].upper())
                item.setData(1, 0, state)
                header_font = QFont()
                header_font.setPointSize(9)
                header_font.setWeight(QFont.Weight.Bold)
                item.setFont(0, header_font)
                item.setForeground(0, QBrush(QColor("#57606a")))
                item.setBackground(0, QBrush(QColor("#f6f8fa")))
                self.items[state] = item

        # sub-items
        for state, data in self.settings.items():
            if data.get("parent") is not None:
                item = QTreeWidgetItem(self.items[data["parent"]])
                item.setText(0, data["name"])
                item.setData(1, 0, state)
                self.items[state] = item

        tree = self.ui.settings_tree
        tree.setRootIsDecorated(False)
        tree.setIndentation(0)
        tree.collapseAll()

        tree.itemClicked.connect(self.show_widget)

        self.ui.current_password.textChanged.connect(self.check_credential)
        self.ui.new_password.textChanged.connect(self.check_credential)
        self.ui.repeat_password.textChanged.connect(self.check_credential)
        self.ui.device_label_edit.textChanged.connect(self.check_label)
        self.ui.device_label_edit.returnPressed.connect(
            lambda: self.save_action() if self.ui.btn_save.isEnabled() else None
        )

        for idx in range(6):
            getattr(self.ui, f"value_{idx}").setTextFormat(Qt.TextFormat.PlainText)
        self.ui.info_label.setTextFormat(Qt.TextFormat.RichText)

        self.active_item: QTreeWidgetItem | None = None

        self.reset()
        self.field_btn()
        self.refresh_icons()

    @property
    def title(self) -> str:
        return translate("Settings", "Settings")

    @property
    def widget(self) -> QWidget:
        return self.ui

    @property
    def worker(self) -> Worker | None:
        return self._worker

    def reset(self) -> None:
        self.view_settings_empty()
        self.ui.btn_abort.hide()
        self.ui.btn_reset.hide()
        self.ui.btn_save.hide()

    def refresh(self, data: DeviceData, force: bool = False) -> None:
        if data == self.data and not force:
            return
        self.reset()
        self.data = data

        has_passwords = self.data.model == Model.NK3
        for state in [State.Passwords, State.PasswordsPin, State.PasswordsReset]:
            self.items[state].setHidden(not has_passwords)
        has_fido = False
        if isinstance(self.data._device, TrussedDevice):
            has_fido = self.data._device.transport == Transport.CTAPHID
        for state in [State.Fido, State.FidoPin, State.FidoReset]:
            self.items[state].setHidden(not has_fido)
        has_label = self.data.label is not None
        for state in [State.Device, State.DeviceLabel]:
            self.items[state].setHidden(not has_label)

    def restart_section(self) -> str | None:
        """Save navigation only; never save PINs or unfinished edits."""
        if self.active_item is None or self.ui.settings_frame.isHidden():
            return None
        state = self.active_item.data(1, 0)
        return state.name if isinstance(state, State) else None

    def restore_section(self, section: str | None) -> None:
        if section is None:
            return
        try:
            state = State[section]
        except KeyError:
            return
        item = self.items.get(state)
        if item is None or item.isHidden():
            return
        parent = item.parent()
        if parent is not None:
            if parent.isHidden():
                return
            parent.setExpanded(True)
        self.ui.settings_tree.setCurrentItem(item)
        self.show_widget(item)

    def field_btn(self) -> None:
        icon_visibility = self.get_qicon("visibility_off.svg")
        icon_check = self.get_qicon("done.svg")
        icon_false = self.get_qicon("close.svg")

        loc = QLineEdit.ActionPosition.TrailingPosition
        self.action_current_password_show = self.ui.current_password.addAction(icon_visibility, loc)
        self.action_new_password_show = self.ui.new_password.addAction(icon_visibility, loc)
        self.action_repeat_password_show = self.ui.repeat_password.addAction(icon_visibility, loc)

        for field, action in [
            (self.ui.current_password, self.action_current_password_show),
            (self.ui.new_password, self.action_new_password_show),
            (self.ui.repeat_password, self.action_repeat_password_show),
        ]:
            action.triggered.connect(
                lambda _checked=False, f=field, a=action: self._set_password_visibility(
                    f, a, f.echoMode() == QLineEdit.EchoMode.Password
                )
            )

        self.show_current_password_check = self.ui.current_password.addAction(icon_check, loc)
        self.show_current_password_false = self.ui.current_password.addAction(icon_false, loc)

        self.show_repeat_password_check = self.ui.repeat_password.addAction(icon_check, loc)
        self.show_repeat_password_false = self.ui.repeat_password.addAction(icon_false, loc)

        self.action_current_password_show.setVisible(False)
        self.action_new_password_show.setVisible(False)
        self.action_repeat_password_show.setVisible(False)
        self.show_current_password_check.setVisible(False)
        self.show_current_password_false.setVisible(False)
        self.show_repeat_password_check.setVisible(False)
        self.show_repeat_password_false.setVisible(False)

    def show_widget(self, item: QTreeWidgetItem | None) -> None:
        self.active_item = item
        if item is None or item.isHidden():
            self.view_settings_empty()
            return

        sta = item.data(1, 0)
        if sta in [State.Device, State.Fido, State.Passwords]:
            self.view_overview(item)
            item.setExpanded(not item.isExpanded())
            self.refresh_section_icons()
        elif sta in [State.FidoPin, State.PasswordsPin]:
            self.view_edit_pin(item)
        elif sta in [State.FidoReset, State.PasswordsReset]:
            self.view_reset(item)
        elif sta == State.DeviceLabel:
            self.view_edit_label(item)

    @staticmethod
    def _wrap_value(value: str, per_line: int = 2) -> str:
        """Break comma separated values over several lines, so long ones
        do not force the panel wider than the window."""
        parts = [part.strip() for part in value.split(",")]
        if len(parts) <= per_line:
            return value
        lines = [", ".join(parts[i : i + per_line]) for i in range(0, len(parts), per_line)]
        return ",\n".join(lines)

    def update_status_form(
        self, data: list[tuple[str, str]] | None = None, wrap: bool = True
    ) -> None:
        if data is not None:
            self.ui.status_form.show()
        else:
            self.ui.status_form.hide()

        for idx in range(6):
            l_obj = getattr(self.ui, f"label_{idx}")
            d_obj = getattr(self.ui, f"value_{idx}")

            if data is not None and len(data) > idx:
                l_obj.setText(f"{data[idx][0]}: ")
                value = data[idx][1]
                d_obj.setText(self._wrap_value(value) if wrap else value)
                l_obj.show()
                d_obj.show()
            else:
                l_obj.hide()
                d_obj.hide()

    def view_overview(self, item: QTreeWidgetItem) -> None:
        self.ui.settings_frame.show()

        self.ui.status_form.show()
        self.ui.pin_form.hide()
        self.ui.label_form.hide()

        self.ui.info_label.show()
        self.ui.warning_label.hide()

        self.ui.btn_abort.hide()
        self.ui.btn_reset.hide()
        self.ui.btn_save.hide()

        state = item.data(1, 0)
        tmpl = self.settings[state]
        name = tmpl.get("name")
        desc = tmpl.get("desc")

        self.ui.headline_label.setText(name)
        self.ui.info_label.setText(desc)

        if state == State.Device:
            assert self.data
            label = self.data.display_label or translate("Settings", "not set")
            self.update_status_form([(translate("Settings", "Label"), label)], wrap=False)
        elif state == State.Fido:
            self.trigger_fido_status.emit(self.data)
        elif state == State.Passwords:
            self.trigger_passwords_status.emit(self.data)

    def view_edit_pin(self, item: QTreeWidgetItem) -> None:
        state = item.data(1, 0)
        tmpl = self.settings[state]

        self.show_current_password(False)

        self.ui.settings_frame.show()
        self.ui.pin_form.show()
        self.ui.status_form.hide()
        self.ui.label_form.hide()

        self.ui.warning_label.hide()
        self.ui.info_label.hide()

        self.field_clear()

        if state == State.FidoPin:
            self.trigger_fido_status.emit(self.data)
        elif state == State.PasswordsPin:
            self.trigger_passwords_status.emit(self.data)

        self.ui.btn_abort.show()
        self.ui.btn_reset.hide()
        self.ui.btn_save.show()

        self.ui.btn_save.setEnabled(False)
        self.ui.btn_save.setToolTip(translate("Settings", "Cannot save"))

        name = self.settings[self.settings[state]["parent"]]["name"]
        name += " | " + tmpl["name"]
        self.ui.headline_label.setText(name)

    def view_reset(self, item: QTreeWidgetItem) -> None:
        state = item.data(1, 0)
        tmpl = self.settings[state]

        name = self.settings[self.settings[state]["parent"]]["name"]
        name += " | " + tmpl["name"]
        desc = tmpl.get("desc")

        self.ui.settings_frame.show()
        self.ui.pin_form.hide()
        self.ui.status_form.show()
        self.ui.label_form.hide()

        self.ui.info_label.show()

        self.ui.btn_abort.show()
        self.ui.btn_reset.show()
        self.ui.btn_save.hide()

        self.ui.warning_label.setText(
            translate(
                "Settings",
                "**Reset for FIDO2 is only possible within 10 secs after plugging in the device.**",
            )
        )

        if state == State.FidoReset:
            self.trigger_fido_status.emit(self.data)
            self.ui.warning_label.show()
        elif state == State.PasswordsReset:
            self.trigger_passwords_status.emit(self.data)
            self.ui.warning_label.hide()

        self.ui.headline_label.setText(name)
        self.ui.info_label.setText(desc)

    def view_edit_label(self, item: QTreeWidgetItem) -> None:
        assert self.data
        state = item.data(1, 0)
        tmpl = self.settings[state]

        self.ui.settings_frame.show()
        self.ui.label_form.show()
        self.ui.status_form.hide()
        self.ui.pin_form.hide()

        self.ui.info_label.setText(tmpl["desc"])
        self.ui.info_label.show()
        self.ui.warning_label.hide()

        self.ui.btn_abort.show()
        self.ui.btn_reset.hide()
        self.ui.btn_save.show()

        name = self.settings[tmpl["parent"]]["name"] + " | " + tmpl["name"]
        self.ui.headline_label.setText(name)

        self.ui.device_label_edit.setText(self.data.display_label)
        self.check_label()
        self.ui.device_label_edit.setFocus()

    def view_settings_empty(self) -> None:
        self.ui.settings_frame.hide()

        self.ui.btn_abort.hide()
        self.ui.btn_reset.hide()
        self.ui.btn_save.hide()

    def abort(self) -> None:
        p_item = None
        if isinstance(self.active_item, QTreeWidgetItem):
            p_item = self.active_item.parent()
        self.active_item = None
        self.show_widget(p_item)

    def save_action(self) -> None:
        assert isinstance(self.active_item, QTreeWidgetItem)
        state = self.active_item.data(1, 0)
        old_pin = self.ui.current_password.text()
        new_pin = self.ui.repeat_password.text()

        if state == State.FidoPin:
            self.trigger_fido_change_pw.emit(self.data, old_pin, new_pin)
            self.field_clear()
            self.common_ui.info.info.emit(
                translate("Settings", "done - please use new pin to verify key")
            )
        elif state == State.PasswordsPin:
            self.trigger_passwords_change_pw.emit(self.data, old_pin, new_pin)
            self.field_clear()
        elif state == State.DeviceLabel:
            label = self.ui.device_label_edit.text().strip()
            self.trigger_set_label.emit(self.data, label)

    def reset_action(self) -> None:
        assert isinstance(self.active_item, QTreeWidgetItem)
        state = self.active_item.data(1, 0)

        if state == State.FidoReset:
            self.trigger_fido_reset.emit(self.data)
            self.abort()
        elif state == State.PasswordsReset:
            self.trigger_passwords_reset.emit(self.data)
            self.abort()

    def _set_password_visibility(self, field: QLineEdit, action: QAction, show: bool) -> None:
        icon = SHOW_ICON if show else HIDE_ICON
        mode = QLineEdit.EchoMode.Normal if show else QLineEdit.EchoMode.Password
        field.setEchoMode(mode)
        action.setIcon(icon)

    def refresh_section_icons(self) -> None:
        """show a chevron on the section headers reflecting their expanded state"""
        expanded = self.get_qicon("down_arrow.svg")
        collapsed = self.get_qicon("right_arrow.svg")
        for state in (State.Device, State.Fido, State.Passwords):
            item = self.items[state]
            item.setIcon(0, expanded if item.isExpanded() else collapsed)

    def refresh_icons(self) -> None:
        """re-resolve all themed icons, e.g. after a light/dark mode switch"""
        self.ui.btn_abort.setIcon(self.get_qicon("close.svg"))
        self.ui.btn_reset.setIcon(self.get_qicon("delete.svg"))
        self.refresh_section_icons()

        show_icon = self.get_qicon("visibility.svg")
        hide_icon = self.get_qicon("visibility_off.svg")
        for field, action in [
            (self.ui.current_password, self.action_current_password_show),
            (self.ui.new_password, self.action_new_password_show),
            (self.ui.repeat_password, self.action_repeat_password_show),
        ]:
            is_shown = field.echoMode() == QLineEdit.EchoMode.Normal
            action.setIcon(show_icon if is_shown else hide_icon)

    def set_device_data(
        self, path: str, uuid: str, version: str, variant: str, init_status: str
    ) -> None:
        self.ui.nk3_path.setText(path)
        self.ui.nk3_uuid.setText(uuid)
        self.ui.nk3_version.setText(version)
        self.ui.nk3_variant.setText(variant)
        self.ui.nk3_status.setText(init_status)

    def field_clear(self) -> None:
        self.ui.current_password.clear()
        self.ui.new_password.clear()
        self.ui.repeat_password.clear()

    def show_current_password(self, show: bool) -> None:
        self.ui.current_password.show()
        self.ui.current_password_label.show()

        if show:
            self.ui.current_password.setEnabled(True)
            self.ui.current_password.setPlaceholderText(translate("Settings", "<insert old PIN>"))
        else:
            self.ui.current_password.setEnabled(False)
            self.ui.current_password.setPlaceholderText(translate("Settings", "<No PIN Set>"))

    @Slot(Info, int)
    def handle_status_fido(self, fido_state: Info, pin_retries: int) -> None:
        if self.active_item is None:
            return

        state = self.active_item.data(1, 0)
        has_pin = fido_state.options["clientPin"]

        if state in [State.Fido, State.FidoReset]:
            self.update_status_form(
                [
                    (
                        translate("Settings", "PIN set"),
                        translate("Settings", "yes") if has_pin else translate("Settings", "no"),
                    ),
                    (
                        translate("Settings", "PIN retries"),
                        str(pin_retries) if has_pin else translate("Settings", "Not available"),
                    ),
                    (translate("Settings", "Versions"), ", ".join(fido_state.versions)),
                    (translate("Settings", "Extensions"), ", ".join(fido_state.extensions)),
                ]
            )
        elif state == State.FidoPin:
            self.show_current_password(has_pin)
            self.ui.status_form.hide()

    @Slot(bool, SelectResponse)
    def handle_info_passwords(self, pin_set: bool, status: SelectResponse) -> None:
        if self.active_item is None:
            return

        state = self.active_item.data(1, 0)
        if state in [State.Passwords, State.PasswordsReset]:
            data = [
                (
                    translate("Settings", "PIN set"),
                    translate("Settings", "yes") if pin_set else translate("Settings", "no"),
                ),
                (
                    translate("Settings", "PIN retries"),
                    str(status.pin_attempt_counter)
                    if status.pin_attempt_counter is not None
                    else translate("Settings", "Not available"),
                ),
                (translate("Settings", "Version"), status.version_str()),
            ]
            if status.serial_number is not None:
                data += [(translate("Settings", "Serial"), str(status.serial_number.hex()).upper())]

            self.update_status_form(data)
            self.show_current_password(pin_set)

        elif state == State.PasswordsPin:
            self.show_current_password(pin_set)
            self.ui.status_form.hide()

    @Slot()
    def handle_reset(self) -> None:
        if self.active_item is None:
            return
        state = self.active_item.data(1, 0)
        if state == State.FidoReset:
            self.trigger_fido_status.emit(self.data)
        elif state == State.PasswordsReset:
            self.trigger_passwords_status.emit(self.data)

    @Slot(DeviceData, str)
    def handle_label_set(self, data: DeviceData, label: str) -> None:
        data.label = label
        self.device_label_changed.emit(data)
        self.common_ui.info.info.emit(
            translate("Settings", "Label saved")
            if label
            else translate("Settings", "Label removed")
        )

        if data == self.data and self.is_active(State.DeviceLabel):
            self.ui.device_label_edit.setText(data.display_label)
            self.check_label()

    def is_active(self, state: State) -> bool:
        return self.active_item is not None and self.active_item.data(1, 0) == state

    @Slot()
    def handle_pin_change(self) -> None:
        if self.active_item is None:
            return
        state = self.active_item.data(1, 0)
        if state == State.FidoPin:
            self.trigger_fido_status.emit(self.data)
        elif state == State.PasswordsPin:
            self.trigger_passwords_status.emit(self.data)

    def check_label(self) -> None:
        if self.data is None or not self.is_active(State.DeviceLabel):
            return

        label = self.ui.device_label_edit.text().strip()
        error = validate_label(label)
        if error:
            self.ui.warning_label.setText(error)
            self.ui.warning_label.show()
            self.ui.btn_save.setEnabled(False)
            self.ui.btn_save.setToolTip(translate("Settings", "Label cannot be saved"))
            return

        self.ui.warning_label.hide()
        changed = label != (self.data.label or "")
        self.ui.btn_save.setEnabled(changed)
        self.ui.btn_save.setToolTip(
            translate("Settings", "Save label")
            if changed
            else translate("Settings", "The label has not changed")
        )

    def check_credential(self) -> None:
        self.common_ui.info.info.emit("")

        tool_Tip = translate("Settings", "Credential cannot be saved:")
        can_save = True

        new_password = self.ui.new_password.text()
        repeat_password = self.ui.repeat_password.text()
        current_password_len = len(self.ui.current_password.text())
        new_password_len = len(new_password)
        repeat_password_len = len(repeat_password)

        self.action_current_password_show.setVisible(False)
        self.action_new_password_show.setVisible(False)
        self.action_repeat_password_show.setVisible(False)
        self.show_repeat_password_check.setVisible(False)
        self.show_repeat_password_false.setVisible(False)

        if not self.ui.current_password.isEnabled():
            pass
        else:
            if current_password_len <= 3:
                can_save = False
            if current_password_len == 0:
                tool_Tip = tool_Tip + translate("Settings", "\n- Enter your Current Password")
            if current_password_len >= 1:
                self.action_current_password_show.setVisible(True)
            if current_password_len >= 1 and current_password_len <= 3:
                self.common_ui.info.info.emit(
                    translate("Settings", "Current Password is too short")
                )
                tool_Tip = tool_Tip + translate("Settings", "\n- Current Password is too short")

        if new_password_len <= 3:
            can_save = False
        if new_password_len == 0:
            tool_Tip = tool_Tip + translate("Settings", "\n- Enter your New Password")
        if new_password_len == 0 and current_password_len >= 4:
            self.common_ui.info.info.emit(translate("Settings", "Enter your New Password"))
        if new_password_len >= 1:
            self.action_new_password_show.setVisible(True)
        if new_password_len >= 1 and new_password_len <= 3:
            can_save = False
            self.common_ui.info.info.emit(translate("Settings", "New Password is too short"))
            tool_Tip = tool_Tip + translate("Settings", "\n- New Password is too short")

        if repeat_password_len == 0:
            can_save = False
            tool_Tip = tool_Tip + translate("Settings", "\n- Repeat your New Password")
        if repeat_password_len >= 1:
            self.action_repeat_password_show.setVisible(True)
        if repeat_password_len >= 1 and repeat_password != new_password:
            can_save = False
            self.common_ui.info.info.emit(translate("Settings", "Repeat Password are not equal"))
            tool_Tip = tool_Tip + translate("Settings", "\n- Repeat Password are not equal")
            self.show_repeat_password_check.setVisible(False)
            self.show_repeat_password_false.setVisible(True)
        if repeat_password_len >= 4 and new_password == repeat_password:
            self.show_repeat_password_check.setVisible(True)
            self.show_repeat_password_false.setVisible(False)

        self.ui.btn_save.setEnabled(can_save)
        if can_save:
            tool_Tip = translate("Settings", "Credential Save")

        self.ui.btn_save.setToolTip(tool_Tip)
