"""Persist cross-show user defaults in ``~/.local/share/missionDMX/default_settings.ini``."""

import configparser
import os
import tempfile
from contextlib import suppress

from controller.file.user_data_storage import (
    _USER_STORAGE_FILE_MODE,
    _USER_STORAGE_PATH,
    _ensure_storage_directory,
)

_DEFAULTS_FILE = _USER_STORAGE_PATH / "default_settings.ini"


def load_user_defaults() -> configparser.ConfigParser:
    """Read the user defaults file; returns an empty parser when the file is missing."""
    parser = configparser.ConfigParser()
    try:
        with _DEFAULTS_FILE.open("r", encoding="utf-8") as handle:
            parser.read_file(handle)
    except FileNotFoundError:
        pass
    return parser


def get_user_default(section: str, key: str, fallback: str | None = None) -> str | None:
    """Return the user default for ``section``/``key`` or ``fallback`` when not set."""
    parser = load_user_defaults()
    if parser.has_option(section, key):
        return parser.get(section, key)
    return fallback


def set_user_default(section: str, key: str, value: str) -> None:
    """Persist a user default to the INI file atomically."""
    parser = load_user_defaults()
    if not parser.has_section(section):
        parser.add_section(section)
    parser.set(section, key, value)
    _ensure_storage_directory()
    temp_fd, temp_name = tempfile.mkstemp(
        dir=_USER_STORAGE_PATH, prefix=_DEFAULTS_FILE.name + ".", suffix=".tmp",
    )
    try:
        with os.fdopen(temp_fd, "w", encoding="utf-8") as temp_file:
            parser.write(temp_file)
            temp_file.flush()
            os.fsync(temp_file.fileno())
        with suppress(OSError):
            os.chmod(temp_name, _USER_STORAGE_FILE_MODE)
        os.replace(temp_name, _DEFAULTS_FILE)
    except BaseException:
        with suppress(OSError):
            os.unlink(temp_name)
        raise
