"""Manage the editable Qt Linguist catalogs and build the runtime catalogs."""

import argparse
import re
import shutil
import string
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET

from PySide6.QtCore import QLibraryInfo, QTranslator

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "nitrokeyapp"
DIRECTORY = PACKAGE / "ui" / "i18n"
# Do not extract messages from obsolete UI forms that are still in the tree.
LOAD_UI = re.compile(r"""\bload_ui\(\s*["']([^"']+\.ui)["']""")
QT_PLACEHOLDER = re.compile(r"(?<!%)%L?(?:[1-9][0-9]?|n)")


def catalogs() -> list[Path]:
    paths = sorted(DIRECTORY.glob("nitrokey_*.ts"))
    if not paths:
        raise SystemExit("No Qt translation catalogs found")
    return paths


def language(path: Path) -> str:
    return path.stem.removeprefix("nitrokey_")


def tool(name: str) -> str:
    program = shutil.which(name, path=str(Path(sys.executable).parent)) or shutil.which(name)
    if not program:
        raise SystemExit(f"Missing {name}. Install PySide6 first.")
    return program


def update(paths: list[Path]) -> None:
    sources = sorted(PACKAGE.rglob("*.py"), key=Path.as_posix)
    forms = {name for p in sources for name in LOAD_UI.findall(p.read_text(encoding="utf-8"))}
    sources.extend(PACKAGE / "ui" / name for name in sorted(forms))
    subprocess.run(
        [
            tool("pyside6-lupdate"),
            *(p.relative_to(ROOT).as_posix() for p in sources),
            "-no-obsolete",
            "-locations",
            "absolute",
            "-source-language",
            "en",
            "-disable-heuristic",
            "similartext",
            "-ts",
            *(str(path) for path in paths),
        ],
        cwd=ROOT,
        check=True,
    )


def fields(text: str) -> Counter:
    return Counter(
        (field, conversion, spec)
        for _, field, spec, conversion in string.Formatter().parse(text)
        if field is not None
    )


def validate(path: Path, *, strict: bool = False) -> dict:
    root = ET.parse(path).getroot()
    code = language(path)
    if root.get("language", "").split("_", 1)[0] != code or code == "en":
        raise SystemExit(f"{path.name}: incorrect catalog language")
    messages = {}
    pending = 0
    for context in root.findall("context"):
        name = context.findtext("name", "")
        for message in context.findall("message"):
            source = message.findtext("source", "")
            key = (name, source, message.findtext("comment"), message.get("numerus") == "yes")
            location = f"{path.name} [{name}] {source[:80]!r}"
            if key in messages:
                raise SystemExit(f"{location}: duplicate message")
            translation = message.find("translation")
            if translation is None or translation.get("type") == "unfinished":
                messages[key] = []
                pending += 1
                continue
            if translation.get("type") in {"obsolete", "vanished"}:
                continue
            forms = translation.findall("numerusform") if key[3] else [translation]
            if not forms:
                raise SystemExit(f"{location}: no plural forms")
            texts = [form.text or "" for form in forms]
            for text in texts:
                if not text.strip():
                    raise SystemExit(f"{location}: mark empty translations as unfinished")
                if Counter(QT_PLACEHOLDER.findall(source)) != Counter(QT_PLACEHOLDER.findall(text)):
                    raise SystemExit(f"{location}: Qt placeholder mismatch")
                try:
                    if fields(source) != fields(text):
                        raise SystemExit(f"{location}: Python placeholder mismatch")
                except ValueError as exc:
                    raise SystemExit(f"{location}: invalid format string: {exc}") from exc
            messages[key] = texts
    if pending and strict:
        raise SystemExit(f"{path.name}: {pending} unfinished translations")
    print(f"{path.name}: {len(messages) - pending}/{len(messages)} translated, {pending} pending")
    return messages


def check(paths: list[Path], *, strict: bool = False) -> None:
    # Generate a fresh catalog without touching anyone's work in Qt Linguist.
    # Comparing keys ignores harmless line-number and XML formatting changes.
    with tempfile.TemporaryDirectory() as tmp:
        templates = [Path(tmp) / path.name for path in paths]
        update(templates)
        for path, template in zip(paths, templates, strict=True):
            actual = validate(path, strict=strict)
            expected = {}
            for context in ET.parse(template).findall("context"):
                for message in context.findall("message"):
                    key = (
                        context.findtext("name", ""),
                        message.findtext("source", ""),
                        message.findtext("comment"),
                        message.get("numerus") == "yes",
                    )
                    expected[key] = len(message.findall("translation/numerusform"))
            if not expected or actual.keys() != expected.keys():
                raise SystemExit(f"{path.name}: catalog out of date; run make translations-update")
            for key, count in expected.items():
                if key[3] and actual[key] and len(actual[key]) != count:
                    raise SystemExit(f"{path.name}: expected {count} plural forms for {key[1]!r}")


def verify_compiled(destination: Path, messages: dict) -> None:
    # Release the memory-mapped catalog before deleting its directory on Windows.
    translator = QTranslator()
    if not translator.load(str(destination)):
        raise SystemExit(f"{destination.name}: cannot open compiled catalog")
    for (context, source, comment, plural), translations in messages.items():
        if not translations:
            continue
        choices = (0, 1, 2, 5, 11, 21, 22, 101) if plural else (-1,)
        for n in choices:
            if translator.translate(context, source, comment, n) not in translations:
                raise SystemExit(f"{destination.name}: invalid translation for {source!r}")


def release(paths: list[Path]) -> None:
    """Compile finished entries only, and include Qt's own dialog translations."""
    qt_dir = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
    compiler = tool("pyside6-lrelease")
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp)
        for path in paths:
            messages = validate(path)
            destination = output / path.with_suffix(".qm").name
            subprocess.run(
                [compiler, "-nounfinished", str(path), "-qm", str(destination)], check=True
            )
            verify_compiled(destination, messages)
            qt_catalog = qt_dir / f"qtbase_{language(path)}.qm"
            if qt_catalog.is_file():
                shutil.copyfile(qt_catalog, output / qt_catalog.name)
            elif language(path) in {"de", "es", "fr", "it", "ru"}:
                raise SystemExit(f"Missing Qt dialog translations: {qt_catalog.name}")
            else:
                print(f"No Qt catalog for {language(path)}; standard dialogs may use English")
        built = {p.name for p in output.glob("*.qm")}
        for name in built:
            shutil.copyfile(output / name, DIRECTORY / name)
        for pattern in ("nitrokey_*.qm", "qtbase_*.qm"):
            for old in DIRECTORY.glob(pattern):
                if old.name not in built:
                    old.unlink()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", help="update, check, release, or a new language code")
    parser.add_argument("--strict", action="store_true", help="require 100%% translation in check")
    args = parser.parse_args()
    if args.command == "update":
        update(catalogs())
    elif args.command == "check":
        check(catalogs(), strict=args.strict)
    elif args.command == "release":
        release(catalogs())
    elif re.fullmatch(r"[a-z]{2,3}", args.command) and args.command != "en":
        DIRECTORY.mkdir(parents=True, exist_ok=True)
        update([DIRECTORY / f"nitrokey_{args.command}.ts"])
    else:
        parser.error("Use a two- or three-letter lowercase translation language code")
