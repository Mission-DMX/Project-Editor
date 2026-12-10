"""Unit test utils.

This module requires a config.py to be in the same package. This config file needs to contain a variable called
FISH_EXEC_PATH pointing to a local fish binary.
"""
import os
import os.path
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from logging import getLogger
from time import sleep

from PySide6.QtWidgets import QApplication

import proto.FilterMode_pb2
from controller.file.serializing.general_serialization import create_xml
from controller.network import NetworkManager
from controller.utils.process_notifications import get_process_notifier
from model import BoardConfiguration, Broadcaster

from .config import FISH_EXEC_PATH

logger = getLogger(__name__)

def _stall_until_stdout_reached_target(process: subprocess.Popen, target: str,
                                        timeout_s: float = 30.0) -> bool:
    """Block until fish prints ``target`` on stdout, exits, or times out.

    The timeout exists so a wedged fish (e.g. SIGSEGV before the ev loop
    starts, or a startup deadlock) doesn't hang the whole test suite — a
    failed boot surfaces as a test failure instead of a CI timeout. Startup
    lines consumed while waiting are copied to ``logger.debug`` so that a
    boot failure under parallelism leaves a diagnosable trail.
    """
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        output = process.stdout.readline()
        if not output and process.poll() is not None:
            return False
        if output:
            logger.debug("fish-boot: %s", output.rstrip())
        if target in output:
            return True
    return False


def _drain_pipe_to_log(pipe, sink_logger) -> None:
    """Continuously copy a subprocess's stdout to ``logger.debug`` until EOF.

    Fish keeps emitting debug lines long after startup. Without a reader the
    OS pipe buffer (64 KiB on Linux) fills up, fish blocks on its next
    ``write``, stops servicing its IPC socket, and the test's
    ``while nm.connection_state(): ...`` loop spins forever waiting for a
    status update that fish can never send — the classic ``make test`` hang.
    """
    try:
        for line in iter(pipe.readline, ""):
            if not line:
                break
            sink_logger.debug("fish: %s", line.rstrip())
    except (ValueError, OSError):
        # ``readline`` raises when the pipe is closed mid-call; that's the normal
        # shutdown path once ``communicate()`` tears everything down.
        pass


def _allocate_fish_socket_path() -> str:
    """Pick a unique Unix-domain socket path for this test's fish instance.

    Returning distinct paths per invocation lets ``pytest-xdist`` workers run
    tests concurrently without the fish processes fighting over a single global
    socket. ``/tmp`` keeps the path short enough for the sockaddr_un 108-byte
    limit even under long temp-dir prefixes.
    """
    return os.path.join(tempfile.gettempdir(), f"fish-test-{uuid.uuid4().hex}.sock")


