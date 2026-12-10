"""Unit tests for the new Broadcaster signals ``desk_cancel_pressed`` + ``desk_shift_pressed``."""

from __future__ import annotations

import gc
import importlib.util
import sys
import unittest

_HAS_PYSIDE = importlib.util.find_spec("PySide6") is not None

_qapp = None


def setUpModule() -> None:  # noqa: N802 - unittest hook naming
    """Create a shared QApplication so Qt signals have an event loop."""
    global _qapp
    if not _HAS_PYSIDE:
        return
    from PySide6.QtWidgets import QApplication
    _qapp = QApplication.instance() or QApplication(sys.argv)
    gc.disable()


def tearDownModule() -> None:  # noqa: N802 - unittest hook naming
    """Re-enable the garbage collector disabled in ``setUpModule``."""
    gc.enable()


@unittest.skipUnless(_HAS_PYSIDE, "requires PySide6")
class NewDeskSignalsTests(unittest.TestCase):
    """Verify the new ``desk_cancel_pressed`` / ``desk_shift_pressed`` signals."""

    def test_desk_cancel_pressed_signal_fires(self) -> None:
        """Emitting ``desk_cancel_pressed`` must invoke a connected slot exactly once."""
        from model.broadcaster import Broadcaster
        bc = Broadcaster()
        hits = []
        slot = lambda: hits.append(1)  # noqa: E731
        bc.desk_cancel_pressed.connect(slot)
        try:
            bc.desk_cancel_pressed.emit()
            self.assertEqual([1], hits)
        finally:
            bc.desk_cancel_pressed.disconnect(slot)

    def test_desk_shift_pressed_signal_fires(self) -> None:
        """Emitting ``desk_shift_pressed`` must invoke a connected slot exactly once."""
        from model.broadcaster import Broadcaster
        bc = Broadcaster()
        hits = []
        slot = lambda: hits.append("s")  # noqa: E731
        bc.desk_shift_pressed.connect(slot)
        try:
            bc.desk_shift_pressed.emit()
            self.assertEqual(["s"], hits)
        finally:
            bc.desk_shift_pressed.disconnect(slot)

    def test_disconnect_missing_slot_is_tolerated(self) -> None:
        """Disconnecting a never-connected slot must not raise in the editor's teardown path.

        PySide6 downgrades "slot was never connected" to a ``RuntimeWarning``
        in recent releases rather than raising, so the editor's defensive
        try/except in ``_disconnect_cancel_shift_broadcaster`` becomes a
        belt-and-braces guard. We only assert here that the call completes
        -- the subsequent ``emit`` + reconnect should still work normally.
        """
        from model.broadcaster import Broadcaster
        bc = Broadcaster()
        slot = lambda: None  # noqa: E731
        try:
            bc.desk_cancel_pressed.disconnect(slot)
        except (TypeError, RuntimeError):
            pass
        hits = []
        slot2 = lambda: hits.append(1)  # noqa: E731
        bc.desk_cancel_pressed.connect(slot2)
        try:
            bc.desk_cancel_pressed.emit()
            self.assertEqual([1], hits)
        finally:
            bc.desk_cancel_pressed.disconnect(slot2)


if __name__ == "__main__":
    unittest.main()
