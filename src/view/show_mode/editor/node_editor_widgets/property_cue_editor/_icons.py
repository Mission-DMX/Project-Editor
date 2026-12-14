"""Themed icon resolver with Qt-standard fallbacks for the property-cue editor.

``QIcon.fromTheme`` returns an empty icon on systems whose active icon theme
does not ship the requested freedesktop name -- which is common on bare
hicolor setups and on some Wayland sessions. Using the matching
``QStyle.StandardPixmap`` as a fallback makes the editor's buttons always
render with *some* glyph instead of silently going text-only, while keeping
the OS theme in charge when it does provide the icon.
"""

from __future__ import annotations

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QStyle


def themed_icon(name: str, fallback: QStyle.StandardPixmap | None = None) -> QIcon:
    """Return the themed icon for ``name`` or the Qt-standard ``fallback`` if missing."""
    icon = QIcon.fromTheme(name)
    if not icon.isNull() or fallback is None:
        return icon
    app = QApplication.instance()
    style = app.style() if app is not None else None
    if style is None:
        return icon
    return style.standardIcon(fallback)