def _kill_stale_fish_for_socket(socket_path: str) -> None:
    """Terminate lingering ``fish`` processes bound to ``socket_path``.

    A fish process from a previously-interrupted test (e.g. one pytest killed
    via SIGTERM before our tear-down ran) can hold onto the socket and hang the
    next test in ``execute_board_configuration``'s connection loop. With
    per-test random socket paths the only process we ever need to kill is one
    that reuses *this* path, which — thanks to the UUID — can only be a
    survivor of an earlier interrupted run. ``pgrep -f`` matches the
    ``-s <socket_path>`` argv entry so sibling tests under ``pytest-xdist``
    (each on their own socket) are left untouched.
    """
    try:
        result = subprocess.run(
            ["pgrep", "-f", f"{FISH_EXEC_PATH}.*{socket_path}"],
            capture_output=True, text=True, check=False, timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return
    for pid_str in result.stdout.split():
        try:
            pid = int(pid_str)
        except ValueError:
            continue
        if pid == os.getpid():
            continue
        try:
            os.kill(pid, signal.SIGKILL)
            logger.warning("Killed stale fish process %s bound to %s.", pid, socket_path)
        except (ProcessLookupError, PermissionError):
            continue


_last_error_message = ""
_GOOD_MESSAGES = ["No Error occured", "Showfile Applied."]

def execute_board_configuration(bc: BoardConfiguration, cycles: int = 25, recorded_gui_updates: list[tuple[int, str, str, str]] | None = None, main_brightness: int = 65565) -> bool:
    """Execute a board configuration.

    This method starts a fish instance, connects to it, uploads a board configuration and enables filter execution.
    If after the specified amount of iterations, no error occurred, the method stops, returning true. Otherwise, false.

    Args:
        bc: The board configuration to apply
        cycles: The amount of cycles to wait
        recorded_gui_updates: If A list is provided, any GUI updates received during execution are stored in there.
        main_brightness: The Main brightness value used for the test.

    Returns:
        True if no error occurred during execution. Otherwise, false.

    """
    global _last_error_message
    _last_error_message = _GOOD_MESSAGES[0]
    socket_path = _allocate_fish_socket_path()
    logger.debug("Starting fish with socket %s...", socket_path)
    _kill_stale_fish_for_socket(socket_path)
    if os.path.exists(socket_path):
        logger.warning("Removing fish socket at %s.", socket_path)
        os.remove(socket_path)
    process = subprocess.Popen(
        # ``--disable-dmx-out`` keeps the ArtNet UDP client uninitialised, so
        # parallel pytest-xdist workers do not fight over port 6454. Universe
        # registration, filter execution and ``REQUEST_DMX_DATA`` all keep
        # working — the tests only need the IPC socket, not real DMX output.
        # ``-v`` enables fish's ``spdlog::debug`` output. The startup probe below
        # waits for a ``[debug]`` line ("Entering ev defloop") — without ``-v``
        # fish stays at info level, the probe never matches, and ``readline`` on
        # an idle pipe blocks forever (deadline is only checked between lines).
        [FISH_EXEC_PATH, "-s", socket_path, "--disable-dmx-out", "-v"],
        stdout=subprocess.PIPE,
        stdin=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        universal_newlines=True,
        bufsize=1,
    )
    if not _stall_until_stdout_reached_target(process, "[debug] Entering ev defloop"):
        logger.error("Fish did not reach its event loop in time (socket=%s); aborting test.", socket_path)
        # Give ``communicate`` a chance to reap the process so pytest doesn't inherit
        # a zombie, then surface the failure to the test.
        try:
            process.kill()
        except ProcessLookupError:
            pass
        process.communicate(timeout=5)
        return False
    # Hand stdout to a background drainer. Once past the ev-loop probe nobody
    # else reads fish's stdout, so without this the pipe buffer fills up and
    # fish blocks mid-``write`` — and with a blocked fish ``nm.connection_state``
    # stays ``True`` forever, hanging ``make test`` (seen in CI).
    drain_thread = threading.Thread(
        target=_drain_pipe_to_log, args=(process.stdout, logger), daemon=True,
    )
    drain_thread.start()
    logger.debug("Starting QApplication...")
    # Reuse any existing QApplication: shiboken refuses a second instance in the same
    # process, which otherwise breaks test files that have to construct one at import
    # time (e.g. show-file roundtrip tests whose read/write paths pull in view-side
    # modules that build QIcons at import).
    application = QApplication.instance() or QApplication([])
    logger.debug("Starting network manager.")
    nm = NetworkManager()
    # Point the (singleton) NetworkManager at this test's per-run socket so
    # concurrent xdist workers each talk to their own fish instance.
    nm.change_server_name(socket_path)
    def fish_error_received(msg: str):
        global _last_error_message
        if msg != _last_error_message:
            if msg not in _GOOD_MESSAGES:
                logger.error("Received error from fish: '%s'", msg)
        _last_error_message = msg
    nm.status_updated.connect(fish_error_received)
    broadcaster = Broadcaster()
    application.processEvents()
    logger.debug("Connecting to fish...")
    nm.start()
    application.processEvents()
    error_occurred: bool = False

    def receive_update_from_fish(msg: proto.FilterMode_pb2.update_parameter):
        if recorded_gui_updates is not None:
            recorded_gui_updates.append((msg.scene_id, msg.filter_id, msg.parameter_key, msg.parameter_value))

    broadcaster.update_filter_parameter.connect(receive_update_from_fish)
    for i in range(10):
        application.processEvents()
        sleep(0.01)
    pn = get_process_notifier("test upload notifier", 300)
    logger.info("Creating Show XML...")
    xml = create_xml(bc, pn, assemble_for_fish_loading=True)
    logger.info("Sending it to fish...")
    nm.transmit_show_file(xml, True)
    # 30 s matches the ev-loop boot timeout above and is comfortably longer than
    # any show-upload on real hardware. A fish that never acks is logged and
    # fails the test instead of hanging the CI queue indefinitely.
    upload_deadline = time.monotonic() + 30.0
    while _last_error_message == _GOOD_MESSAGES[0] and nm.connection_state():
        if time.monotonic() > upload_deadline:
            logger.error("Fish never acknowledged the show-file upload within 30s (socket=%s).", socket_path)
            break
        application.processEvents()
        sleep(0.01)
    if _last_error_message != _GOOD_MESSAGES[1]:
        logger.error("Final error state from fish was: %s. Failing execution.", _last_error_message)
        error_occurred = True
    nm.set_main_brightness_fader_position(int((main_brightness / 65565) * 255))
    logger.info("Evaluating execution...")
    if not error_occurred:
        for i in range(cycles * 4):
            application.processEvents()
            sleep(0.01)
    logger.info("Ending execution...")
    nm.disconnect()
    sleep(1)
    del broadcaster
    del nm
    del application
    try:
        process.stdin.write("stop\n")
        process.stdin.flush()
    except (BrokenPipeError, ValueError):
        # Fish already exited (likely crashed); fall through to communicate()/kill.
        pass
    try:
        process.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        logger.error("Fish did not shut down within 10s; killing (socket=%s).", socket_path)
        process.kill()
        try:
            process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            logger.error("Fish ignored SIGKILL too (socket=%s); leaving the zombie for pytest teardown.", socket_path)
    if process.returncode is not None and process.returncode != 0:
        logger.error("Fish terminated with code %s", process.returncode)
    # Fish removes the socket on clean exit; defensively unlink it in case of a crash.
    try:
        os.remove(socket_path)
    except FileNotFoundError:
        pass
    return not error_occurred
