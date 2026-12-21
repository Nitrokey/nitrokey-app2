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


# Use Qt’s native translate(context, source) signature so lupdate sees the context.
translate = QCoreApplication.translate


def language_options() -> dict[str, str]:
    """The original English UI and languages with a compiled catalog."""
    options = {"system": translate("LanguageSettings", "System language"), "en": "English"}
    for path in sorted(CATALOG_DIR.glob("nitrokey_*.qm")):
        code = path.stem.removeprefix("nitrokey_")
        translator = QTranslator()
        if not translator.load(str(path)) or translator.isEmpty():
            continue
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


def resolve_system_language(preferences: list[str], available: set[str]) -> str:
    """Honor the order of the system's preferred UI languages, including English."""
    for tag in preferences:
        name = QLocale(tag).name()
        language = name.split("_")[0]
        if language == "en":
            return "en"
        for code in (name, language):
            if code in available:
                return code
    return "en"


def install_translations(app: QCoreApplication) -> list[QTranslator]:
    """Select the UI language before creating widgets and retain both translators."""
    request = os.environ.get(LANGUAGE_ENV, "").strip() or preferred_language()
    system = QLocale.system()
    available = set(language_options())
    if request == "system":
        code = resolve_system_language(system.uiLanguages() or [system.name()], available)
        # Keep regional conventions even when the OS prefers another UI language.
        locale = system
    else:
        requested = QLocale(request)
        code = resolve_system_language([request], available)
        # A German speaker in Switzerland should retain Swiss number formats.
        if request == system.name().split("_")[0]:
            locale = system
        elif code == "en" and requested.language() != QLocale.Language.English:
            locale = QLocale("en")
        else:
            locale = requested
    QLocale.setDefault(locale)
    if code == "en":
        return []

    translator = QTranslator(app)
    if not translator.load(str(CATALOG_DIR / f"nitrokey_{code}.qm")) or translator.isEmpty():
        return []

    translators = []
    qt_translator = QTranslator(app)
    installed = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
    for directory in (installed, CATALOG_DIR):
        if qt_translator.load(str(directory / f"qtbase_{code}.qm")) and not qt_translator.isEmpty():
            app.installTranslator(qt_translator)
            translators.append(qt_translator)
            break
    app.installTranslator(translator)
    translators.append(translator)
    return translators


def language_override_active() -> bool:
    return bool(os.environ.get(LANGUAGE_ENV, "").strip())
