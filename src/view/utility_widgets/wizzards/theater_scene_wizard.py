"""Scene-setup wizard driving the property-based cue pipeline."""

from __future__ import annotations

from logging import getLogger
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QWizard,
)

from controller.show_manipulation.scene_setup import build_property_cue_scene
from controller.utils.process_notifications import get_process_notifier
from model.ofl.capability_discovery import discover_capabilities
from model.virtual_filters.property_cues.model.fixture_selection import EnabledCapability
from view.show_mode.editor.show_browser.annotated_item import AnnotatedListWidgetItem
from view.utility_widgets.universe_tree_browser_widget import UniverseTreeBrowserWidget
from view.utility_widgets.wizzards._composable_wizard_page import ComposableWizardPage

if TYPE_CHECKING:
    from model import BoardConfiguration

logger = getLogger(__name__)

_CAPABILITY_ROLE = Qt.ItemDataRole.UserRole + 1


class TheaterSceneWizard(QWizard):
    """Wizard that creates a property-cue driven scene from a fixture selection."""

    def __init__(self, parent: QWidget, show: BoardConfiguration) -> None:
        """Initialise the wizard.

        Args:
            parent: Qt parent widget.
            show: Board configuration the generated scene is added to.

        """
        super().__init__(parent)
        self._show = show
        self.setModal(True)
        self.setMinimumSize(600, 400)
        self.setWindowTitle("Theatrical Scene Wizard")

        self._introduction_page = self._build_introduction_page()
        self._meta_page, self._scene_name_tb = self._build_meta_page()
        self._fixture_page, self._fixture_selection_browser = self._build_fixture_page(show)
        self._capability_page, self._capability_list = self._build_capability_page()
        self._cues_page, self._cues_page_cue_list_widget = self._build_cues_page()
        self._preview_page, self._preview_text_area = self._build_preview_page()

        self.addPage(self._introduction_page)
        self.addPage(self._meta_page)
        self.addPage(self._fixture_page)
        self.addPage(self._capability_page)
        self.addPage(self._cues_page)
        self.addPage(self._preview_page)

        # Scene creation runs exactly once when the user confirms the summary
        # (``Finish`` on the Preview page). ``accepted`` fires after the final
        # page's ``validatePage`` returned True, so it is the right hook for a
        # non-reentrant commit — tying it to the preview page's completeness
        # check would rebuild the scene on every repaint of that page.
        self.accepted.connect(self._commit_changes)

    def _build_introduction_page(self) -> ComposableWizardPage:
        page = ComposableWizardPage()
        page.setTitle("Introduction")
        page.setFinalPage(False)
        label = QLabel(
            "This wizard creates a new scene wired for property-based cue control. "
            "You pick the fixtures to include, choose which capabilities (dimmer, "
            "colour, position, ...) you want to expose, name the cues you plan to "
            "author, and the wizard then creates the scene with a property cue "
            "filter driving one virtual universe output per fixture.<br />Click "
            "next to continue.",
        )
        label.setWordWrap(True)
        layout = QVBoxLayout()
        layout.addWidget(label)
        page.setLayout(layout)
        return page

    def _build_meta_page(self) -> tuple[ComposableWizardPage, QLineEdit]:
        page = ComposableWizardPage()
        page.setTitle("General Setup")
        page.setSubTitle("Enter the general properties of the new scene you want to create.")
        page.setFinalPage(False)
        layout = QFormLayout()
        name_edit = QLineEdit(page)
        name_edit.setToolTip("Enter the human readable name of this scene. The ID will be set automatically.")
        page.registerField("name*", name_edit)
        layout.addRow("Scene name:", name_edit)
        self._honor_global_illumination_cb = QCheckBox("Honor global illumination", page)
        self._honor_global_illumination_cb.setChecked(True)
        layout.addRow("", self._honor_global_illumination_cb)
        page.setLayout(layout)
        return page, name_edit

    def _build_fixture_page(
        self, show: BoardConfiguration,
    ) -> tuple[ComposableWizardPage, UniverseTreeBrowserWidget]:
        page = ComposableWizardPage()
        page.setTitle("Fixture Selection")
        page.setSubTitle(
            "Please select the fixtures you'd like to control from this scene. All "
            "other fixtures will be ignored.",
        )
        page.setFinalPage(False)
        layout = QVBoxLayout()
        browser = UniverseTreeBrowserWidget(show, True)
        layout.addWidget(browser)
        page.setLayout(layout)
        return page, browser

    def _build_capability_page(self) -> tuple[ComposableWizardPage, QListWidget]:
        page = ComposableWizardPage(page_activation_function=self._populate_capability_page)
        page.setTitle("Capability Selection")
        page.setSubTitle(
            "Choose which fixture capabilities the property-cue filter should "
            "expose. Capabilities detected on the selected fixtures are "
            "pre-ticked.",
        )
        page.setFinalPage(False)
        layout = QVBoxLayout()
        capability_list = QListWidget(page)
        layout.addWidget(capability_list)
        self._use_dimmer_director_cb = QCheckBox(
            "Route dimmer through Dimmer Director", page,
        )
        self._use_dimmer_director_cb.setToolTip(
            "Insert a Dimmer Director between the property-cue filter and the "
            "fixtures' dimmer inputs. The cue editor will expose a single "
            '"Director Dimmer" mock fixture whose brightness feeds the '
            "director; effect curves fan across the selected fixtures.",
        )
        layout.addWidget(self._use_dimmer_director_cb)
        page.setLayout(layout)
        return page, capability_list

    def _build_cues_page(self) -> tuple[ComposableWizardPage, QListWidget]:
        page = ComposableWizardPage()
        page.setTitle("Cue setup")
        page.setSubTitle("Please create the cues you'd like to use. Edit names by double-clicking them.")
        page.setFinalPage(False)
        layout = QVBoxLayout()
        button_layout = QHBoxLayout()
        add_btn = QPushButton("Add Cue", page)
        add_btn.setToolTip("Define a new cue that should be added.")
        add_btn.clicked.connect(self._add_cue_button_pressed)
        button_layout.addWidget(add_btn)
        button_layout.addStretch()
        rm_btn = QPushButton("Remove Cue", page)
        rm_btn.setToolTip("Remove the selected cue.")
        rm_btn.clicked.connect(self._remove_cue_button_pressed)
        button_layout.addWidget(rm_btn)
        layout.addLayout(button_layout)
        cue_list = QListWidget(page)
        layout.addWidget(cue_list)
        page.setLayout(layout)
        return page, cue_list

    def _build_preview_page(self) -> tuple[ComposableWizardPage, QLabel]:
        page = ComposableWizardPage(
            page_activation_function=self._initialize_preview_page,
        )
        page.setTitle("Preview")
        page.setSubTitle("Please review and confirm the changes that are about to be made.")
        page.setFinalPage(True)
        layout = QVBoxLayout()
        text_area = QLabel(page)
        text_area.setTextFormat(Qt.TextFormat.RichText)
        text_area.setWordWrap(True)
        layout.addWidget(text_area)
        page.setLayout(layout)
        return page, text_area

    def _populate_capability_page(self, _page: ComposableWizardPage) -> None:
        fixtures = self._fixture_selection_browser.get_selected_fixtures()
        detected = {EnabledCapability(tag) for tag in discover_capabilities(fixtures)
                    if _is_known_capability(tag)}
        self._capability_list.clear()
        for cap in EnabledCapability:
            item = QListWidgetItem(cap.value.capitalize(), self._capability_list)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if cap in detected else Qt.CheckState.Unchecked,
            )
            item.setData(_CAPABILITY_ROLE, cap)

    def _selected_capabilities(self) -> set[EnabledCapability]:
        result: set[EnabledCapability] = set()
        for row in range(self._capability_list.count()):
            item = self._capability_list.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                cap = item.data(_CAPABILITY_ROLE)
                if isinstance(cap, EnabledCapability):
                    result.add(cap)
        return result

    def _add_cue_button_pressed(self) -> None:
        item = AnnotatedListWidgetItem(self._cues_page_cue_list_widget)
        item.setText("New Cue")
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        self._cues_page_cue_list_widget.addItem(item)

    def _remove_cue_button_pressed(self) -> None:
        for item in self._cues_page_cue_list_widget.selectedItems():
            self._cues_page_cue_list_widget.takeItem(self._cues_page_cue_list_widget.row(item))

    def _cue_names(self) -> list[str]:
        return [
            self._cues_page_cue_list_widget.item(row).text()
            for row in range(self._cues_page_cue_list_widget.count())
        ]

    def _initialize_preview_page(self, _page: ComposableWizardPage) -> None:
        fixtures = self._fixture_selection_browser.get_selected_fixtures()
        caps = self._selected_capabilities()
        cue_names = self._cue_names()
        html: list[str] = [
            "<b>Scene name:</b> ",
            self._scene_name_tb.text() or "(unnamed)",
            "<br /><br />",
            f"<b>Fixtures ({len(fixtures)}):</b><ul>",
        ]
        html.extend(
            f"<li>{fx.name_on_stage or fx.name} "
            f"(universe {fx.parent_universe}, start {fx.start_index + 1})</li>"
            for fx in fixtures
        )
        html.append("</ul>")
        html.append("<b>Enabled capabilities:</b> ")
        html.append(", ".join(sorted(c.value for c in caps)) or "(none)")
        html.append("<br /><b>Dimmer routing:</b> ")
        html.append(
            "Dimmer Director"
            if self._use_dimmer_director_cb.isChecked()
            else "Property cue filter"
        )
        html.append("<br /><br /><b>Cues:</b><ol>")
        html.extend(f"<li>{name}</li>" for name in cue_names)
        html.append("</ol>")
        self._preview_text_area.setText("".join(html))

    def _commit_changes(self) -> None:
        """Build the scene from the final wizard state.

        Wired to :attr:`QWizard.accepted` so it only runs after the user
        confirms the summary with ``Finish``. Hooking into the preview page's
        ``isComplete`` instead would rebuild the scene every time Qt polled
        completeness (e.g. on each navigation) and the show file would end up
        with the scene duplicated.
        """
        pn = get_process_notifier("Create Scene", 1)
        try:
            fixtures = self._fixture_selection_browser.get_selected_fixtures()
            caps = self._selected_capabilities()
            cue_names = self._cue_names()
            # build_property_cue_scene emits ``scene_created`` itself; do not
            # emit again here or the scene lands on the show twice.
            build_property_cue_scene(
                self._show,
                self._scene_name_tb.text(),
                fixtures,
                cue_names=cue_names,
                enabled_capabilities=caps,
                use_dimmer_director=self._use_dimmer_director_cb.isChecked(),
            )
        finally:
            pn.current_step_number += 1
            pn.close()


def _is_known_capability(tag: str) -> bool:
    try:
        EnabledCapability(tag)
    except ValueError:
        return False
    return True
