r"""Supervise a headless preview fish for the visualizer while readymode is active.

The monitor spawns a dedicated fish subprocess in sandbox mode (no DMX output,
no X-Touch, no ioboard), connects to it via its own :class:`NetworkManager`
instance, replays the current show + scene + desk state, and forwards any
``update_parameter`` queued by the live fish's readymode so the preview
reflects staged changes in real time. On stop the subprocess is terminated
gracefully by writing ``stop\n`` to its stdin -- bypassing fish's own
teardown (ArtNet deregistration, socket unlink etc.) would leak kernel
resources on repeated preview sessions.

Owned by the :class:`StageVisualizerWidget` so that the subprocess dies when
the visualizer tab is destroyed. Designed to be ``moveToThread``-friendly:
all per-instance Qt objects are created in ``_configure`` which runs on the
monitor's event loop via ``QMetaObject.invokeMethod``, and shared signal
subscriptions use ``AutoConnection`` so they become queued automatically when
the monitor later lives on its own thread.
"""

from __future__ import annotations

import ctypes
import logging
import os
import secrets
import subprocess
import xml.etree.ElementTree as ET
from typing import TYPE_CHECKING

from PySide6 import QtCore, QtNetwork

import proto.FilterMode_pb2
import proto.MessageTypes_pb2
from controller.file.serializing.general_serialization import create_xml
from controller.file.user_defaults import get_user_default
from controller.network import NetworkManager
from controller.utils.process_notifications import get_process_notifier
from model.broadcaster import Broadcaster
from model.control_desk import commit_all_bank_sets_to

if TYPE_CHECKING:
    from model import BoardConfiguration

logger = logging.getLogger(__name__)

# Linux prctl option PR_SET_PDEATHSIG -- sent to the preview fish so it dies
# with SIGTERM when its parent (the editor) exits for any reason.
_PR_SET_PDEATHSIG = 1
_SIGTERM = 15

# Give fish up to this many milliseconds to:
#  - create its UNIX socket after we Popen it
#  - respond to our connectToServer
#  - drain `stop\n` cleanly before we escalate to SIGTERM
_SOCKET_CONNECT_TIMEOUT_MS = 10_000
_SOCKET_POLL_INTERVAL_MS = 100
_GRACEFUL_STOP_TIMEOUT_S = 10.0


def _set_pdeathsig() -> None:
    """``preexec_fn`` that ties the child's lifetime to the editor's.

    If prctl is not available (non-Linux kernel, missing libc, ...), fail
    silently; the editor's ``closeEvent`` handler is the primary teardown
    path. PDEATHSIG is belt-and-braces for SIGKILL / segfault.
    """
    try:
        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(_PR_SET_PDEATHSIG, _SIGTERM, 0, 0, 0)
    except OSError:
        pass


