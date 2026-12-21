"""Localize known device errors using stable IDs and retain diagnostic details."""

import logging

from fido2.ctap import CtapError
from nitrokey.nk3.secrets_app import SecretsAppException, SecretsAppExceptionID
from nitrokey.trussed.updates import Warning

from nitrokeyapp.i18n import translate

logger = logging.getLogger(__name__)


def localize_error(exc: BaseException, *, standalone: bool = False) -> str:
    message = None
    if isinstance(exc, CtapError):
        message = _ctap_message(exc)
    elif isinstance(exc, SecretsAppException):
        message = _secrets_message(exc)
    if message is not None:
        logger.warning("%s: %s", type(exc).__name__, exc)
        return message
    # Keep unknown failures diagnosable, even if the SDK adds new error codes.
    detail = str(exc).strip()
    if not detail:
        return translate("DeviceErrors", "The operation failed.")
    if standalone:
        return translate("DeviceErrors", "The operation failed: {detail}").format(detail=detail)
    return detail


def _ctap_message(exc: CtapError) -> str | None:
    error = CtapError.ERR
    code = exc.code
    if code == error.PIN_INVALID:
        return translate("DeviceErrors", "The FIDO2 PIN is incorrect.")
    if code == error.PIN_BLOCKED:
        return translate("DeviceErrors", "The FIDO2 PIN is blocked.")
    if code == error.PIN_AUTH_BLOCKED:
        return translate(
            "DeviceErrors",
            "FIDO2 PIN authentication is temporarily blocked. Reconnect the Nitrokey.",
        )
    if code == error.PIN_AUTH_INVALID:
        return translate("DeviceErrors", "FIDO2 PIN authentication failed.")
    if code == error.UV_BLOCKED:
        return translate(
            "DeviceErrors", "User verification is blocked. Use the FIDO2 PIN if available."
        )
    if code == error.INVALID_OPTION:
        return translate("DeviceErrors", "The device rejected the selected option.")
    if code == error.PIN_NOT_SET:
        return translate("DeviceErrors", "No FIDO2 PIN is configured.")
    if code == error.PIN_POLICY_VIOLATION:
        return translate("DeviceErrors", "The new PIN does not meet the device's PIN requirements.")
    if code in (error.PIN_TOKEN_EXPIRED, error.PUAT_REQUIRED):
        return translate("DeviceErrors", "FIDO2 PIN authentication is required again.")
    if code == error.NO_CREDENTIALS:
        return translate("DeviceErrors", "No matching passkeys were found.")
    if code == error.KEY_STORE_FULL:
        return translate("DeviceErrors", "The FIDO2 credential storage is full.")
    if code in (error.USER_ACTION_TIMEOUT, error.ACTION_TIMEOUT, error.TIMEOUT):
        return translate("DeviceErrors", "The operation timed out. Please try again.")
    if code == error.UP_REQUIRED:
        return translate("DeviceErrors", "Touch the Nitrokey to confirm the operation.")
    if code in (error.OPERATION_DENIED, error.NOT_ALLOWED, error.KEEPALIVE_CANCEL):
        return translate("DeviceErrors", "The operation was denied or cancelled.")
    if code in (error.CHANNEL_BUSY, error.PROCESSING):
        return translate("DeviceErrors", "The device is busy. Please try again.")
    if code == error.INVALID_CHANNEL:
        return translate(
            "DeviceErrors", "The FIDO2 communication channel is invalid. Reconnect the Nitrokey."
        )
    if code in (error.INVALID_COMMAND, error.UNSUPPORTED_ALGORITHM, error.UNSUPPORTED_OPTION):
        return translate("DeviceErrors", "The requested operation is not supported by the device.")
    if code in (error.INVALID_PARAMETER, error.INVALID_LENGTH, error.INVALID_CBOR):
        return translate("DeviceErrors", "The device rejected the supplied data.")
    return None


def _secrets_message(exc: SecretsAppException) -> str | None:
    try:
        code = exc.to_id()
    except ValueError:
        return None

    error = SecretsAppExceptionID
    if code == error.VerificationFailed:
        return translate("DeviceErrors", "Verification failed. Check the PIN or code.")
    if code == error.OperationBlocked:
        return translate("DeviceErrors", "The device blocked the requested operation.")
    if code == error.SecurityStatusNotSatisfied:
        return translate("DeviceErrors", "Authentication is required before this operation.")
    if code == error.ConditionsOfUseNotSatisfied:
        return translate("DeviceErrors", "The conditions for this operation were not met.")
    if code in (error.NotFound, error.KeyReferenceNotFound):
        return translate("DeviceErrors", "The credential was not found on the device.")
    if code == error.NotEnoughMemory:
        return translate("DeviceErrors", "There is not enough space left on the device.")
    if code in (error.IncorrectDataParameter, error.WrongLength, error.IncorrectP1OrP2Parameter):
        return translate("DeviceErrors", "The device rejected the supplied data.")
    if code in (
        error.FunctionNotSupported,
        error.InstructionNotSupportedOrInvalid,
        error.ClassNotSupported,
    ):
        return translate("DeviceErrors", "The requested operation is not supported by the device.")
    return None


def localize_update_warning(warning: Warning) -> str:
    """Preserve the SDK's warning meaning and release note links."""
    logger.warning("Firmware update warning %s: %s", warning.value, warning.message)
    if warning == Warning.IFS_MIGRATION_V2:
        return translate(
            "DeviceErrors",
            "Not enough space on the internal filesystem to perform the firmware update. "
            "See the release notes for more information: {url}",
        ).format(url="https://github.com/Nitrokey/nitrokey-3-firmware/releases/tag/v1.8.2")
    if warning == Warning.MISSING_STATUS:
        return translate(
            "DeviceErrors",
            "Could not determine the device state as the current firmware is too old. "
            "Please update to firmware version v1.3.1 first.",
        )
    if warning == Warning.SDK_VERSION:
        return translate(
            "DeviceErrors",
            "Your Nitrokey SDK version is outdated. Please update this program to the latest "
            "version and try again.",
        )
    if warning == Warning.UPDATE_FROM_BOOTLOADER:
        return translate(
            "DeviceErrors",
            "The current state of the device cannot be checked as it is already in bootloader "
            "mode. Please review the release notes at: {url}",
        ).format(url="https://github.com/Nitrokey/nitrokey-3-firmware/releases")
    return warning.message
