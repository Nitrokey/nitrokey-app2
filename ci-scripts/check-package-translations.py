"""Verify the actual app and Qt catalogs in Python and PyInstaller packages."""

import argparse
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CATALOG_DIR = ROOT / "nitrokeyapp" / "ui" / "i18n"


def catalogs() -> dict[str, bytes]:
    paths = {p.with_suffix(".qm") for p in CATALOG_DIR.glob("nitrokey_*.ts")}
    if not paths:
        raise SystemExit("No language catalogs to verify")
    paths.update(CATALOG_DIR / f"qtbase_{code}.qm" for code in ("de", "es", "fr", "it", "ru"))
    paths.update(CATALOG_DIR.glob("qtbase_*.qm"))
    return {p.relative_to(ROOT).as_posix(): p.read_bytes() for p in sorted(paths)}


def verify(file: Path, expected: dict[str, bytes]) -> None:
    if file.is_dir():
        # Windows onedir and macOS .app put data files under different roots.
        for name, content in expected.items():
            if not any(path.read_bytes() == content for path in file.glob(f"**/{name}")):
                raise SystemExit(f"{file.name}: missing or incorrect {name}")
    elif file.suffix == ".whl":
        with zipfile.ZipFile(file) as wheel:
            for name, content in expected.items():
                if wheel.read(name) != content:
                    raise SystemExit(f"{file.name}: incorrect {name}")
    elif file.name.endswith(".tar.gz"):
        with tarfile.open(file) as archive:
            for name, content in expected.items():
                matches = [m for m in archive.getmembers() if m.name.endswith("/" + name)]
                if len(matches) != 1:
                    raise SystemExit(f"{file.name}: missing or duplicate {name}")
                member = archive.extractfile(matches[0])
                if member is None or member.read() != content:
                    raise SystemExit(f"{file.name}: incorrect {name}")
    else:
        from PyInstaller.archive.readers import CArchiveReader

        bundle = CArchiveReader(str(file))
        for name, content in expected.items():
            if bundle.extract(name) != content:
                raise SystemExit(f"{file.name}: incorrect {name}")
    print(f"{file.name}: {len(expected)} application and Qt catalogs verified")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="*", type=Path)
    args = parser.parse_args()
    packages = args.packages
    if not packages:
        wheels = sorted((ROOT / "dist").glob("*.whl"))
        sdists = sorted((ROOT / "dist").glob("*.tar.gz"))
        if not wheels or not sdists:
            raise SystemExit("Build both a wheel and an sdist first (make build)")
        packages = wheels + sdists
    for package in packages:
        verify(package, catalogs())