class VisualizerFishMonitor(QtCore.QObject):
    """Lifecycle owner for the preview-only fish subprocess."""

    # "idle" -> "starting" -> ("ready" | "failed") -> "stopped"
    state_changed = QtCore.Signal(str)

    def __init__(self, parent: QtCore.QObject | None = None) -> None:
        """Initialize the monitor in the ``"idle"`` state without spawning the subprocess."""
        super().__init__(parent)
        self._state = "idle"
        self._process: subprocess.Popen[bytes] | None = None
        self._socket_path: str | None = None
        self._network_manager: NetworkManager | None = None
        self._board_config: BoardConfiguration | None = None
        self._pinned_scene_id: int = -1
        self._main_brightness: int = 255
        self._connect_timer: QtCore.QTimer | None = None
        self._connect_elapsed_ms: int = 0
        self._broadcaster = Broadcaster()
        self._forwarding_connected = False

    # ---- public API -------------------------------------------------------

    @property
    def state(self) -> str:
        """One of ``"idle"``, ``"starting"``, ``"ready"``, ``"failed"``, ``"stopped"``."""
        return self._state

    @property
    def network_manager(self) -> NetworkManager | None:
        """The private shadow ``NetworkManager``; ``None`` until ``start()`` begins."""
        return self._network_manager

    def start(
        self,
        board_config: BoardConfiguration,
        pinned_scene_id: int,
        main_brightness: int = 255,
    ) -> bool:
        """Spawn the preview fish and begin the bootstrap state replay.

        Returns ``False`` immediately if no usable fish binary is configured
        (user has not set ``editor.fish_binary_path``, or the file does not
        exist). Returns ``True`` once the subprocess has been successfully
        launched; the caller must subscribe to ``state_changed`` to know when
        the preview is actually ``"ready"`` (the shadow needs a moment to
        bring its socket up and ingest the show file).
        """
        if self._state in ("starting", "ready"):
            return True
        binary_path = (get_user_default("editor", "fish_binary_path", "") or "").strip()
        if not binary_path or not os.path.isfile(binary_path):
            logger.warning(
                "VisualizerFishMonitor: no usable fish binary configured (%r); preview disabled.",
                binary_path,
            )
            self._set_state("failed")
            return False

        self._board_config = board_config
        self._pinned_scene_id = pinned_scene_id
        self._main_brightness = max(0, min(255, int(main_brightness)))
        self._socket_path = f"/tmp/fish-shadow-{os.getpid()}-{secrets.token_hex(4)}.sock"  # noqa: S108

        argv = [
            binary_path,
            "--socket-path", self._socket_path,
            "--disable-dmx-out",
            "--disable-xtouch-interfacing",
            "--disable-ioboard-interfacing",
        ]
        logger.info("spawning preview fish: %s", argv)
        try:
            self._process = subprocess.Popen(  # noqa: S603 - argv is a list, not shell-interpolated
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                preexec_fn=_set_pdeathsig,  # noqa: PLW1509 - documented pattern for PDEATHSIG
            )
        except OSError:
            logger.exception("Could not spawn preview fish at %s", binary_path)
            self._set_state("failed")
            return False

        self._set_state("starting")

        self._connect_elapsed_ms = 0
        self._connect_timer = QtCore.QTimer(self)
        self._connect_timer.setInterval(_SOCKET_POLL_INTERVAL_MS)
        self._connect_timer.timeout.connect(self._poll_connect)
        self._connect_timer.start()
        return True

    def stop(self) -> None:
        """Graceful shutdown of the preview fish and its private network manager.

        Safe to call from any state: ``start`` not yet called, still
        ``"starting"``, or fully ``"ready"``.
        """
        if self._state == "stopped" or self._state == "idle":
            self._set_state("stopped")
            return

        if self._connect_timer is not None:
            self._connect_timer.stop()
            self._connect_timer = None

        if self._forwarding_connected:
            try:
                self._broadcaster.update_parameter_queued.disconnect(self._on_update_parameter_queued)
            except (RuntimeError, TypeError):
                pass
            self._forwarding_connected = False

        if self._network_manager is not None:
            try:
                self._network_manager.disconnect()
            except RuntimeError:
                pass
            self._network_manager = None

        if self._process is not None:
            self._graceful_subprocess_shutdown()
            self._process = None

        if self._socket_path and os.path.exists(self._socket_path):
            try:
                os.unlink(self._socket_path)
            except OSError:
                pass
        self._socket_path = None
        self._set_state("stopped")

    # ---- internals --------------------------------------------------------

    def _poll_connect(self) -> None:
        """Wait for fish's socket to appear, then connect + bootstrap."""
        self._connect_elapsed_ms += _SOCKET_POLL_INTERVAL_MS

        if self._process is not None and self._process.poll() is not None:
            logger.error(
                "preview fish exited early with code %s before socket came up",
                self._process.returncode,
            )
            self._fail("subprocess exited during startup")
            return

        if self._socket_path is None or not os.path.exists(self._socket_path):
            if self._connect_elapsed_ms >= _SOCKET_CONNECT_TIMEOUT_MS:
                self._fail("socket did not appear within timeout")
            return

        # Socket file exists -- try to connect.
        if self._connect_timer is not None:
            self._connect_timer.stop()
            self._connect_timer = None

        try:
            self._network_manager = NetworkManager(socket=self._socket_path)
            self._network_manager.start(active=True)
        except Exception:
            logger.exception("preview fish NetworkManager failed to connect")
            self._fail("network manager start raised")
            return

        if self._network_manager._socket.state() != QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
            # The socket existed but fish wasn't fully ready to accept; retry.
            self._network_manager = None
            self._connect_timer = QtCore.QTimer(self)
            self._connect_timer.setInterval(_SOCKET_POLL_INTERVAL_MS)
            self._connect_timer.timeout.connect(self._poll_connect)
            self._connect_timer.start()
            return

        try:
            self._bootstrap_shadow_state()
        except Exception:
            logger.exception("preview fish bootstrap failed")
            self._fail("state bootstrap raised")
            return

        # Subscribe to future readymode parameter updates so the preview
        # tracks staged changes as the operator keeps editing.
        self._broadcaster.update_parameter_queued.connect(
            self._on_update_parameter_queued, QtCore.Qt.ConnectionType.AutoConnection,
        )
        self._forwarding_connected = True
        self._set_state("ready")

    def _bootstrap_shadow_state(self) -> None:
        if self._network_manager is None or self._board_config is None:
            return

        # 1. Upload the show. create_xml is the same path transmit_to_fish
        #    uses for the live fish.
        pn = get_process_notifier("Mirroring show to preview fish", len(self._board_config.scenes))
        try:
            xml = create_xml(self._board_config, pn, assemble_for_fish_loading=True)
        finally:
            pn.close()
        show_msg = proto.FilterMode_pb2.load_show_file(
            show_data=ET.tostring(xml, encoding="utf8", method="xml"),
            goto_default_scene=False,
        )
        self._network_manager._send_with_format(
            show_msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_LOAD_SHOW_FILE,
        )

        # 2. Pin to the scene the live fish was running when readymode began.
        if self._pinned_scene_id >= 0:
            scene_msg = proto.FilterMode_pb2.enter_scene(scene_id=self._pinned_scene_id)
            self._network_manager._send_with_format(
                scene_msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_ENTER_SCENE,
            )

        # 3. Replay the current desk / bank set state so fader-driven filters
        #    start from the operator's current positions, not show defaults.
        commit_all_bank_sets_to(self._network_manager)

        # 4. Push current main brightness.
        self._network_manager.set_main_brightness_fader_position(self._main_brightness)

        # 5. Replay everything the live fish has buffered in readymode so
        #    far so staged changes are already visible on the first frame.
        live = NetworkManager()
        for queued in list(live._gui_update_ready_queue):
            self._network_manager._send_with_format(
                queued.SerializeToString(), proto.MessageTypes_pb2.MSGT_UPDATE_PARAMETER,
            )

    def _on_update_parameter_queued(self, msg: proto.FilterMode_pb2.update_parameter) -> None:
        """Forward a newly-buffered parameter update to the preview fish."""
        if self._network_manager is None:
            return
        try:
            self._network_manager._send_with_format(
                msg.SerializeToString(), proto.MessageTypes_pb2.MSGT_UPDATE_PARAMETER,
            )
        except Exception:
            logger.exception("Forwarding update_parameter to preview fish failed")

    def _graceful_subprocess_shutdown(self) -> None:
        if self._process is None:
            return
        proc = self._process
        if proc.poll() is not None:
            return
        try:
            if proc.stdin is not None and not proc.stdin.closed:
                proc.stdin.write(b"stop\n")
                proc.stdin.flush()
        except (OSError, ValueError):
            pass
        try:
            proc.wait(timeout=_GRACEFUL_STOP_TIMEOUT_S)
            return
        except subprocess.TimeoutExpired:
            logger.warning(
                "preview fish did not drain 'stop' within %.1fs; escalating to SIGTERM",
                _GRACEFUL_STOP_TIMEOUT_S,
            )
        proc.terminate()
        try:
            proc.wait(timeout=2.0)
            return
        except subprocess.TimeoutExpired:
            logger.error("preview fish ignored SIGTERM; sending SIGKILL")
        proc.kill()
        try:
            proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            logger.error("preview fish refused to die after SIGKILL")

    def _fail(self, reason: str) -> None:
        logger.error("VisualizerFishMonitor failed: %s", reason)
        if self._connect_timer is not None:
            self._connect_timer.stop()
            self._connect_timer = None
        if self._network_manager is not None:
            try:
                self._network_manager.disconnect()
            except RuntimeError:
                pass
            self._network_manager = None
        if self._process is not None:
            self._graceful_subprocess_shutdown()
            self._process = None
        if self._socket_path and os.path.exists(self._socket_path):
            try:
                os.unlink(self._socket_path)
            except OSError:
                pass
        self._socket_path = None
        self._set_state("failed")

    def _set_state(self, new_state: str) -> None:
        if new_state == self._state:
            return
        self._state = new_state
        self.state_changed.emit(new_state)
        # Mirror to the global indicator used by the status bar.
        if new_state == "starting":
            self._broadcaster.visualizer_source_changed.emit("shadow_starting")
        elif new_state == "ready":
            self._broadcaster.visualizer_source_changed.emit("shadow")
        elif new_state == "failed":
            self._broadcaster.visualizer_source_changed.emit("shadow_failed")
        elif new_state == "stopped":
            self._broadcaster.visualizer_source_changed.emit("live")
