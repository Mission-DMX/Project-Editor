"""Session-wide pytest hooks for the unit-test suite.

Does two things:

1.  Prints a per-top-level-package coverage average after pytest-cov's report.

2.  Forcibly terminates the interpreter via ``os._exit`` from
    ``pytest_unconfigure``. The suite spins up several module-level
    ``QApplication`` instances that live through interpreter shutdown.
    PySide6/shiboken's C++ static destructors race with Python's module
    teardown and intermittently segfault the process *after* all tests have
    already reported as passed -- the crash is in native code
    (faulthandler shows ``<no Python frame>``), so there is no reliable
    Python-level fix. By the time ``pytest_unconfigure`` runs, pytest-cov
    has written ``.coverage`` and every report (term + json) has been
    emitted, so no user-visible output is lost.
"""
from __future__ import annotations

import json
import os
import sys
from collections import defaultdict
from pathlib import Path

import pytest

_SRC_DIR = Path(__file__).resolve().parents[2] / "src"
_COV_JSON_PATH = Path(os.environ.get("MDMX_COV_JSON", "/tmp/.mdmx-coverage.json"))
_exit_status = 0


def pytest_configure(config: pytest.Config) -> None:
    """Attach a JSON coverage report so the per-package summary has data to read."""
    if config.pluginmanager.getplugin("_cov") is None:
        return
    reports = getattr(config.option, "cov_report", None)
    if reports is None:
        return
    if "json" not in reports:
        reports["json"] = str(_COV_JSON_PATH)


@pytest.hookimpl(trylast=True)
def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter,
    exitstatus: int,
    config: pytest.Config,
) -> None:
    """Emit a per-top-level-package coverage table after pytest-cov's report."""
    if not _COV_JSON_PATH.exists():
        return
    try:
        data = json.loads(_COV_JSON_PATH.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        terminalreporter.write_line(f"coverage summary: could not read {_COV_JSON_PATH}: {exc}")
        return

    stmts_by_pkg: dict[str, int] = defaultdict(int)
    missing_by_pkg: dict[str, int] = defaultdict(int)
    for fpath, info in data.get("files", {}).items():
        path = Path(fpath)
        try:
            rel = path.resolve().relative_to(_SRC_DIR)
        except ValueError:
            rel = path
        pkg = rel.parts[0] if len(rel.parts) > 1 else "(root)"
        stmts_by_pkg[pkg] += info["summary"]["num_statements"]
        missing_by_pkg[pkg] += info["summary"]["missing_lines"]

    if not stmts_by_pkg:
        return

    terminalreporter.write_sep("-", "per-top-level-package coverage")
    name_width = max(len(k) for k in stmts_by_pkg)
    header = f"{'package'.ljust(name_width)}  {'stmts':>7}  {'miss':>7}  {'cover':>6}"
    terminalreporter.write_line(header)
    terminalreporter.write_line("-" * len(header))
    for pkg in sorted(stmts_by_pkg):
        stmts = stmts_by_pkg[pkg]
        miss = missing_by_pkg[pkg]
        pct = 100 * (stmts - miss) / stmts if stmts else 100.0
        terminalreporter.write_line(
            f"{pkg.ljust(name_width)}  {stmts:>7}  {miss:>7}  {pct:>5.1f}%",
        )
    total_stmts = sum(stmts_by_pkg.values())
    total_miss = sum(missing_by_pkg.values())
    pkg_avg = sum(
        100 * (stmts_by_pkg[p] - missing_by_pkg[p]) / stmts_by_pkg[p]
        for p in stmts_by_pkg
        if stmts_by_pkg[p]
    ) / len(stmts_by_pkg)
    overall = 100 * (total_stmts - total_miss) / total_stmts if total_stmts else 0.0
    terminalreporter.write_sep(
        "-",
        f"package avg: {pkg_avg:.1f}%  |  overall: {overall:.1f}%",
    )


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """Record the test exit status so ``pytest_unconfigure`` can propagate it."""
    global _exit_status
    _exit_status = int(exitstatus)


@pytest.hookimpl(trylast=True)
def pytest_unconfigure(config: pytest.Config) -> None:
    """Skip Python finalization to avoid the PySide6/shiboken teardown segfault.

    See module docstring. pytest-cov has already written ``.coverage`` and all
    configured report formats by the time this hook runs.
    """
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(_exit_status)
