# Localization

Run `make init` in a fresh checkout. It installs the project dependencies and
compiles the Qt catalogs. Launch with `poetry run nitrokey-app2`.

## Choosing a language

The app follows the system's preferred UI languages in order, including English.
Regional variants such as French (Canada) can use the French catalog. System
mode keeps the system's number and date formats. English is the built-in
fallback for unsupported languages and unfinished messages.

Choose **Language** to set a local preference or return to **System language**.
**Restart App** applies the change immediately. You can also wait until the
next launch. The app allows a restart only while the device workers are idle.
It tries to restore the previous device, tab and settings section. If the
device has gone away, the app returns to Home. Unsaved edits, PINs and
passwords are discarded.

For a temporary override on Linux or macOS, run one of these commands.
Restarting from the language dialog clears the override.

```sh
NITROKEY_APP_LANGUAGE=de poetry run nitrokey-app2
NITROKEY_APP_LANGUAGE=en poetry run nitrokey-app2
```

## Editing translations

The editable catalogs are in `nitrokeyapp/ui/i18n/nitrokey_*.ts`. Open them
in Qt Linguist or a text editor. Commit the source catalogs. The build
generates the binary `.qm` files and bundles Qt's own dialog translations.

1. Run `make translations-update` after adding or changing UI messages.
   This invokes `pyside6-lupdate` on Python files and the active Qt forms.
2. Edit the translations. Mark drafts as unfinished to keep the English
   text in the application until they are ready.
3. Run `make test` to check the sources, compile with
   `pyside6-lrelease -nounfinished` and run the device-free Qt tests.
   For a quick rebuild alone, use `make translations-release`.

To add a language, generate a catalog using its language code. For example,
run `poetry run python ci-scripts/update-translations.py pt` for Portuguese.
Translate the entries and rebuild. The language menu discovers nonempty
compiled catalogs automatically. If Qt does not supply a matching
`qtbase` catalog, its standard dialogs may use English.

`make translations-check` compares the catalog keys with a fresh extraction
without rewriting your files. It checks contexts, placeholders and plural
forms. For a release that requires every translation to be finished, run
`poetry run python ci-scripts/update-translations.py check --strict`.

## Writing UI messages

Use literal context names and English source strings so Qt can extract them.
For example, use the following pattern in Python.

```python
from nitrokeyapp.i18n import translate

label = translate("DeviceOverview", "Version {version}").format(version=version)
```

In a QObject subclass, use `self.tr("Attempts left: %n", None, attempts)`
for a count. Supply each plural form requested by Qt Linguist. Keep named
Python fields and Qt placeholders intact. Qt translates the active
`.ui` forms when they load.

Keep identifiers, values used in device operations and user data separate
from translated labels. Map known SDK errors and firmware warnings using
`localize_error` and `localize_update_warning`. Unknown diagnostics retain
their original text, which may be in English.

## Checking distribution packages

`make build` compiles the translations, builds the wheel and source archive
with Poetry, and compares their catalogs byte for byte with the generated
files. Direct pip builds use a PEP 517 wrapper around poetry-core. An offline
build with `--no-build-isolation` needs poetry-core and PySide6 already
installed. The PyInstaller build targets and the Windows and macOS release
workflows also verify the packaged catalogs.

On systems without Make, after installing the dependencies with Poetry,
run the following commands with `QT_QPA_PLATFORM` set to `offscreen`.

```sh
poetry run python ci-scripts/update-translations.py check
poetry run python ci-scripts/update-translations.py release
poetry run python -m unittest discover -s tests -v
poetry build
poetry run python ci-scripts/check-package-translations.py
```
