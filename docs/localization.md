# Localization

The Nitrokey App uses Qt translation catalogs. It selects a catalog matching
the system locale at startup by default. The **Language** menu allows users to
select the system language, English, or any bundled translation. The selection
is saved locally. Choose **Restart App** in the confirmation dialog to apply
the selection immediately, or close the dialog and restart manually. When there is no
matching catalog, the original English strings are displayed. To temporarily
override the saved selection for testing:

```sh
NITROKEY_APP_LANGUAGE=de poetry run nitrokey-app2
NITROKEY_APP_LANGUAGE=en poetry run nitrokey-app2
```

The German translations live in `nitrokeyapp/ui/i18n/nitrokey_de.ts`. Qt loads
the compiled `.qm` file from the same directory. To update the German source
catalog and rebuild it:

```sh
python3 ci-scripts/update-translations.py de
poetry run pyside6-lrelease nitrokeyapp/ui/i18n/nitrokey_de.ts
```

The same commands can be used with another two-letter language code. Edit the
TS file using Qt Linguist or a text editor. Commit both the TS and compiled QM
files so that the normal package and standalone builds can include translations
without an extra build dependency.

Wrap Python UI messages in `tr("English source text")` from
`nitrokeyapp.i18n`. For dynamic messages, use named placeholders, for example
`tr("Version {version}").format(version=version)`. UI files are loaded using
Qt's built-in UI translation mechanism. Do not translate identifiers, values
that are compared in business logic, or user-supplied data. The password
algorithm selector stores identifiers separately from its visible labels.

The catalog checks and a non-destructive Qt UI smoke test can be run with:

```sh
QT_QPA_PLATFORM=offscreen poetry run python -m unittest discover -s tests -v
```

The Restart App button uses the saved menu preference, removing any temporary
language override from the restarted process. It waits for idle device workers
and does not restart during a firmware update. It restores the previously
selected device and tab (and settings section when available), or the Home
page if the device is no longer present. It does not retain PINs, passwords,
or unsaved changes. Some diagnostics and messages provided directly by
third-party libraries may remain in English.
