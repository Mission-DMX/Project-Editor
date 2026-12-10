"""XTouch bridge for the property-cue editor.

Owns the hardware integration that is only live while
:class:`PropertyCueEditor` is in preview mode:

* a short-lived ``BankSet`` whose fader columns reflect the currently
  selected ``(cue, step, node_paths, property_id)`` tuple -- rebuilt on
  every selection change,
* LED feedback for the buttons the operator can use (LATCH, GOTO, ALT,
  TOUCH, UP/DOWN/LEFT/RIGHT, ENTER). State is tracked by
  :class:`LedScope` so ``stop()`` resets all LEDs cleanly.
* modal handling for GOTO (arrows navigate steps instead of fixtures)
  and ALT (left/right cycles property tabs),
* a non-blocking duration dialog on TOUCH (stored on ``self._msgbox`` per
  the project's QMessageBox / QInputDialog pattern), and
* fader-driven write-through to the model, debounced by ~50 ms so bursts
  of hardware updates only restart the preview thread once.
"""

from __future__ import annotations

from logging import getLogger
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QDialog, QInputDialog

import proto.Console_pb2
from model.control_desk import BankSet, DeskColumn, FaderBank
from model.virtual_filters.property_cues.model.property_step import (
    ManualPropertyAssignment,
)

from ._fader_layouts import (
    ColumnBinding,
    build_columns_for_property,
    is_preset_assignment,
    write_back,
)
from ._led_scope import LedScope

if TYPE_CHECKING:
    from .widget import PropertyCueEditor


logger = getLogger(__name__)

# Buttons we illuminate while the editor is open (solid BS_ACTIVE).
_STATIC_LIT_BUTTONS: tuple[int, ...] = (
    proto.Console_pb2.ButtonCode.BTN_LATCH,
    proto.Console_pb2.ButtonCode.BTN_READOFF_GOTO,
    proto.Console_pb2.ButtonCode.BTN_ALT,
    proto.Console_pb2.ButtonCode.BTN_TOUCH,
    proto.Console_pb2.ButtonCode.BTN_UP_UP,
    proto.Console_pb2.ButtonCode.BTN_DOWN_DOWN,
    proto.Console_pb2.ButtonCode.BTN_LEFT_LEFT,
    proto.Console_pb2.ButtonCode.BTN_RIGHT_RIGHT,
    # CANCEL and SHIFT drive the editor's "clear assignment" and "save as new
    # cue" actions while preview is active. SAVE is deliberately not in this
    # list -- its global show-file-save meaning stays untouched.
    proto.Console_pb2.ButtonCode.BTN_CANCEL_CANCEL,
    proto.Console_pb2.ButtonCode.BTN_SHIFT,
)

_INVALIDATE_DEBOUNCE_MS = 50


