"""Minimal LED-state bookkeeper for the property-cue XTouch bridge.

Remembers every button LED we turned on while the editor is open so
``restore_all`` can switch them back off when the editor stops previewing
or closes. The bridge pushes messages through the injected ``send``
callable (typically ``NetworkManager.button_msg_to_x_touch``) so the
helper stays decoupled from Qt and can be unit-tested without a Fish
connection.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import proto.Console_pb2

if TYPE_CHECKING:
    from collections.abc import Callable


class LedScope:
    """Track button LED states so they can be reset on exit."""

    def __init__(
        self,
        send: Callable[[proto.Console_pb2.button_state_change], None],
    ) -> None:
        """Store the message sender used for every ``set`` / ``restore_all`` call."""
        self._send = send
        self._active: dict[int, int] = {}

    def set(
        self,
        button: int,
        state: int = proto.Console_pb2.ButtonState.BS_ACTIVE,
    ) -> None:
        """Set ``button`` to ``state`` and remember it for restoration."""
        self._active[int(button)] = int(state)
        self._send(
            proto.Console_pb2.button_state_change(button=button, new_state=state),
        )

    def restore_all(self) -> None:
        """Send BS_SET_LED_NOT_ACTIVE for every button previously ``set``."""
        off = proto.Console_pb2.ButtonState.BS_SET_LED_NOT_ACTIVE
        for btn in list(self._active):
            self._send(proto.Console_pb2.button_state_change(button=btn, new_state=off))
        self._active.clear()

    def is_tracking(self, button: int) -> bool:
        """Return whether ``button`` is currently tracked (for tests)."""
        return int(button) in self._active

    def tracked_state(self, button: int) -> int | None:
        """Return the last state set for ``button`` or None if untracked."""
        return self._active.get(int(button))
