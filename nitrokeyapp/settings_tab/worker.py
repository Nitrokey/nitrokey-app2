import logging

from fido2.ctap import CtapError
from fido2.ctap2.base import Info
from fido2.ctap2.pin import ClientPin
from nitrokey.nk3 import NK3
from nitrokey.nk3.secrets_app import SecretsApp, SecretsAppException, SelectResponse
from PySide6.QtCore import Signal, Slot

from nitrokeyapp.common_ui import CommonUi
from nitrokeyapp.device_data import DeviceData
from nitrokeyapp.device_label import LABEL_CONFIG_KEY
from nitrokeyapp.error_messages import localize_error
from nitrokeyapp.i18n import translate
from nitrokeyapp.worker import Job, Worker

logger = logging.getLogger(__name__)


class CheckFidoPinStatus(Job):
    status_fido = Signal(Info, int)

    def __init__(self, common_ui: CommonUi, data: DeviceData) -> None:
        super().__init__(common_ui)

        self.data = data

        self.status_fido.connect(lambda _a, _b: self.finished.emit())

    def run(self) -> None:
        # pin_status: bool = False
        with self.data.open_ctap2() as ctap2:
            # pin_status = ctap2.info.options["clientPin"]

            c_pin = ClientPin(ctap2)
            try:
                pin_retries = c_pin.get_pin_retries()[0]
            except Exception:
                pin_retries = -1

            self.status_fido.emit(ctap2.info, pin_retries)


class CheckPasswordsInfo(Job):
    info_passwords = Signal(bool, SelectResponse)

    def __init__(self, common_ui: CommonUi, data: DeviceData) -> None:
        super().__init__(common_ui)

        self.data = data

        self.info_passwords.connect(lambda _: self.finished.emit())

    def run(self) -> None:
        pin_status: bool = False
        with self.data.open() as device:
            if not isinstance(device, NK3):
                self.trigger_error(
                    translate("SettingsOperations", "This device does not support Passwords")
                )
                return
            secrets = SecretsApp(device)
            status = secrets.select()
            if status.pin_attempt_counter is not None:
                pin_status = True
            else:
                pin_status = False
            self.info_passwords.emit(pin_status, status)
        return


class SaveFidoPinJob(Job):
    change_pw_fido = Signal()

    def __init__(self, common_ui: CommonUi, data: DeviceData, old_pin: str, new_pin: str) -> None:
        super().__init__(common_ui)

        self.data = data
        self.old_pin = old_pin
        self.new_pin = new_pin

        self.change_pw_fido.connect(lambda: self.finished.emit())

    def check(self) -> bool:
        pin_status: bool = False
        with self.data.open_ctap2() as ctap2:
            pin_status = ctap2.info.options["clientPin"]
        return pin_status

    def run(self) -> None:
        fido_state = self.check()
        with self.data.open_ctap2() as ctap2:
            client_pin = ClientPin(ctap2)

            try:
                if fido_state:
                    client_pin.change_pin(self.old_pin, self.new_pin)
                else:
                    client_pin.set_pin(self.new_pin)
                    self.common_ui.info.info.emit(
                        translate("SettingsOperations", "FIDO2 PIN changed!")
                    )
            except Exception as e:
                self.trigger_error(
                    translate("SettingsOperations", "Failed to change the FIDO2 PIN: {e}").format(
                        e=localize_error(e)
                    )
                )
        self.change_pw_fido.emit()


class SavePasswordsPinJob(Job):
    change_pw_passwords = Signal()

    def __init__(self, common_ui: CommonUi, data: DeviceData, old_pin: str, new_pin: str) -> None:
        super().__init__(common_ui)

        self.data = data
        self.old_pin = old_pin
        self.new_pin = new_pin

        self.change_pw_passwords.connect(lambda: self.finished.emit())

    def check(self) -> bool:
        pin_status: bool = False
        with self.data.open() as device:
            if not isinstance(device, NK3):
                return pin_status
            secrets = SecretsApp(device)
            status = secrets.select()
            if status.pin_attempt_counter is not None:
                pin_status = True
            else:
                pin_status = False
        return pin_status

    def run(self) -> None:
        passwords_state = self.check()
        with self.touch_prompt():
            with self.data.open() as device:
                if not isinstance(device, NK3):
                    self.trigger_error(
                        translate("SettingsOperations", "This device does not support Passwords")
                    )
                else:
                    secrets = SecretsApp(device)
                    try:
                        if passwords_state:
                            secrets.change_pin_raw(self.old_pin, self.new_pin)
                        else:
                            secrets.set_pin_raw(self.new_pin)
                        self.common_ui.info.info.emit(
                            translate("SettingsOperations", "Passwords PIN changed!")
                        )
                    except SecretsAppException as e:
                        self.trigger_error(
                            translate("SettingsOperations", "PIN validation failed: {e}").format(
                                e=localize_error(e)
                            )
                        )

        self.change_pw_passwords.emit()

    @Slot(str)
    def trigger_error(self, msg: str) -> None:
        logger.error(f"{self.__class__.__name__} failed: {msg}")
        self.common_ui.info.error.emit(msg)


