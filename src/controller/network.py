"""Module to handle connection with real-time software Fish."""

from __future__ import annotations

import queue
import xml.etree.ElementTree as ET
from logging import getLogger
from typing import TYPE_CHECKING, Self

from PySide6 import QtCore, QtNetwork
from PySide6.QtCore import QTimer

import proto.Console_pb2
import proto.DirectMode_pb2
import proto.Events_pb2
import proto.FilterMode_pb2
import proto.MessageTypes_pb2
import proto.RealTimeControl_pb2
import proto.UniverseControl_pb2
import varint
import x_touch
from model.broadcaster import Broadcaster
from model.filter import FilterTypeEnumeration

if TYPE_CHECKING:
    from PySide6.QtNetwork import QLocalSocket

    from model import Scene
    from model.control_desk import FaderBank
    from model.universe import Universe

logger = getLogger(__name__)


class _VarintIncompleteError(Exception):
    """Raised by :func:`_read_varint` when the buffer runs out mid-varint."""


def _read_varint(buf: bytes, offset: int) -> tuple[int, int]:
    """Read one little-endian protobuf-style varint starting at ``offset``.

    Returns ``(value, bytes_consumed)``. Raises :class:`_VarintIncompleteError`
    if ``buf`` ends before the varint's continuation bit clears (i.e.
    the header is split across two socket reads). Raises
    :class:`ValueError` if the varint would exceed the 10-byte cap
    (indicating actual stream corruption rather than a chunk boundary).
    """
    value = 0
    shift = 0
    pos = offset
    while True:
        if pos >= len(buf):
            raise _VarintIncompleteError
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not (byte & 0x80):
            return value, pos - offset
        shift += 7
        if shift >= 70:  # 10 bytes * 7 bits = 70; anything more is malformed
            raise ValueError(f"varint overflow at offset {offset}")


