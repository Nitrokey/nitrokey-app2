import logging
import signal
import typing
import webbrowser
from time import sleep
from types import FrameType, TracebackType

from nitrokey import _VID_NITROKEY
from nitrokey.trussed import Model, Transport
from PySide6 import QtWidgets
from PySide6.QtCore import QEvent, QSignalBlocker, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QActionGroup, QCursor
from usbmonitor import USBMonitor
from usbmonitor.attributes import ID_USB_INTERFACES, ID_VENDOR_ID

from nitrokeyapp.device_data import DeviceData
from nitrokeyapp.device_manager import DeviceManager
from nitrokeyapp.device_view import DeviceView
from nitrokeyapp.error_dialog import ErrorDialog
from nitrokeyapp.fido2_tab import Fido2Tab
from nitrokeyapp.i18n import (
    language_options,
    language_override_active,
    preferred_language,
    save_language,
    translate,
)
from nitrokeyapp.information_box import InfoBox
from nitrokeyapp.nk3_button import Nk3Button
from nitrokeyapp.overview_tab import OverviewTab
from nitrokeyapp.progress_box import ProgressBox
from nitrokeyapp.prompt_box import PromptBox
from nitrokeyapp.qt_utils_mix_in import QtUtilsMixIn
from nitrokeyapp.restart import RestartView, device_key
from nitrokeyapp.secrets_tab import SecretsTab
from nitrokeyapp.settings_tab import SettingsTab
from nitrokeyapp.touch import TouchIndicator
from nitrokeyapp.utils import check_ccid_config, get_transport

# import wizards and stuff
from nitrokeyapp.welcome_tab import WelcomeTab

logger = logging.getLogger(__name__)

PASSKEYS_TAB_INDEX = 2
SETTINGS_TAB_INDEX = 3
SIGNAL_WAKEUP_INTERVAL_MS = 200


def passkeys_admin_required_message() -> str:
    return translate(
        "MainWindowActions",
        "Managing passkeys requires administrator privileges on Windows. "
        "Please restart the Nitrokey App as administrator to list or delete passkeys.",
    )


def update_in_progress_message() -> str:
    return translate(
        "MainWindowActions",
        "A firmware update is in progress. Please wait until it has finished "
        "before closing the application.",
    )


