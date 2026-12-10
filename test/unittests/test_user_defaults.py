"""Unit tests for user-level default settings (``default_settings.ini``)."""

from __future__ import annotations

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_ORIGINAL_CWD = os.getcwd()
_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "src"))
if os.path.isdir(_SRC_DIR):
    os.chdir(_SRC_DIR)

_HAS_PYSIDE = importlib.util.find_spec("PySide6") is not None


class UserDefaultsRoundTripTests(unittest.TestCase):
    """``set_user_default`` persists to disk and ``get_user_default`` reads it back."""

    def setUp(self) -> None:
        """Redirect the user-defaults storage path to a temporary directory."""
        tmp = tempfile.mkdtemp(prefix="user_defaults_test_")
        self._tmp = Path(tmp)
        self.addCleanup(self._cleanup)
        from controller.file import user_defaults
        self._user_defaults = user_defaults
        self._patches = [
            mock.patch.object(user_defaults, "_USER_STORAGE_PATH", self._tmp),
            mock.patch.object(user_defaults, "_DEFAULTS_FILE", self._tmp / "default_settings.ini"),
        ]
        for p in self._patches:
            p.start()

    def _cleanup(self) -> None:
        for p in self._patches:
            p.stop()
        for child in self._tmp.glob("*"):
            child.unlink()
        self._tmp.rmdir()

    def test_get_returns_fallback_when_file_missing(self) -> None:
        """Missing ini file: ``get_user_default`` returns the supplied fallback."""
        self.assertEqual(
            self._user_defaults.get_user_default("hardware", "general_purpose_fader_column_count", "8"),
            "8",
        )

    def test_set_then_get_round_trips(self) -> None:
        """Values written via ``set_user_default`` are read back unchanged."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "16")
        self.assertEqual(
            self._user_defaults.get_user_default("hardware", "general_purpose_fader_column_count"),
            "16",
        )

    def test_set_writes_ini_file(self) -> None:
        """``set_user_default`` persists the value to the ini file on disk."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "0")
        ini_path = self._tmp / "default_settings.ini"
        self.assertTrue(ini_path.exists())
        content = ini_path.read_text(encoding="utf-8")
        self.assertIn("[hardware]", content)
        self.assertIn("general_purpose_fader_column_count = 0", content)

    def test_set_overwrites_previous_value(self) -> None:
        """A second ``set_user_default`` call replaces the previously stored value."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "8")
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "16")
        self.assertEqual(
            self._user_defaults.get_user_default("hardware", "general_purpose_fader_column_count"),
            "16",
        )

    def test_set_preserves_other_sections(self) -> None:
        """Writing a key does not clobber values stored under a different section."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "16")
        self._user_defaults.set_user_default("other", "flag", "yes")
        self.assertEqual(
            self._user_defaults.get_user_default("hardware", "general_purpose_fader_column_count"),
            "16",
        )
        self.assertEqual(self._user_defaults.get_user_default("other", "flag"), "yes")


@unittest.skipUnless(_HAS_PYSIDE, "BoardConfiguration requires PySide6")
class BoardConfigurationAppliesDefaultOnStartupTests(unittest.TestCase):
    """A freshly loaded show without the UI hint picks up the user default."""

    def setUp(self) -> None:
        """Redirect the user-defaults storage path to a temporary directory."""
        tmp = tempfile.mkdtemp(prefix="startup_defaults_test_")
        self._tmp = Path(tmp)
        self.addCleanup(self._cleanup)
        from controller.file import user_defaults
        self._user_defaults = user_defaults
        self._patches = [
            mock.patch.object(user_defaults, "_USER_STORAGE_PATH", self._tmp),
            mock.patch.object(user_defaults, "_DEFAULTS_FILE", self._tmp / "default_settings.ini"),
        ]
        for p in self._patches:
            p.start()

    def _cleanup(self) -> None:
        for p in self._patches:
            p.stop()
        for child in self._tmp.glob("*"):
            child.unlink()
        self._tmp.rmdir()

    def _fresh_board_configuration(self):  # noqa: ANN202 - typed via local import
        from model.board_configuration import BoardConfiguration
        return BoardConfiguration()

    def test_fallback_is_eight_when_no_default_and_no_hint(self) -> None:
        """Without a user default or show hint, the column count defaults to 8."""
        bc = self._fresh_board_configuration()
        self.assertEqual(bc.general_purpose_fader_column_count, 8)

    def test_loads_user_default_zero_when_hint_missing(self) -> None:
        """A stored user default of ``0`` is applied when no show hint is set."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "0")
        bc = self._fresh_board_configuration()
        self.assertEqual(bc.general_purpose_fader_column_count, 0)

    def test_loads_user_default_sixteen_when_hint_missing(self) -> None:
        """A stored user default of ``16`` is applied when no show hint is set."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "16")
        bc = self._fresh_board_configuration()
        self.assertEqual(bc.general_purpose_fader_column_count, 16)

    def test_show_hint_wins_over_user_default(self) -> None:
        """A per-show ui_hint overrides the user-level default."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "16")
        bc = self._fresh_board_configuration()
        bc.ui_hints["general_purpose_fader_column_count"] = "8"
        self.assertEqual(bc.general_purpose_fader_column_count, 8)

    def test_invalid_user_default_falls_back_to_eight(self) -> None:
        """Non-numeric user defaults fall back to the built-in default of 8."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "garbage")
        bc = self._fresh_board_configuration()
        self.assertEqual(bc.general_purpose_fader_column_count, 8)

    def test_unsupported_user_default_value_falls_back_to_eight(self) -> None:
        """Numeric values outside the supported set fall back to 8."""
        self._user_defaults.set_user_default("hardware", "general_purpose_fader_column_count", "12")
        bc = self._fresh_board_configuration()
        self.assertEqual(bc.general_purpose_fader_column_count, 8)


def tearDownModule() -> None:  # noqa: N802 - unittest hook naming
    """Restore the original working directory after the tests run."""
    os.chdir(_ORIGINAL_CWD)


if __name__ == "__main__":
    unittest.main()
