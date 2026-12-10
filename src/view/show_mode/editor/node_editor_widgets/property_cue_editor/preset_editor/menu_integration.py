"""Main-menu integration helper for the preset editor dialog.

Call ``install_main_menu_entry(main_window)`` from the main window setup
to attach the preset editor to the Tools menu.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtGui import QAction

if TYPE_CHECKING:
    from PySide6.QtWidgets import QMainWindow, QWidget


def install_main_menu_entry(main_window: QMainWindow) -> None:
    """Add a "Preset Editor" action under the "Tools" menu.

    The preset system is shared across property-cue vfilters today and will
    be reused by other filters in the future, so the entry lives under
    "Tools" rather than a filter-specific submenu.
    """
    menubar = main_window.menuBar()
    target_menu = None
    for action in menubar.actions():
        menu = action.menu()
        if menu is None:
            continue
        title = (menu.title() or "").replace("&", "").strip().lower()
        if title == "tools":
            target_menu = menu
            break
    if target_menu is None:
        target_menu = menubar.addMenu("Tools")
    action = QAction("Preset Editor", main_window)
    action.triggered.connect(lambda _checked=False: _open_dialog(main_window))
    # Insert before the first separator so the entry sits with other
    # dialog-launching tool actions rather than falling in with the
    # terminal / dock toggles below the separator.
    first_separator = next(
        (act for act in target_menu.actions() if act.isSeparator()), None,
    )
    if first_separator is not None:
        target_menu.insertAction(first_separator, action)
    else:
        target_menu.addAction(action)


def _open_dialog(parent: QWidget | None) -> None:
    from view.show_mode.editor.node_editor_widgets.property_cue_editor.preset_editor.dialog import (
        PresetEditorDialog,
    )
    dialog = PresetEditorDialog(parent=parent)
    dialog.exec()
