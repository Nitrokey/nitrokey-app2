import logging
import typing
from contextlib import AbstractContextManager, contextmanager
from types import TracebackType
from typing import Generic, Iterator, TypeVar

from fido2.ctap2.base import Ctap2
from nitrokey import nk3, nkpk
from nitrokey.nk3 import NK3
from nitrokey.nkpk import NKPK
from nitrokey.trussed import (
    Model,
    Transport,
    TrussedBase,
    TrussedBootloader,
    TrussedDevice,
    Uuid,
    Version,
)
from nitrokey.trussed.admin_app import Status

from nitrokeyapp.device_label import read_label, sanitize_label
from nitrokeyapp.update import UpdateContext, UpdateGUI, UpdateResult, UpdateStatus
from nitrokeyapp.utils import get_transport

logger = logging.getLogger(__name__)

T = TypeVar("T")


class NoCloseWrapper(Generic[T]):
    def __init__(self, inner: AbstractContextManager[T]) -> None:
        self.inner = inner

    def __enter__(self) -> T:
        return self.inner.__enter__()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        pass


class DeviceData:
    def __init__(self, device: TrussedBase) -> None:
        self.path = device.path
        self.model = device.model
        self.updating = False

        self._status: Status | None = None
        self._uuid: Uuid | None = None
        self._version: Version | None = None
        self._device = device
        self.make_cred_uv_not_rqd = False

        # None if the device cannot store a label, "" if no label is set
        self.label: str | None = None

        if isinstance(self._device, TrussedDevice):
            self._status = self._device.admin.status()
            self._uuid = self._device.uuid()
            self._version = self._device.admin.version()
            self.label = read_label(self._device)

            ctaphid_device = self._device.ctaphid_device()
            if ctaphid_device is not None:
                ctap2 = Ctap2(ctaphid_device)
                self.make_cred_uv_not_rqd = ctap2.info.options.get("makeCredUvNotRqd", False)

    def __repr__(self) -> str:
        fields = {
            "path": self.path,
            "is_bootloader": self.is_bootloader,
            "uuid": self._uuid,
            "status": self._status,
            "version": self._version,
            "updating": self.updating,
        }
        fields_str = ", ".join([f"{key}={value}" for key, value in fields.items()])
        return f"DeviceData({fields_str})"

    @classmethod
    def list(cls) -> list["DeviceData"]:
        transport = get_transport()

        nk3_devices = [cls(dev) for dev in nk3.list(transport, exclusive=True)]
        nkpk_devices = [cls(dev) for dev in nkpk.list(transport, exclusive=True)]
        return nk3_devices + nkpk_devices

    @property
    def name(self) -> str:
        if self.is_bootloader:
            # desc = self.path.split("/")[-1]
            return f"{self.model} (BL)"
        else:
            return f"{self.model}: {self.uuid_prefix}"

    @property
    def display_label(self) -> str:
        return sanitize_label(self.label) if self.label else ""

    @property
    def display_name(self) -> str:
        label = self.display_label
        return f"{label} ({self.name})" if label else self.name

    @property
    def is_bootloader(self) -> bool:
        return isinstance(self._device, TrussedBootloader)

    @property
    def is_too_old(self) -> bool:
        if self.is_bootloader:
            return False

        try:
            assert self.name
            assert self.version
            assert self.status
            assert self.status.variant
            return False

        except Exception:
            return True

    @property
    def status(self) -> Status:
        assert isinstance(self._device, TrussedDevice)
        if not self._status:
            self._status = self._device.admin.status()
        return self._status

    @property
    def version(self) -> Version:
        assert isinstance(self._device, TrussedDevice)
        if not self._version:
            self._version = self._device.admin.version()

        return self._version

    @property
    def uuid(self) -> Uuid | None:
        assert isinstance(self._device, TrussedDevice)
        if not self._uuid:
            self._uuid = self._device.uuid()
        return self._uuid

    @property
    def uuid_prefix(self) -> str:
        """
        The prefix of the UUID that is constant even when switching between
        stable and test firmware.
        """
        assert isinstance(self._device, TrussedDevice)
        return str(self.uuid)[:5]

    def open(self) -> AbstractContextManager[TrussedDevice]:
        device: TrussedDevice | None = None
        if not isinstance(self._device, TrussedDevice):
            raise RuntimeError("Trying to open a device that is a bootloader")

        transport = self._device.transport
        if transport == Transport.CTAPHID:
            assert self.path is not None
            if self.model == Model.NK3:
                device = NK3.open(self.path)
            elif self.model == Model.NKPK:
                device = NKPK.open(self.path)

            if device:
                return device
            else:
                # TODO: improve error handling
                raise RuntimeError(f"Failed to open {self.model} device {self.uuid} at {self.path}")
        elif transport == Transport.CCID:
            if isinstance(self._device, NK3):
                return NoCloseWrapper(self._device)
            elif isinstance(self._device, NKPK):
                return NoCloseWrapper(self._device)
            else:
                raise RuntimeError(f"Unknown device model {self._device}")
        else:
            typing.assert_never(transport)

    @contextmanager
    def open_ctap2(self) -> Iterator[Ctap2]:
        with self.open() as device:
            ctaphid_device = device.ctaphid_device()
            if ctaphid_device is None:
                raise RuntimeError(
                    f"Failed to access CTAPHID device using transport {device.transport}"
                )
            yield Ctap2(ctaphid_device)

    def update(self, ui: UpdateGUI, image: str | None = None) -> UpdateResult:
        if self.path is None:
            return UpdateResult(
                self.model, UpdateStatus.ERROR, "Administrator rights are required for updating"
            )

        self.updating = True
        result = UpdateContext(self.path, self.model).update(ui, image)
        if result.status == UpdateStatus.SUCCESS:
            logger.info(f"{self.model} successfully updated")
        else:
            logger.error(f"{self.model} update failed: {result}")
        self.updating = False
        return result