class XTouchBridge(QObject):
    """Hardware-integration helper paired 1:1 with :class:`PropertyCueEditor`."""

    def __init__(self, editor: PropertyCueEditor) -> None:
        """Hold a weak-ish ref to the editor; don't assume Fish is running yet."""
        super().__init__(editor.get_widget() if hasattr(editor, "get_widget") else None)
        self._editor = editor
        self._broadcaster = None
        self._active = False
        self._goto_held = False
        self._alt_held = False
        self._bankset: BankSet | None = None
        self._led_scope: LedScope | None = None
        self._msgbox: QDialog | None = None
        self._invalidate_timer = QTimer(self)
        self._invalidate_timer.setSingleShot(True)
        self._invalidate_timer.setInterval(_INVALIDATE_DEBOUNCE_MS)
        self._invalidate_timer.timeout.connect(self._flush_invalidate)

    @property
    def is_active(self) -> bool:
        """Whether the bridge is currently wired to the hardware / broadcaster."""
        return self._active

    def start(self) -> None:
        """Begin owning the bank set and listening to hardware events."""
        if self._active:
            return
        from model.broadcaster import Broadcaster
        self._broadcaster = Broadcaster()
        self._active = True

        self._led_scope = LedScope(self._send_button)
        for btn in _STATIC_LIT_BUTTONS:
            self._led_scope.set(btn, proto.Console_pb2.ButtonState.BS_ACTIVE)
        self._refresh_enter_led()

        filter_id = getattr(self._editor._property_filter, "filter_id", None) or "preview"
        self._bankset = BankSet(
            description=f"PropCueEd {filter_id}",
            gui_controlled=True,
        )
        self._bankset.add_bank(FaderBank())
        self._bankset.link()
        self._bankset.activate()

        self._rebuild_columns()
        self._connect_signals()

    def stop(self) -> None:
        """Release hardware state and disconnect from the broadcaster."""
        if not self._active:
            return
        self._active = False
        self._disconnect_signals()
        if self._invalidate_timer.isActive():
            self._invalidate_timer.stop()
        self._close_msgbox()
        if self._led_scope is not None:
            try:
                self._led_scope.restore_all()
            finally:
                self._led_scope = None
        if self._bankset is not None:
            try:
                self._bankset.unlink()
            except Exception as exc:  # defensive -- unlink failure is non-fatal
                logger.debug("Bank set unlink failed: %s", exc)
            self._bankset = None
        self._broadcaster = None

    def notify_selection_changed(self, _step_index: int, _node_paths: list[str]) -> None:
        """Called by the editor on any step/fixture selection change."""
        if not self._active:
            return
        self._rebuild_columns()
        self._refresh_enter_led()

    def notify_property_tab_changed(self, _index: int) -> None:
        """Called by the editor when the property pane switches tabs."""
        if not self._active:
            return
        self._rebuild_columns()
        self._refresh_enter_led()

    def notify_assignment_applied(self) -> None:
        """Called after the on-screen Apply button fires -- ENTER goes solid."""
        if not self._active:
            return
        self._refresh_enter_led()

    def _rebuild_columns(self) -> None:
        if self._bankset is None:
            return
        cue = self._editor._selected_cue()
        step_index = (
            self._editor._step_tree.current_step_index()
            if self._editor._step_tree is not None
            else -1
        )
        property_id = (
            self._editor._property_pane.active_property_id()
            if self._editor._property_pane is not None
            else None
        )
        self._bankset.banks = []
        self._bankset.add_bank(FaderBank())

        if cue is None or step_index < 0 or step_index >= len(cue.steps) or property_id is None:
            self._bankset.update_required = True
            self._bankset.update()
            return

        step = cue.steps[step_index]
        node_paths = self._current_node_paths()
        primary = node_paths[0] if node_paths else ""
        fixtures = (
            self._editor._lookup_fixtures(primary)
            if hasattr(self._editor, "_lookup_fixtures")
            else []
        )

        columns = build_columns_for_property(
            property_id, step, node_paths, fixtures, self._on_column_changed,
        )
        scene = getattr(self._editor._property_filter, "scene", None) if self._editor._property_filter else None
        board_config = getattr(scene, "board_configuration", None) if scene is not None else None
        max_columns = board_config.general_purpose_fader_column_count if board_config is not None else 8
        if max_columns > 0:
            for col in columns:
                self._bankset.add_column_to_next_bank(col, max_columns_per_bank=max_columns)
        self._bankset.update_required = True
        self._bankset.update()

    def _current_node_paths(self) -> list[str]:
        paths = [""]
        if self._editor._property_pane is not None:
            _, paths = self._editor._property_pane.current_selection()
        if not paths:
            paths = [""]
        return paths

    def _on_column_changed(self, column: DeskColumn, binding: ColumnBinding) -> None:
        """Write-through from a fader/encoder/color change to the model."""
        if not self._active:
            return
        cue = self._editor._selected_cue()
        step_index = (
            self._editor._step_tree.current_step_index()
            if self._editor._step_tree is not None
            else -1
        )
        if cue is None or step_index < 0 or step_index >= len(cue.steps):
            return
        step = cue.steps[step_index]
        node_paths = self._current_node_paths()
        mutated = False
        for node_path in node_paths:
            if is_preset_assignment(step, node_path, binding.property_id):
                continue
            bucket = self._editor._property_pane.ensure_manual_bucket(
                binding.property_id, node_path,
            )
            if bucket is None:
                continue
            assignment = bucket.by_property.get(binding.property_id)
            if not isinstance(assignment, ManualPropertyAssignment):
                assignment = ManualPropertyAssignment(values={})
                bucket.by_property[binding.property_id] = assignment
            if write_back(binding, column, assignment):
                mutated = True
        if mutated and not self._invalidate_timer.isActive():
            self._invalidate_timer.start()

    def _flush_invalidate(self) -> None:
        if not self._active:
            return
        self._editor._invalidate_cache()
        self._refresh_enter_led()

    def _send_button(self, msg: proto.Console_pb2.button_state_change) -> None:
        try:
            from controller.network import NetworkManager
            NetworkManager().button_msg_to_x_touch(msg)
        except Exception as exc:  # pragma: no cover -- headless tests
            logger.debug("Skipping XTouch LED send (no NetworkManager): %s", exc)

    def _refresh_enter_led(self) -> None:
        """Set ENTER to blinking if the active property editor has pending edits."""
        if self._led_scope is None or self._editor._property_pane is None:
            return
        editor = self._editor._property_pane.active_editor()
        if editor is None:
            state = proto.Console_pb2.ButtonState.BS_SET_LED_NOT_ACTIVE
        elif self._editor_has_pending_edits(editor):
            state = proto.Console_pb2.ButtonState.BS_SET_LED_BLINKING
        else:
            state = proto.Console_pb2.ButtonState.BS_ACTIVE
        self._led_scope.set(proto.Console_pb2.ButtonCode.BTN_ENTER_ENTER, state)

    def _editor_has_pending_edits(self, editor: object) -> bool:
        """Compare the editor's widget state against the stored assignment."""
        try:
            built = editor._build_assignment()
        except Exception:
            return False
        if built is None:
            return False
        try:
            current = editor._current_assignment()
        except Exception:
            return False
        if current is None:
            return True
        try:
            return built.to_json() != current.to_json()
        except Exception:
            return built is not current

    def _connect_signals(self) -> None:
        bc = self._broadcaster
        bc.desk_latch_pressed.connect(self._on_latch)
        bc.desk_goto_pressed.connect(self._on_goto_pressed)
        bc.desk_goto_released.connect(self._on_goto_released)
        bc.desk_alt_pressed.connect(self._on_alt_pressed)
        bc.desk_alt_released.connect(self._on_alt_released)
        bc.desk_touch_pressed.connect(self._on_touch)
        bc.desk_arrow_pressed.connect(self._on_arrow)
        bc.desk_enter_pressed.connect(self._on_enter)
        bc.application_closing.connect(self.stop)

    def _disconnect_signals(self) -> None:
        bc = self._broadcaster
        if bc is None:
            return
        for sig, slot in (
            (bc.desk_latch_pressed, self._on_latch),
            (bc.desk_goto_pressed, self._on_goto_pressed),
            (bc.desk_goto_released, self._on_goto_released),
            (bc.desk_alt_pressed, self._on_alt_pressed),
            (bc.desk_alt_released, self._on_alt_released),
            (bc.desk_touch_pressed, self._on_touch),
            (bc.desk_arrow_pressed, self._on_arrow),
            (bc.desk_enter_pressed, self._on_enter),
            (bc.application_closing, self.stop),
        ):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass

    def _on_latch(self) -> None:
        if not self._active:
            return
        self._editor._add_step()

    def _on_goto_pressed(self) -> None:
        if not self._active:
            return
        self._goto_held = True
        if self._led_scope is not None:
            self._led_scope.set(
                proto.Console_pb2.ButtonCode.BTN_READOFF_GOTO,
                proto.Console_pb2.ButtonState.BS_SET_LED_BLINKING,
            )

    def _on_goto_released(self) -> None:
        self._goto_held = False
        if self._active and self._led_scope is not None:
            self._led_scope.set(
                proto.Console_pb2.ButtonCode.BTN_READOFF_GOTO,
                proto.Console_pb2.ButtonState.BS_ACTIVE,
            )

    def _on_alt_pressed(self) -> None:
        if not self._active:
            return
        self._alt_held = True
        if self._led_scope is not None:
            self._led_scope.set(
                proto.Console_pb2.ButtonCode.BTN_ALT,
                proto.Console_pb2.ButtonState.BS_SET_LED_BLINKING,
            )

    def _on_alt_released(self) -> None:
        self._alt_held = False
        if self._active and self._led_scope is not None:
            self._led_scope.set(
                proto.Console_pb2.ButtonCode.BTN_ALT,
                proto.Console_pb2.ButtonState.BS_ACTIVE,
            )

    def _on_arrow(self, direction: str) -> None:
        if not self._active:
            return
        tree = self._editor._step_tree
        pane = self._editor._property_pane
        if self._alt_held and direction in ("left", "right") and pane is not None:
            pane.cycle_tab(-1 if direction == "left" else 1)
            return
        if self._goto_held:
            if direction == "up" and tree is not None:
                tree.move_step_cursor(-1)
            elif direction == "down" and tree is not None:
                tree.move_step_cursor(1)
            return
        if tree is None:
            return
        if direction == "up":
            tree.move_fixture_cursor(-1)
        elif direction == "down":
            tree.move_fixture_cursor(1)
        elif direction == "left":
            tree.collapse_current_step()
        elif direction == "right":
            tree.expand_current_step()

    def _on_touch(self) -> None:
        """Open the non-blocking duration dialog for the current step."""
        if not self._active:
            return
        cue = self._editor._selected_cue()
        step_index = (
            self._editor._step_tree.current_step_index()
            if self._editor._step_tree is not None
            else -1
        )
        if cue is None or step_index < 0 or step_index >= len(cue.steps):
            return
        step = cue.steps[step_index]
        self._close_msgbox()
        parent = self._editor.get_widget() if hasattr(self._editor, "get_widget") else None
        dlg = QInputDialog(parent)
        dlg.setWindowTitle("Set step duration")
        dlg.setLabelText(f"Duration (s) for step {step_index + 1}")
        dlg.setInputMode(QInputDialog.InputMode.DoubleInput)
        dlg.setDoubleDecimals(3)
        dlg.setDoubleRange(0.025, 3600.0)
        dlg.setDoubleValue(step.duration_40hz / 40.0)
        dlg.setModal(False)
        self._msgbox = dlg
        dlg.finished.connect(self._on_duration_dialog_finished)
        dlg.show()

    def _on_duration_dialog_finished(self, code: int) -> None:
        dlg, self._msgbox = self._msgbox, None
        if dlg is None:
            return
        if code != QDialog.DialogCode.Accepted or not self._active:
            dlg.deleteLater()
            return
        cue = self._editor._selected_cue()
        step_index = (
            self._editor._step_tree.current_step_index()
            if self._editor._step_tree is not None
            else -1
        )
        if cue is None or step_index < 0 or step_index >= len(cue.steps):
            dlg.deleteLater()
            return
        step = cue.steps[step_index]
        step.duration_40hz = max(1, round(dlg.doubleValue() * 40.0))
        dlg.deleteLater()
        self._editor._invalidate_cache()
        self._editor._refresh_cue_table()
        if self._editor._step_tree is not None:
            self._editor._step_tree.refresh()

    def _close_msgbox(self) -> None:
        dlg, self._msgbox = self._msgbox, None
        if dlg is not None:
            try:
                dlg.close()
                dlg.deleteLater()
            except RuntimeError:
                pass

    def _on_enter(self) -> None:
        if not self._active or self._editor._property_pane is None:
            return
        self._editor._property_pane.apply_active()
        self._refresh_enter_led()