class GUI(QtUtilsMixIn, QtWidgets.QMainWindow):
    trigger_handle_exception = Signal(object, BaseException, object)
    trigger_update_devices = Signal()
    trigger_refresh_devices = Signal()
    restart_requested = Signal(object)

    def __init__(
        self, qt_app: QtWidgets.QApplication, log_file: str, restart_view: RestartView | None = None
    ):
        QtWidgets.QMainWindow.__init__(self)
        QtUtilsMixIn.__init__(self)
        self._startup_restart_view = restart_view

        # start monitoring usb
        # usb-monitor uses different formats for the VID depending on the operating system, see:
        # - https://github.com/Eric-Canas/USBMonitor/issues/10
        # - https://github.com/Eric-Canas/USBMonitor/issues/12
        nk_vid = f"{_VID_NITROKEY:04x}"
        device_filter = (
            {ID_VENDOR_ID: nk_vid.upper()},
            {ID_VENDOR_ID: nk_vid.lower()},
            {ID_VENDOR_ID: f"0x{nk_vid.upper()}"},
            {ID_VENDOR_ID: f"0x{nk_vid.lower()}"},
            {ID_VENDOR_ID: str(_VID_NITROKEY)},
        )
        self._monitor = USBMonitor(filter_devices=device_filter)
        self._monitor.start_monitoring(
            on_connect=self.detect_added_devices, on_disconnect=self.detect_removed_devices
        )

        self.trigger_update_devices.connect(self.update_devices)

        self.device_manager = DeviceManager()
        self.device_buttons: list[Nk3Button] = []
        self.selected_device: DeviceData | None = None

        self.log_file = log_file

        self.trigger_handle_exception.connect(self.handle_exception)

        # loads main ui
        # self.ui === self -> this tricks mypy due to monkey-patching self
        self.ui = self.load_ui("mainwindow.ui", self)

        self.info_box = InfoBox(
            self.ui.information_frame,
            self.ui.status_icon,
            self.ui.status,
            self.ui.device_info,
            self.ui.pin_icon,
        )

        self.prompt_box = PromptBox(self)

        self.progress_box = ProgressBox(self.ui.progress_bar)

        self.welcome_widget = WelcomeTab(self.log_file, self)

        # hint for mypy
        self.content = self.ui.content
        self.content.layout().addWidget(self.welcome_widget)

        self.touch_dialog = TouchIndicator(self.info_box, self)

        self.overview_tab = OverviewTab(self)
        self.secrets_tab = SecretsTab(self)
        self.fido2_tab = Fido2Tab(self)
        self.settings_tab = SettingsTab(self)

        self.views: list[DeviceView] = [
            self.overview_tab,
            self.secrets_tab,
            self.fido2_tab,
            self.settings_tab,
        ]

        self.settings_tab._worker.reset_passwords.connect(self.secrets_tab.invalidate)
        self.settings_tab.device_label_changed.connect(self.refresh_device_label)
        self.busy_count = 0
        self._pending_restart: RestartView | None = None
        self.setup_language_menu()
        for view in self.views:
            if view.worker:
                view.worker.busy_state_changed.connect(self.set_busy)

                view.common_ui.touch.start.connect(self.touch_dialog.start)
                view.common_ui.touch.stop.connect(self.touch_dialog.stop)

                view.common_ui.info.info.connect(self.info_box.set_status)
                view.common_ui.info.error.connect(self.info_box.set_error_status)
                view.common_ui.info.pin_cached.connect(self.info_box.set_pin_icon)
                view.common_ui.info.pin_cleared.connect(self.info_box.unset_pin_icon)
                self.info_box.pin_pressed.connect(view.common_ui.info.pin_pressed)

                view.common_ui.prompt.confirm.connect(self.prompt_box.confirm)
                self.prompt_box.confirmed.connect(view.common_ui.prompt.confirmed)

                view.common_ui.progress.start.connect(self.progress_box.show)
                view.common_ui.progress.stop.connect(self.progress_box.hide)
                view.common_ui.progress.progress.connect(self.progress_box.update)

                view.common_ui.gui.refresh_devices.connect(self.refresh_devices)

        qt_app.styleHints().colorSchemeChanged.connect(self.refresh_themed_icons)

        # main window widgets
        self.home_button = self.ui.btn_home
        self.help_btn = self.ui.btn_dial_help

        self.l_insert_nitrokey = self.ui.label_insert_Nitrokey

        # set some props, initial enabled/visible, finally show()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        # hint for mypy
        self.tabs = self.ui.tabs
        for view in self.views:
            self.tabs.addTab(view.widget, view.title)
        self.tabs.currentChanged.connect(self.tab_changed)

        # On Windows without admin rights, CTAPHID is unavailable so the
        # passkeys tab cannot list/delete credentials — keep it disabled and
        # surface the reason via tooltip on hover.
        self.passkeys_admin_required = get_transport() == Transport.CCID
        if self.passkeys_admin_required:
            self.tabs.setTabToolTip(PASSKEYS_TAB_INDEX, passkeys_admin_required_message())

        # set some spacing between Nitrokey buttons
        self.ui.nitrokeyButtonsLayout.setSpacing(8)

        self.help_btn.clicked.connect(
            lambda: webbrowser.open("https://docs.nitrokey.com/nitrokeys/nitrokey3/")
        )
        self.home_button.clicked.connect(self.home_button_pressed)

        self.init_gui()
        self._startup_restart_view = None
        # Prefer the larger initial layout, but leave room for window
        # decorations and respect the current screen's logical work area.
        available = self.screen().availableGeometry()
        self.resize(
            min(self.width(), max(1, available.width() - 32)),
            min(self.height(), max(1, available.height() - 64)),
        )
        self.show()

        self.setup_signal_handling()

        check_ccid_config(self)

    def setup_language_menu(self) -> None:
        self.language_menu = self.menuBar().addMenu(translate("MainWindowActions", "Language"))
        self.language_actions = QActionGroup(self.language_menu)
        self.language_actions.setExclusive(True)
        selected = preferred_language()
        self._startup_language = selected
        for code, label in language_options().items():
            action = self.language_menu.addAction(label)
            action.setCheckable(True)
            action.setData(code)
            self.language_actions.addAction(action)
            action.setChecked(code == selected)
            action.triggered.connect(
                lambda checked, value=code: self.change_language(value) if checked else None
            )

    def change_language(self, code: str) -> None:
        if code != preferred_language() and not save_language(code):
            QtWidgets.QMessageBox.warning(
                self,
                translate("MainWindowActions", "Language"),
                translate("MainWindowActions", "The language preference could not be saved."),
            )
            previous = preferred_language()
            for action in self.language_actions.actions():
                action.setChecked(action.data() == previous)
            return
        # A dismissed or blocked restart can be requested again by selecting
        # the same pending language. Returning to the startup language needs
        # no restart, unless a temporary override is active.
        if code == self._startup_language and not language_override_active():
            return
        message = translate(
            "MainWindowActions",
            "Restart the Nitrokey App to apply the selected language. Unsaved changes will be lost.",
        )
        if language_override_active():
            message += "\n\n" + translate(
                "MainWindowActions",
                "A language override is active. Restart without NITROKEY_APP_LANGUAGE "
                "to use the saved preference.",
            )
        dialog = QtWidgets.QMessageBox(
            QtWidgets.QMessageBox.Icon.Information,
            translate("MainWindowActions", "Language"),
            message,
            QtWidgets.QMessageBox.StandardButton.Close,
            self,
        )
        restart_button = dialog.addButton(
            translate("MainWindowActions", "Restart App"),
            QtWidgets.QMessageBox.ButtonRole.AcceptRole,
        )
        dialog.setDefaultButton(restart_button)
        dialog.setEscapeButton(QtWidgets.QMessageBox.StandardButton.Close)
        dialog.exec()
        if dialog.clickedButton() is restart_button:
            self.request_language_restart()

    def request_language_restart(self) -> None:
        # A nested dialog runs the event loop: re-check busy state at the
        # moment the user actually chooses to restart.
        if self.is_update_running():
            self.info_box.set_error_status(update_in_progress_message())
            return
        if self.busy_count != 0:
            self.info_box.set_error_status(
                translate("MainWindowActions", "Device busy or operation cancelled")
            )
            return

        view = RestartView()
        if self.selected_device is not None:
            tab = self.tabs.currentIndex()
            section = self.settings_tab.restart_section() if tab == SETTINGS_TAB_INDEX else None
            view = RestartView(device_key(self.selected_device), tab, section)

        self._pending_restart = view
        if not self.close():
            self._pending_restart = None

    def restore_restart_view(self, view: RestartView) -> None:
        # Never select a different security key just because its list position
        # matches the old one. If the device disappeared, return to Home.
        if view.device is None:
            self.hide_device()
            return
        for data in self.device_manager:
            if device_key(data) == view.device:
                self.show_device(data, initial_tab=view.tab)
                if self.tabs.currentIndex() == SETTINGS_TAB_INDEX:
                    self.settings_tab.restore_section(view.settings_section)
                return
        self.hide_device()

    def setup_signal_handling(self) -> None:
        """Install a custom SIGINT handler for a clean shutdown.

        Python cannot run signal handlers while the Qt event loop is
        blocking, so a timer regularly hands control back to the interpreter
        to let pending signals be delivered.
        """
        signal.signal(signal.SIGINT, self.handle_sigint)

        self.signal_wakeup_timer = QTimer(self)
        self.signal_wakeup_timer.timeout.connect(lambda: None)
        self.signal_wakeup_timer.start(SIGNAL_WAKEUP_INTERVAL_MS)

    def is_update_running(self) -> bool:
        """Whether a firmware update is currently being executed.

        Interrupting an update may brick the device, so this is used to block
        both signal-triggered and regular application exits.
        """
        return any(device.updating for device in self.device_manager)

    def handle_sigint(self, sig: int, frame: FrameType | None) -> None:
        if self.is_update_running():
            logger.warning("Ignoring SIGINT: a firmware update is in progress")
            self.info_box.set_error_status(update_in_progress_message())
            return

        logger.info("Received SIGINT, closing application")
        self.close()

    def toggle_update_btn(self) -> None:
        device_count = len(self.device_manager)
        if device_count == 0:
            self.l_insert_nitrokey.show()
        self.overview_tab.set_update_enabled(device_count <= 1)

    def detect_added_devices(
        self, device_id: str | None = None, device_info: dict[str, str] | None = None
    ) -> None:
        interfaces = device_info.get(ID_USB_INTERFACES, ()) if device_info else ()
        ccid_classes = ("0b0000", "class_0b", "0x0b", "IOUSBHostFamily.kext")
        hid_classes = ("030000", "class_03", "0x03", "IOUSBHostFamily.kext")

        filter_success = False
        transport = get_transport()
        if transport == Transport.CCID:
            filter_class = ccid_classes
        elif transport == Transport.CTAPHID:
            filter_class = hid_classes
        else:
            typing.assert_never(transport)

        for interface in interfaces:
            if filter_success:
                break
            for f in filter_class:
                if f in interface.lower():
                    filter_success = True
                    break

        if not filter_success and interfaces:
            return

        # retry for up to 2secs
        for _tries in range(8):
            devs = self.device_manager.add()
            if devs:
                break
            sleep(0.25)

        if not devs:
            logger.info("failed adding device")
            return

        # add as nk3 device
        logger.info(f"{len(devs)} nk3 device(s) connected:")
        for i, dev in enumerate(devs):
            logger.info(f"device #{i + 1}: {dev}")

        self.trigger_update_devices.emit()

    def detect_removed_devices(
        self, device_id: str | None = None, device_info: dict[str, str] | None = None
    ) -> None:
        devs = self.device_manager.remove()
        if not devs:
            logger.info("failed removing device")
            return

        logger.info(f"nk3 disconnected: {devs}")
        self.trigger_update_devices.emit()

    @Slot()
    def refresh_devices(self) -> None:
        """clear `self.device_manager` and fully refresh devices"""
        self.selected_device = None
        self.device_manager.clear()

        self.detect_added_devices()

    @Slot()
    def update_devices(self) -> None:
        """update device button view based on `self.device_manager` contents"""

        # always clear right view on update_devices
        self.hide_device()
        self.selected_device = None

        for widget in self.device_buttons:
            widget.setParent(None)
            widget.destroy()
        self.device_buttons.clear()

        for device_data in self.device_manager:
            btn = Nk3Button(device_data, self.show_device)
            self.device_buttons.append(btn)
            self.ui.nitrokeyButtonsLayout.addWidget(btn)

            if not self.selected_device:
                self.selected_device = device_data

        if len(self.device_manager) > 0:
            self.l_insert_nitrokey.hide()
            self.hide_navigation()
            if self._startup_restart_view is not None:
                # Restore once, before refreshing the default device or tab.
                self.restore_restart_view(self._startup_restart_view)
                self._startup_restart_view = None
            elif self.selected_device:
                self.show_device(self.selected_device)
            self.toggle_update_btn()
        else:
            self.l_insert_nitrokey.show()

    @Slot(DeviceData)
    def refresh_device_label(self, data: DeviceData) -> None:
        for btn in self.device_buttons:
            if btn.data == data:
                btn.refresh_text()

        if self.selected_device == data:
            self.info_box.set_device(data.display_name)
            self.overview_tab.refresh(data, force=True)

    def init_gui(self) -> None:
        self.hide_device()
        self.detect_added_devices()

    def show_navigation(self) -> None:
        for btn in self.device_buttons:
            btn.fold()

        self.ui.vertical_navigation.setMinimumWidth(80)
        self.ui.vertical_navigation.setMaximumWidth(80)
        self.ui.btn_dial_help.hide()

        self.ui.main_logo.setFixedWidth(64)
        self.ui.main_logo.setFixedHeight(64)
        self.ui.main_logo.setContentsMargins(0, 0, 0, 0)

    def hide_navigation(self) -> None:
        for btn in self.device_buttons:
            btn.unfold()

        self.ui.vertical_navigation.setMinimumWidth(200)
        self.ui.vertical_navigation.setMaximumWidth(200)
        self.ui.btn_dial_help.show()

        self.ui.main_logo.setFixedWidth(190)
        self.ui.main_logo.setFixedHeight(200)
        self.ui.main_logo.setContentsMargins(30, 40, 40, 40)

    def show_device(self, data: DeviceData, *, initial_tab: int = 0) -> None:
        self.selected_device = data
        for btn in self.device_buttons:
            if btn.data == data:
                btn.setChecked(True)
            else:
                btn.setChecked(False)

        self.info_box.set_device(data.display_name)
        self.tabs.show()
        # Select the desired tab before any view refresh, to avoid starting
        # a read on the Overview tab and immediately switching to another.
        with QSignalBlocker(self.tabs):
            if self.selected_device.is_too_old:
                self.tabs.setTabVisible(1, True)
                self.tabs.setTabEnabled(1, False)
                self.tabs.setTabVisible(2, True)
                self.tabs.setTabEnabled(2, False)
                self.tabs.setTabEnabled(3, False)
            else:
                is_nk3 = self.selected_device.model == Model.NK3
                has_fido2 = self.selected_device.model in (Model.NK3, Model.NKPK)
                self.tabs.setTabVisible(1, is_nk3)
                self.tabs.setTabEnabled(1, is_nk3)
                self.tabs.setTabVisible(2, has_fido2)
                self.tabs.setTabEnabled(2, has_fido2 and not self.passkeys_admin_required)
                self.tabs.setTabEnabled(3, True)

            if (
                0 <= initial_tab < self.tabs.count()
                and self.tabs.isTabVisible(initial_tab)
                and self.tabs.isTabEnabled(initial_tab)
            ):
                self.tabs.setCurrentIndex(initial_tab)
            else:
                self.tabs.setCurrentIndex(0)
        self.info_box.pin_icon.setVisible(self.tabs.currentIndex() == 1)

        self.show_navigation()
        self.welcome_widget.hide()

        # enforce refreshing the current view
        view = self.views[self.tabs.currentIndex()]
        view.refresh(data, force=True)

        for btn in self.device_buttons:
            btn.set_stylesheet_small()

    def hide_device(self) -> None:
        self.selected_device = None

        self.info_box.hide_device()
        self.tabs.hide()
        self.hide_navigation()
        self.welcome_widget.show()

        for btn in self.device_buttons:
            btn.set_stylesheet_big()

    @Slot(int)
    def tab_changed(self, idx: int) -> None:
        view = self.views[self.tabs.currentIndex()]
        view.refresh(self.selected_device)

        if idx == 1:
            self.info_box.pin_icon.show()
        else:
            self.info_box.pin_icon.hide()

    # main-window callbacks
    @Slot()
    def home_button_pressed(self) -> None:
        self.hide_device()

    @Slot()
    def refresh_themed_icons(self) -> None:
        """re-resolve icons that have light/dark variants after a system theme switch"""
        self.info_box.refresh_theme()
        self.welcome_widget.refresh_icons()
        self.secrets_tab.refresh_icons()
        self.fido2_tab.refresh_icons()
        self.settings_tab.refresh_icons()

    def set_busy_after_delay(self) -> None:
        if self.busy_count == 0:
            return

        self.setCursor(QCursor(Qt.CursorShape.WaitCursor))
        self.home_button.setEnabled(False)
        self.tabs.setEnabled(False)

    @Slot(bool)
    def set_busy(self, busy: bool) -> None:
        if busy:
            self.busy_count = self.busy_count + 1
            QTimer.singleShot(100, self.set_busy_after_delay)
        else:
            self.busy_count = self.busy_count - 1

        self.language_menu.setEnabled(self.busy_count == 0)
        if self.busy_count == 0:
            self.unsetCursor()
            self.home_button.setEnabled(True)
            self.tabs.setEnabled(True)

        # TODO: setEnabled?
        # self.setEnabled(not busy)

    # error & exception handling
    @Slot(str, Exception)
    def handle_error(self, sender: str, exc: Exception) -> None:
        msg = f"{sender} - {exc}"
        self.info_box.set_error_status(msg)
        # self.user_err(msg, "Error", self)

    @Slot(type, BaseException, TracebackType)
    def handle_exception(
        self, ty: type[BaseException], e: BaseException, tb: TracebackType | None
    ) -> None:
        logger.error("Unhandled exception", exc_info=(ty, e, tb))

        dialog = ErrorDialog(self.log_file, self)
        dialog.set_exception(ty, e, tb)

    def closeEvent(self, event: QEvent) -> None:
        if self.is_update_running():
            logger.warning("Ignoring close request: a firmware update is in progress")
            self.info_box.set_error_status(update_in_progress_message())
            event.ignore()
            return

        if self._pending_restart is not None and self.busy_count != 0:
            self.info_box.set_error_status(
                translate("MainWindowActions", "Device busy or operation cancelled")
            )
            event.ignore()
            return

        threads = (
            self.overview_tab.worker_thread,
            self.settings_tab.worker_thread,
            self.secrets_tab.worker_thread,
            self.fido2_tab.worker_thread,
        )
        for thread in threads:
            thread.quit()
        if self._pending_restart is not None:
            # Do not let a second instance reopen the USB key while the first
            # one still has active workers. The language menu is idle-only.
            try:
                self._monitor.stop_monitoring()
            except Exception:
                logger.warning("Failed to stop USB monitoring before restart", exc_info=True)
            for thread in threads:
                thread.wait()
            self.restart_requested.emit(self._pending_restart)
        event.accept()
