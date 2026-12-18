"""Translation support for the Nitrokey App."""

import os
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QLibraryInfo, QLocale, QSettings, QTranslator

from nitrokeyapp.restart import LANGUAGE_ENV

CATALOG_DIR = Path(__file__).resolve().parent / "ui" / "i18n"
LANGUAGE_KEY = "ui/language"

_LANGUAGE_NAMES = {
    "en": "English",
    "de": "Deutsch",
    "es": "Español",
    "fr": "Français",
    "it": "Italiano",
    "ru": "Русский",
}


def tr(source: str) -> str:
    """Translate a user-facing Python string at the time it is displayed."""
    return QCoreApplication.translate("NitrokeyApp", source)


def language_options() -> dict[str, str]:
    """The original English UI and languages with a compiled catalog."""
    options = {"system": tr("System language"), "en": "English"}
    for path in sorted(CATALOG_DIR.glob("nitrokey_*.qm")):
        code = path.stem.removeprefix("nitrokey_")
        if code not in options:
            locale = QLocale(code)
            native_name = locale.nativeLanguageName()
            # Prefer short, conventional autonyms. New catalogs remain discoverable.
            options[code] = _LANGUAGE_NAMES.get(code) or (
                native_name[:1].upper() + native_name[1:] if native_name else code
            )
    return options


def language_settings() -> QSettings:
    return QSettings("Nitrokey", "Nitrokey App 2")


def preferred_language(settings: QSettings | None = None) -> str:
    if settings is None:
        settings = language_settings()
    code = str(settings.value(LANGUAGE_KEY, "system"))
    return code if code in language_options() else "system"


def save_language(code: str, settings: QSettings | None = None) -> bool:
    if code not in language_options():
        return False
    if settings is None:
        settings = language_settings()
    settings.setValue(LANGUAGE_KEY, code)
    settings.sync()
    return settings.status() == QSettings.Status.NoError


def install_translations(app: QCoreApplication) -> list[QTranslator]:
    """Install a matching catalog before constructing widgets.

    An environment override takes precedence over the stored preference.
    Keep the returned translators alive for the lifetime of the application.
    Missing catalogs leave the original English text intact.
    """
    language = os.environ.get(LANGUAGE_ENV) or preferred_language()
    locale = QLocale.system() if language == "system" else QLocale(language)
    language_code = locale.name().split("_")[0]
    translators: list[QTranslator] = []

    for code in dict.fromkeys((locale.name(), language_code)):
        translator = QTranslator(app)
        if translator.load(str(CATALOG_DIR / f"nitrokey_{code}.qm")):
            qt_translator = QTranslator(app)
            qt_path = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
            if qt_translator.load(f"qtbase_{language_code}", qt_path):
                app.installTranslator(qt_translator)
                translators.append(qt_translator)

            app.installTranslator(translator)
            translators.append(translator)
            break

    return translators


def language_override_active() -> bool:
    return bool(os.environ.get(LANGUAGE_ENV))