class ResetFido(Job):
    reset_fido = Signal()

    def __init__(self, common_ui: CommonUi, data: DeviceData) -> None:
        super().__init__(common_ui)

        self.data = data

        self.reset_fido.connect(lambda: self.finished.emit())

    def run(self) -> None:
        with self.data.open_ctap2() as ctap2:
            try:
                with self.touch_prompt():
                    ctap2.reset()
                    self.common_ui.info.info.emit(
                        translate("SettingsOperations", "FIDO2 function reset successfully!")
                    )
            except Exception as e:
                if isinstance(e, CtapError) and e.code == CtapError.ERR.NOT_ALLOWED:
                    self.common_ui.info.error.emit(
                        translate(
                            "SettingsOperations",
                            "Device connected for more than 10 sec. Re-plugging for reset!",
                        )
                    )
                else:
                    self.trigger_error(
                        translate("SettingsOperations", "Failed to reset FIDO2: {e}").format(
                            e=localize_error(e)
                        )
                    )
        self.reset_fido.emit()


class ResetPasswords(Job):
    reset_passwords = Signal()

    def __init__(self, common_ui: CommonUi, data: DeviceData) -> None:
        super().__init__(common_ui)

        self.data = data

        self.reset_passwords.connect(lambda: self.finished.emit())

    def run(self) -> None:
        with self.data.open() as device:
            if not isinstance(device, NK3):
                self.trigger_error(
                    translate("SettingsOperations", "This device does not support Passwords")
                )
                return
            secrets = SecretsApp(device)
            try:
                with self.touch_prompt():
                    secrets.reset()
                    self.common_ui.info.info.emit(
                        translate("SettingsOperations", "PASSWORDS function reset successfully!")
                    )
            except SecretsAppException as e:
                self.trigger_error(
                    translate("SettingsOperations", "Passwords reset failed: {e}").format(
                        e=localize_error(e)
                    )
                )
        self.reset_passwords.emit()


class SetDeviceLabel(Job):
    label_set = Signal(DeviceData, str)

    def __init__(self, common_ui: CommonUi, data: DeviceData, label: str) -> None:
        super().__init__(common_ui)

        self.data = data
        self.label = label

        self.label_set.connect(lambda _data, _label: self.finished.emit())

    def run(self) -> None:
        with self.data.open() as device:
            try:
                device.admin.set_config(LABEL_CONFIG_KEY, self.label)
                # show what the device stored, not what was sent
                label = device.admin.get_config(LABEL_CONFIG_KEY)
            except Exception as e:
                self.trigger_error(
                    translate("SettingsOperations", "Failed to save the label: {e}").format(
                        e=localize_error(e)
                    )
                )
                return
        self.label_set.emit(self.data, label)


class SettingsWorker(Worker):
    change_pw_fido = Signal()
    change_pw_passwords = Signal()
    reset_fido = Signal()
    reset_passwords = Signal()
    status_fido = Signal(Info, int)
    info_passwords = Signal(bool, SelectResponse)
    label_set = Signal(DeviceData, str)

    def __init__(self, common_ui: CommonUi) -> None:
        super().__init__(common_ui)

    @Slot(DeviceData, str)
    def set_label(self, data: DeviceData, label: str) -> None:
        job = SetDeviceLabel(self.common_ui, data, label)
        job.label_set.connect(self.label_set)
        self.run(job)

    @Slot(DeviceData)
    def fido_status(self, data: DeviceData) -> None:
        job = CheckFidoPinStatus(self.common_ui, data)
        job.status_fido.connect(self.status_fido)
        self.run(job)

    @Slot(DeviceData)
    def passwords_status(self, data: DeviceData) -> None:
        job = CheckPasswordsInfo(self.common_ui, data)
        job.info_passwords.connect(self.info_passwords)
        self.run(job)

    @Slot(DeviceData, str, str)
    def fido_change_pw(self, data: DeviceData, old_pin: str, new_pin: str) -> None:
        job = SaveFidoPinJob(self.common_ui, data, old_pin, new_pin)
        job.change_pw_fido.connect(self.change_pw_fido)
        self.run(job)

    @Slot(DeviceData, str, str)
    def passwords_change_pw(self, data: DeviceData, old_pin: str, new_pin: str) -> None:
        job = SavePasswordsPinJob(self.common_ui, data, old_pin, new_pin)
        job.change_pw_passwords.connect(self.change_pw_passwords)
        self.run(job)

    @Slot(DeviceData)
    def fido_reset(self, data: DeviceData) -> None:
        job = ResetFido(self.common_ui, data)
        job.reset_fido.connect(self.reset_fido)
        self.run(job)

    @Slot(DeviceData)
    def passwords_reset(self, data: DeviceData) -> None:
        job = ResetPasswords(self.common_ui, data)
        job.reset_passwords.connect(self.reset_passwords)
        self.run(job)