class NetworkManager(QtCore.QObject):
    """Handles connection to Fish.

    Two construction modes:

    * ``NetworkManager()`` returns the shared singleton pointed at the
      default live-fish socket (``/tmp/fish.sock``). Calling it repeatedly
      is cheap; only the first call initialises state. Only the singleton
      installs a ``_BroadcasterProxy`` that forwards its network-traffic
      signals to the global ``Broadcaster`` -- keeping existing subscribers
      that still listen on the broadcaster working unchanged.
    * ``NetworkManager(socket="/path/to/sock")`` returns a *fresh* instance
      bound to that socket, used by the visualizer-owned shadow (headless
      preview fish). Shadow instances do not install the proxy, so their
      traffic stays local to the owner and never mutates global state.
    """

    _singleton: Self | None = None

    # Signals describing network traffic (per-instance).
    status_updated: QtCore.Signal = QtCore.Signal(str)
    last_cycle_time_update: QtCore.Signal = QtCore.Signal(int)
    run_mode_changed: QtCore.Signal = QtCore.Signal(int)
    dmx_from_fish: QtCore.Signal = QtCore.Signal(proto.DirectMode_pb2.dmx_output)
    connection_state_updated: QtCore.Signal = QtCore.Signal(bool)
    active_scene_switched: QtCore.Signal = QtCore.Signal(int)
    switched_gui_wait_mode: QtCore.Signal = QtCore.Signal(bool)
    update_filter_parameter: QtCore.Signal = QtCore.Signal(proto.FilterMode_pb2.update_parameter)
    fish_event_received: QtCore.Signal = QtCore.Signal(proto.Events_pb2.event)
    event_sender_update: QtCore.Signal = QtCore.Signal(proto.Events_pb2.event_sender)

    def __new__(cls, socket: str | None = None) -> Self:
        """Return the singleton for no-arg calls, a fresh instance when a socket is given."""
        if socket is None:
            if cls._singleton is None:
                cls._singleton = super().__new__(cls)
            return cls._singleton
        return super().__new__(cls)

    def __init__(self, socket: str | None = None) -> None:
        """Network connection."""
        if socket is None and getattr(self, "_initialized", False):
            # Singleton re-entry: __init__ runs every __new__ call in Python; skip.
            return
        super().__init__()
        self._initialized = True
        self._is_singleton = socket is None
        self._server_name = socket or "/tmp/fish.sock"  # noqa: S108 not security relevant
        logger.info(
            "generate new Network Manager (singleton=%s, socket=%s)", self._is_singleton, self._server_name,
        )
        self._broadcaster: Broadcaster = Broadcaster()
        self._socket: QtNetwork.QLocalSocket = QtNetwork.QLocalSocket()
        self._message_queue: queue.Queue[tuple[bytes, proto.MessageTypes_pb2.MsgType]] = queue.Queue()

        self._last_run_mode = None
        self._last_active_scene: int = -1
        self._is_running: bool = False
        self._scene_switch_after_show_upload = False
        self._fish_status: str = ""
        self._socket.stateChanged.connect(self._on_state_changed)
        self._socket.errorOccurred.connect(on_error)
        self._socket.readyRead.connect(self._on_ready_read)

        if self._is_singleton:
            # Only the singleton wires itself to the global editor-wide
            # broadcaster. Shadow instances are driven by their owner via
            # direct method calls -- they must not see editor-wide input
            # events, otherwise a user action would be executed twice
            # (once on live fish, once on the sandbox).
            self._broadcaster.send_universe.connect(self._generate_universe)
            self._broadcaster.send_universe_value.connect(self._send_universe)
            self._broadcaster.send_request_dmx_data.connect(self._react_request_dmx_data)
            self._broadcaster.change_run_mode.connect(self.update_state)
            self._broadcaster.request_main_brightness_fader_update.connect(self.set_main_brightness_fader_position)
            self._broadcaster.view_to_file_editor.connect(
                lambda: self.update_state(proto.RealTimeControl_pb2.RunMode.RM_FILTER),
            )
            self._broadcaster.view_to_show_player.connect(
                lambda: self.update_state(proto.RealTimeControl_pb2.RunMode.RM_FILTER),
            )
            self._broadcaster.view_to_console_mode.connect(
                lambda: self.update_state(proto.RealTimeControl_pb2.RunMode.RM_DIRECT),
            )

            self._broadcaster.transmitting_show_file.connect(self.transmit_show_file)
            self._broadcaster.change_active_scene.connect(self.enter_scene)

            x_touch.XTouchMessages(self._broadcaster, self.button_msg_to_x_touch)

            # Forward per-instance network-traffic signals to the global
            # broadcaster for all existing subscribers that read from there.
            self._broadcaster_proxy = _BroadcasterProxy(self, self._broadcaster)

        self._gui_update_ready_queue: list[proto.FilterMode_pb2.update_parameter] = []
        self._in_ready_wait_mode: bool = False
        # Buffer for partial messages: ``readyRead`` can fire with less
        # than one framing header's worth of bytes, and fish's 55 Hz
        # state updates reliably straddle chunk boundaries once the
        # scene is live. The previous implementation lost sync the
        # first time that happened and interpreted every subsequent
        # byte as a message type -- yielding the sporadic
        # ``Received not implemented message type: 95 / 110 / ...``
        # warnings and dropping the GUI connection for the rest of
        # the show.
        self._read_buffer: bytes = b""

    @property
    def is_running(self) -> bool:
        """Check if the Fish socket is already running."""
        return self._is_running

    def enter_readymode(self, send_immediately: bool = True) -> None:
        """Enter the readymode."""
        if self._in_ready_wait_mode:
            return
        self._in_ready_wait_mode = True
        self.switched_gui_wait_mode.emit(True)
        msg = proto.RealTimeControl_pb2.readymode_update()
        msg.cause = proto.RealTimeControl_pb2.ReadymodeUpdateCause.RUC_ENTERED
        self._enqueue_message(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_READYMODE_UPDATE)
        if send_immediately:
            self.push_messages()

    @property
    def in_readymode(self) -> bool:
        """Returns true if the ready mode is in progress."""
        return self._in_ready_wait_mode

    def abort_readymode(self, send_immediately: bool = True) -> None:
        """Abort the ready mode."""
        if self._in_ready_wait_mode:
            self._in_ready_wait_mode = False
            self.switched_gui_wait_mode.emit(False)
            self._gui_update_ready_queue.clear()
            msg = proto.RealTimeControl_pb2.readymode_update()
            msg.cause = proto.RealTimeControl_pb2.ReadymodeUpdateCause.RUC_ABORTED
            self._enqueue_message(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_READYMODE_UPDATE)
            if send_immediately:
                self.push_messages()

    def commit_readymode(self, send_immediately: bool = True) -> None:
        """Commit the ready mode."""
        if self._in_ready_wait_mode:
            self._in_ready_wait_mode = False
            self.switched_gui_wait_mode.emit(False)
            for msg in self._gui_update_ready_queue:
                self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_UPDATE_PARAMETER)
            self._gui_update_ready_queue.clear()
            msg = proto.RealTimeControl_pb2.readymode_update()
            msg.cause = proto.RealTimeControl_pb2.ReadymodeUpdateCause.RUC_COMMITED
            self._enqueue_message(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_READYMODE_UPDATE)
            if send_immediately:
                self.push_messages()

    def change_server_name(self, name: str) -> None:
        """Change Fish socket name.

        Args:
            name: New socket name.

        """
        self._server_name = name

    def start(self, active: bool = False) -> None:
        """Establish a connection with the current Fish socket."""
        if self._socket.state() != QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
            logger.info("connect local socket to Server: %s", self._server_name)
            self._socket.connectToServer(self._server_name)
            if self._socket.state() == QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
                self._is_running = True
            else:
                return
            if self._is_singleton:
                # Shadow instances skip the global bank-set replay: their owner
                # drives commit_all_bank_sets_to(self) explicitly as part of
                # bootstrap, with the right ordering relative to show upload
                # and scene entry.
                from model.control_desk import commit_all_bank_sets

                commit_all_bank_sets()
            if active:
                self.push_messages()

    def disconnect(self) -> None:
        """Disconnect from the Fish socket."""
        logger.info("disconnect local socket from Server")
        self._socket.disconnectFromServer()
        self._is_running = False

    def _send_universe(self, universe: Universe) -> None:
        """Send the current DMX data of a universe.

        Args:
            universe: Universe to send to Fish.

        """
        if self._socket.state() == QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
            msg = proto.DirectMode_pb2.dmx_output(
                universe_id=universe.universe_proto.id,
                channel_data=[channel.value for channel in universe.channels],
            )

            self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_DMX_OUTPUT)

    def request_dmx(self, universe: Universe) -> None:
        """Ask fish to send the current DMX output for ``universe``.

        Public wrapper used by consumers (notably the visualizer when it talks
        to its private shadow NetworkManager directly, bypassing the global
        broadcaster) to drive the polling path without re-emitting a signal.
        """
        self._react_request_dmx_data(universe)

    def _react_request_dmx_data(self, universe: Universe) -> None:
        """Send a request for DMX data of a universe.

        Args:
            universe: Universe to send to Fish.

        """
        if self._socket.state() == QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
            msg = proto.DirectMode_pb2.request_dmx_data(universe_id=universe.id)
            self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_REQUEST_DMX_DATA)

    def _generate_universe(self, universe: Universe) -> None:
        """Send a new universe to the Fish socket."""
        if self._socket.state() == QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
            self._send_with_format(universe.universe_proto.SerializeToString(), proto.MessageTypes_pb2.MSGT_UNIVERSE)

    def button_msg_to_x_touch(self, msg: proto.Console_pb2.button_state_change) -> None:
        """Push a button control message to the X-Touch.

        Args:
            msg: The button state change to propagate.

        """
        if self._socket.state() == QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
            self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_BUTTON_STATE_CHANGE)

    def _send_with_format(self, msg: bytes, msg_type: proto.MessageTypes_pb2.MsgType, push_direct: bool = True) -> None:
        """Send message in correct format to fish."""
        self._enqueue_message(msg, msg_type)
        if push_direct:
            self.push_messages()

    def push_messages(self) -> None:
        """Push the queued messages to Fish.

        Call this method from the GUI thread.
        """
        while not self._message_queue.empty():
            msg, msg_type = self._message_queue.get()
            logger.debug("message to send: %s with type: %s", msg, msg_type)
            if self._socket.state() == QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
                self._socket.write(varint.encode(msg_type) + varint.encode(len(msg)) + msg)
            else:
                logger.error("not Connected with fish server")

    def _enqueue_message(self, msg: bytes, msg_type: proto.MessageTypes_pb2.MsgType) -> None:
        """Push a message to the send queue.

        Args:
            msg: The message to enqueue.
            msg_type: The type of the message to enqueue.

        """
        self._message_queue.put((msg, msg_type))

    def _on_ready_read(self) -> None:
        """Process incoming data.

        Fish writes each message as ``varint(msg_type) + varint(msg_len) + body``
        and emits one ``write_data`` call per message. On the Python side
        ``QLocalSocket.readyRead`` can still deliver less than a full message
        (or several messages concatenated) because the stream is coalesced by
        the kernel. This loop keeps a persistent ``_read_buffer`` and decodes
        however many complete messages it finds -- anything incomplete stays
        in the buffer for the next ``readyRead``.
        """
        chunk = bytes(self._socket.readAll())
        if not chunk:
            return
        self._read_buffer += chunk
        while True:
            parsed = self._try_parse_one_message(self._read_buffer)
            if parsed is None:
                break  # need more bytes to complete the next message
            msg_type, msg, consumed = parsed
            self._read_buffer = self._read_buffer[consumed:]
            try:
                match msg_type:
                    case proto.MessageTypes_pb2.MSGT_CURRENT_STATE_UPDATE:
                        message: proto.RealTimeControl_pb2.current_state_update = (
                            proto.RealTimeControl_pb2.current_state_update()
                        )
                        message.ParseFromString(bytes(msg))
                        self._fish_update(message)
                    case proto.MessageTypes_pb2.MSGT_LOG_MESSAGE:
                        message: proto.RealTimeControl_pb2.long_log_update = proto.RealTimeControl_pb2.long_log_update()
                        message.ParseFromString(bytes(msg))
                        self._log_fish(message)
                    case proto.MessageTypes_pb2.MSGT_BUTTON_STATE_CHANGE:
                        message: proto.Console_pb2.button_state_change = proto.Console_pb2.button_state_change()
                        message.ParseFromString(bytes(msg))
                        self._button_clicked(message)
                    case proto.MessageTypes_pb2.MSGT_DESK_UPDATE:
                        message: proto.Console_pb2.desk_update = proto.Console_pb2.desk_update()
                        message.ParseFromString(bytes(msg))
                        self._handle_desk_update(message)
                    case proto.MessageTypes_pb2.MSGT_UPDATE_COLUMN:
                        message: proto.Console_pb2.fader_column = proto.Console_pb2.fader_column()
                        message.ParseFromString(bytes(msg))
                        from model.control_desk import BankSet

                        BankSet.handle_column_update_message(message)
                    case proto.MessageTypes_pb2.MSGT_UPDATE_PARAMETER:
                        message: proto.FilterMode_pb2.update_parameter = proto.FilterMode_pb2.update_parameter()
                        message.ParseFromString(bytes(msg))
                        self.update_filter_parameter.emit(message)
                    case proto.MessageTypes_pb2.MSGT_DMX_OUTPUT:
                        message: proto.DirectMode_pb2.dmx_output = proto.DirectMode_pb2.dmx_output()
                        message.ParseFromString(bytes(msg))
                        self.dmx_from_fish.emit(message)
                    case proto.MessageTypes_pb2.MSGT_EVENT_SENDER_UPDATE:
                        message: proto.Events_pb2.event_sender = proto.Events_pb2.event_sender()
                        message.ParseFromString(bytes(msg))
                        self.event_sender_update.emit(message)
                    case proto.MessageTypes_pb2.MSGT_EVENT:
                        message: proto.Events_pb2.event_sender = proto.Events_pb2.event()
                        message.ParseFromString(bytes(msg))
                        self.fish_event_received.emit(message)
                    case proto.MessageTypes_pb2.MSGT_READYMODE_UPDATE:
                        msg_p: proto.RealTimeControl_pb2.readymode_update = proto.RealTimeControl_pb2.readymode_update()
                        msg_p.ParseFromString(bytes(msg))
                        match msg_p.cause:
                            case proto.RealTimeControl_pb2.RUC_COMMITED:
                                self.commit_readymode(False)
                            case proto.RealTimeControl_pb2.RUC_ABORTED:
                                self.abort_readymode(False)
                            case proto.RealTimeControl_pb2.RUC_ENTERED:
                                self.enter_readymode(False)
                    case _:
                        logger.warning("Received not implemented message type: %s", msg_type)
            except Exception as e:
                logger.exception("Failed to parse message.", exc_info=e, stack_info=True)
        self.push_messages()

    @staticmethod
    def _try_parse_one_message(buf: bytes) -> tuple[int, bytes, int] | None:
        """Extract one complete fish message from ``buf``.

        Returns ``(msg_type, body, bytes_consumed)`` when ``buf`` holds at
        least one complete message, or ``None`` when the buffer ends
        mid-framing-header or mid-body. Mid-varint reads raise no
        exception: the caller keeps the buffer and waits for the next
        chunk to arrive on ``readyRead``.
        """
        try:
            msg_type, type_len = _read_varint(buf, 0)
            msg_len, len_len = _read_varint(buf, type_len)
        except _VarintIncompleteError:
            return None
        header_len = type_len + len_len
        end = header_len + msg_len
        if len(buf) < end:
            return None
        return msg_type, buf[header_len:end], end

    def _fish_update(self, msg: proto.RealTimeControl_pb2.current_state_update) -> None:
        """Return the current state of Fish.

        Args:
            msg: Message from Fish.

        """
        self.last_cycle_time_update.emit(int(msg.last_cycle_time))
        new_message: str = msg.last_error
        if self._fish_status != new_message:
            self.status_updated.emit(new_message)
            self._fish_status = new_message
        if msg.current_state != self._last_run_mode:
            self._last_run_mode = msg.current_state
            self.run_mode_changed.emit(int(msg.current_state))
        if msg.current_scene != self._last_active_scene or self._scene_switch_after_show_upload:
            self._scene_switch_after_show_upload = False
            self._last_active_scene = msg.current_scene
            self.active_scene_switched.emit(msg.current_scene)

    def _log_fish(self, msg: proto.RealTimeControl_pb2.long_log_update) -> None:
        """Handle long Log messages from Fish.

        Args:
            msg: Message from Fish.

        """
        match msg.level:
            case proto.RealTimeControl_pb2.LogLevel.LL_INFO:
                logger.info(msg.what)
            case proto.RealTimeControl_pb2.LogLevel.LL_DEBUG:
                logger.debug(msg.what)
            case proto.RealTimeControl_pb2.LogLevel.LL_ERROR:
                logger.error(msg.what)
            case proto.RealTimeControl_pb2.LogLevel.LL_WARNING:
                logger.warning(msg.what)

    def _button_clicked(self, msg: proto.Console_pb2.button_state_change) -> None:
        """Handle incoming button events.

        Args:
            msg: The raw message to handle.

        """
        if msg.new_state == proto.Console_pb2.ButtonState.BS_BUTTON_PRESSED:
            match msg.button:
                case proto.Console_pb2.ButtonCode.BTN_PLUGIN_PATCH:
                    self._broadcaster.view_to_patch_menu.emit()
                case proto.Console_pb2.ButtonCode.BTN_TRACK_CONSOLE:
                    self._broadcaster.view_to_console_mode.emit()
                case proto.Console_pb2.ButtonCode.BTN_REV_LASTCUE:
                    self._broadcaster.desk_media_rev_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_FF_NEXTCUE:
                    self._broadcaster.desk_media_forward_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_STOP_STOPCUE:
                    self._broadcaster.desk_media_stop_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_PLAY_RUNCUE:
                    self._broadcaster.desk_media_play_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_REC_RECFRAME:
                    self._broadcaster.desk_media_rec_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_SCRUB_JOGWHEELMODESWITCH:
                    self._broadcaster.desk_media_scrub_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_ENTER_ENTER:
                    self._broadcaster.desk_enter_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_REPLACE_TEMPERATURE:
                    self._broadcaster.view_to_temperature.emit()
                case proto.Console_pb2.ButtonCode.BTN_DROP_COLOR:
                    self._broadcaster.view_to_color.emit()
                case proto.Console_pb2.ButtonCode.BTN_SAVE_SAVE:
                    self._broadcaster.save_button_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_CANCEL_CANCEL:
                    self._broadcaster.desk_cancel_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_SHIFT:
                    self._broadcaster.desk_shift_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_PAN_EDITSHOW:
                    self._broadcaster.view_to_file_editor.emit()
                case proto.Console_pb2.ButtonCode.BTN_EQ_SHOWUI:
                    self._broadcaster.view_to_show_player.emit()
                case btn if btn in [
                    proto.Console_pb2.ButtonCode.BTN_F1_F1,
                    proto.Console_pb2.ButtonCode.BTN_F2_F2,
                    proto.Console_pb2.ButtonCode.BTN_F3_F3,
                    proto.Console_pb2.ButtonCode.BTN_F4_F4,
                    proto.Console_pb2.ButtonCode.BTN_F5_F5,
                    proto.Console_pb2.ButtonCode.BTN_F6_F6,
                    proto.Console_pb2.ButtonCode.BTN_F7_F7,
                    proto.Console_pb2.ButtonCode.BTN_F8_F8,
                ]:
                    self._broadcaster.desk_f_key_pressed.emit(
                        int(msg.button) - int(proto.Console_pb2.ButtonCode.BTN_F1_F1)
                    )
                case proto.Console_pb2.ButtonCode.BTN_LATCH:
                    self._broadcaster.desk_latch_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_READOFF_GOTO:
                    self._broadcaster.desk_goto_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_ALT:
                    self._broadcaster.desk_alt_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_TOUCH:
                    self._broadcaster.desk_touch_pressed.emit()
                case proto.Console_pb2.ButtonCode.BTN_UP_UP:
                    self._broadcaster.desk_arrow_pressed.emit("up")
                case proto.Console_pb2.ButtonCode.BTN_DOWN_DOWN:
                    self._broadcaster.desk_arrow_pressed.emit("down")
                case proto.Console_pb2.ButtonCode.BTN_LEFT_LEFT:
                    self._broadcaster.desk_arrow_pressed.emit("left")
                case proto.Console_pb2.ButtonCode.BTN_RIGHT_RIGHT:
                    self._broadcaster.desk_arrow_pressed.emit("right")
                case _:
                    pass
        else:
            match msg.button:
                case proto.Console_pb2.ButtonCode.BTN_SCRUB_JOGWHEELMODESWITCH:
                    self._broadcaster.desk_media_scrub_released.emit()
                case proto.Console_pb2.ButtonCode.BTN_READOFF_GOTO:
                    self._broadcaster.desk_goto_released.emit()
                case proto.Console_pb2.ButtonCode.BTN_ALT:
                    self._broadcaster.desk_alt_released.emit()
                case _:
                    pass

    def _handle_desk_update(self, msg: proto.Console_pb2.desk_update) -> None:
        """Process incoming fader state changes.

        Args:
            msg: The message to process.

        """
        # TODO handle update of selected column
        if msg.jogwheel_change_since_last_update < 0:
            for _ in range(msg.jogwheel_change_since_last_update * -1):
                self._broadcaster.jogwheel_rotated_left.emit()
        else:
            for _ in range(msg.jogwheel_change_since_last_update):
                self._broadcaster.jogwheel_rotated_right.emit()
        if msg.selected_column_id:
            self._broadcaster.select_column_id.emit(msg.selected_column_id)
        else:
            self._broadcaster.view_leave_colum_select.emit()
        if not self._message_queue.empty():
            self.push_messages()

    def _on_state_changed(self) -> None:
        """Start or stop sending messages when the connection state changes."""
        try:
            self.connection_state_updated.emit(self.connection_state())
        except RuntimeError:
            logger.error("Signal source was probably deleted.")

    def connection_state(self) -> bool:
        """Return the current connection state.

        Returns:
            bool: True if connected, False otherwise.

        """
        # TODO at shutdown this sometimes causes the interpreter to crash.
        try:
            return self._socket.state() == QtNetwork.QLocalSocket.LocalSocketState.ConnectedState
        except RuntimeError:
            return False

    def transmit_show_file(self, xml: ET.Element, goto_default_scene: bool) -> None:
        """Send the show file as XML data to Fish.

        Args:
            xml: XML data to be sent.
            goto_default_scene: Scene to be loaded.

        """
        # print(ET.tostring(xml, encoding="utf8", method="xml"))
        msg = proto.FilterMode_pb2.load_show_file(
            show_data=ET.tostring(xml, encoding="utf8", method="xml"),
            goto_default_scene=goto_default_scene,
        )
        self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_LOAD_SHOW_FILE)
        self._scene_switch_after_show_upload = True

    def enter_scene(self, scene: Scene, push_direct: bool = True) -> None:
        """Tell Fish to load a specific scene.

        Args:
            scene: The scene to be loaded.
            push_direct: should Message pushed directly to fish.

        """
        if scene.linked_bankset:
            # Todo: Error while calling with cli
            scene.linked_bankset.activate(out_of_thread=True)

        msg = proto.FilterMode_pb2.enter_scene(scene_id=scene.scene_id)
        self._send_with_format(
            msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_ENTER_SCENE, push_direct=push_direct
        )
        if scene.linked_bankset:
            for f in scene.filters:
                if f.filter_type in [
                    FilterTypeEnumeration.FILTER_FADER_RAW,
                    FilterTypeEnumeration.FILTER_FADER_HSI,
                    FilterTypeEnumeration.FILTER_FADER_HSIA,
                    FilterTypeEnumeration.FILTER_FADER_HSIU,
                    FilterTypeEnumeration.FILTER_FADER_HSIAU,
                ]:
                    self.send_gui_update_to_fish(
                        scene.scene_id, f.filter_id, "set", str(scene.linked_bankset.id), enque=not push_direct
                    )

    def update_state(self, run_mode: proto.RealTimeControl_pb2.RunMode.ValueType) -> None:
        """Change Fish's run mode.

        Args:
            run_mode: The new mode to set.

        """
        msg = proto.RealTimeControl_pb2.update_state(new_state=run_mode)
        self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_UPDATE_STATE)

    def send_fader_bank_set_delete_message(self, fader_bank_id: str) -> None:
        """Send a message to Fish to delete a bank set."""
        delete_msg = proto.Console_pb2.remove_fader_bank_set(bank_id=fader_bank_id)
        self._enqueue_message(delete_msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_REMOVE_FADER_BANK_SET)

    def send_add_fader_bank_set_message(
        self, bank_id: str, active_bank_index: int, fader_banks: list[FaderBank]
    ) -> None:
        """Accumulate the content of a bank set and schedule the required messages for an update."""
        add_set_msg = proto.Console_pb2.add_fader_bank_set(bank_id=bank_id, default_active_fader_bank=active_bank_index)
        for bank in fader_banks:
            bank_definition = bank.generate_bank_message()
            add_set_msg.banks.extend([bank_definition])
        self._enqueue_message(add_set_msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_ADD_FADER_BANK_SET)
        for bank in fader_banks:
            bank.set_pushed_to_device()

    def send_update_column_message(self, msg: proto.Console_pb2.fader_column) -> None:
        """Send a message to update a column to Fish."""
        if not self.is_running:
            return
        self._enqueue_message(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_UPDATE_COLUMN)

    def set_main_brightness_fader_position(self, new_position: int, push_direct: bool = True) -> None:
        """Send Message to fish to set the position of the main brightness fader."""
        if not self.is_running:
            return
        msg = proto.Console_pb2.fader_position()
        msg.column_id = "main"
        msg.position = int(min(max(0, new_position), 255) * 65536 / 255)
        self._send_with_format(
            msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_FADER_POSITION, push_direct=push_direct
        )

    def send_desk_update_message(self, msg: proto.Console_pb2.desk_update, update_from_gui: bool) -> None:
        """Send a message to update a desk to Fish."""
        if not self.is_running:
            return
        if update_from_gui:
            self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_DESK_UPDATE)
        else:
            self._enqueue_message(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_DESK_UPDATE)

    def send_gui_update_to_fish(self, scene_id: int, filter_id: str, key: str, value: str, enque: bool = False) -> None:
        """Send the current state of the GUI to Fish."""
        if not self.is_running:
            return
        msg = proto.FilterMode_pb2.update_parameter()
        msg.filter_id = filter_id
        msg.scene_id = scene_id
        msg.parameter_key = key
        msg.parameter_value = value
        if self._in_ready_wait_mode:
            self._gui_update_ready_queue.append(msg)
            if self._is_singleton:
                # Let the visualizer's shadow fish observe the pending change
                # so the preview tracks it live, without waiting for commit.
                self._broadcaster.update_parameter_queued.emit(msg)
        else:
            if enque:
                self._enqueue_message(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_UPDATE_PARAMETER)
            else:
                self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_UPDATE_PARAMETER)

    def send_event_sender_update(self, msg: proto.Events_pb2.event_sender, push_direct: bool = False) -> None:
        """Send event that Sender has updated to Fish."""
        self._send_with_format(
            msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_EVENT_SENDER_UPDATE, push_direct=push_direct
        )

    def send_event_message(self, msg: proto.Events_pb2.event) -> None:
        """Send event Message to Fish."""
        self._send_with_format(msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_EVENT, push_direct=False)

    @property
    def current_active_scene_id(self) -> int:
        """Return the last active scene ID transmitted by fish.

        Every few milliseconds, fish sends the currently active scene. This property
        retrieves the last transmitted scene ID.

        Returns: The ID of the currently active scene.
        """
        return self._last_active_scene


