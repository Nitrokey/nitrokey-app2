"""Refresh a Qt TS catalog from Python tr() calls and loaded .ui files.

Existing translations are kept, new messages are marked unfinished, and removed
messages are dropped. Compile the resulting file using pyside6-lrelease.
"""

import argparse
import ast
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1] / "nitrokeyapp"
UI_DIR = ROOT / "ui"


def update_catalog(path: Path, language: str) -> None:
    if path.exists():
        ts = ET.parse(path).getroot()
    else:
        ts = ET.Element("TS", version="2.1", language=language, sourcelanguage="en")
    known = {
        (ctx.findtext("name"), message.findtext("source")): message
        for ctx in ts.findall("context")
        for message in ctx.findall("message")
    }

    # Find Python strings and .ui files actually loaded by the application.
    messages: dict[str, set[str]] = {"NitrokeyApp": set()}
    ui_files = set()
    for path_py in sorted(ROOT.rglob("*.py")):
        tree = ast.parse(path_py.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not node.args:
                continue
            if isinstance(node.func, ast.Name) and node.func.id == "tr":
                messages["NitrokeyApp"].add(ast.literal_eval(node.args[0]))
            if isinstance(node.func, ast.Attribute) and node.func.attr == "load_ui":
                if isinstance(node.args[0], ast.Constant):
                    ui_files.add(node.args[0].value)
    for ui_file in sorted(ui_files):
        ui = ET.parse(UI_DIR / ui_file)
        context = ui.findtext("class")
        if context is None:
            continue
        messages.setdefault(context, set()).update(
            node.text
            for node in ui.iter("string")
            if node.text and node.get("notr") != "true"
        )

    for context in ts.findall("context"):
        ts.remove(context)
    for name, sources in sorted(messages.items()):
        context = ET.SubElement(ts, "context")
        ET.SubElement(context, "name").text = name
        for source in sorted(sources):
            message = known.get((name, source))
            if message is None:
                message = ET.Element("message")
                ET.SubElement(message, "source").text = source
                ET.SubElement(message, "translation", type="unfinished")
            context.append(message)

    ET.indent(ts, space="    ")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE TS>\n'
        + ET.tostring(ts, encoding="unicode")
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("language", help="Catalog language, e.g. de or fr")
    args = parser.parse_args()
    if not args.language.isalpha() or not 2 <= len(args.language) <= 3:
        parser.error("Use a two- or three-letter language code")
    update_catalog(UI_DIR / "i18n" / f"nitrokey_{args.language}.ts", args.language)
