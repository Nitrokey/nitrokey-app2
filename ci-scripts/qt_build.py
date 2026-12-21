"""PEP 517 bridge for direct pip builds, including the offline Flatpak recipe.

Poetry's CLI uses its own builders, invoked via the Makefile. A pip build of
a source checkout bypasses those targets. Prepare the same data files and
delegate packaging and metadata to poetry-core, retaining pure Python wheels.
"""

import subprocess
import sys
from pathlib import Path

from poetry.core.masonry import api

prepare_metadata_for_build_wheel = api.prepare_metadata_for_build_wheel
prepare_metadata_for_build_editable = api.prepare_metadata_for_build_editable


def get_requires_for_build_wheel(config_settings=None):
    return [*api.get_requires_for_build_wheel(config_settings), "PySide6-Essentials>=6.6"]


get_requires_for_build_editable = get_requires_for_build_sdist = get_requires_for_build_wheel


def _compile():
    script = Path(__file__).with_name("update-translations.py")
    subprocess.run([sys.executable, str(script), "release"], check=True)


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    _compile()
    return api.build_wheel(wheel_directory, config_settings, metadata_directory)


def build_editable(wheel_directory, config_settings=None, metadata_directory=None):
    _compile()
    return api.build_editable(wheel_directory, config_settings, metadata_directory)


def build_sdist(sdist_directory, config_settings=None):
    _compile()
    return api.build_sdist(sdist_directory, config_settings)