def on_error(error: QLocalSocket.LocalSocketError) -> None:
    """Log QLocalSocket error codes with human-readable information."""
    logger.error("QLocalSocket error occurred: %s (%s)", error.name, error.value)


# Signals that moved from Broadcaster to NetworkManager but are still referenced
# by name on Broadcaster for backward compatibility (existing subscribers keep
# connecting there). The singleton forwards them via _BroadcasterProxy; shadow
# instances do not forward, keeping their traffic private.
_FORWARDED_SIGNAL_NAMES: tuple[str, ...] = (
    "dmx_from_fish",
    "connection_state_updated",
    "active_scene_switched",
    "switched_gui_wait_mode",
    "update_filter_parameter",
    "fish_event_received",
    "event_sender_update",
)


class _BroadcasterProxy(QtCore.QObject):
    """Forward per-instance NetworkManager signals to the global Broadcaster.

    Installed only on the singleton NetworkManager. For shadow instances this
    proxy is deliberately absent so that preview-only fish traffic never
    reaches the editor-wide event bus.
    """

    def __init__(self, source: NetworkManager, broadcaster: Broadcaster) -> None:
        super().__init__(source)
        self._connections: list[tuple[QtCore.SignalInstance, QtCore.SignalInstance]] = []
        for name in _FORWARDED_SIGNAL_NAMES:
            src_signal = getattr(source, name)
            dst_signal = getattr(broadcaster, name)
            # AutoConnection becomes Qt.QueuedConnection automatically when
            # source and sink live on different threads, which is the
            # pre-condition for the planned off-main-thread visualizer.
            src_signal.connect(dst_signal, QtCore.Qt.ConnectionType.AutoConnection)
