"""Fixture selection and enabled-capability state for the property-cue model."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from logging import getLogger

logger = getLogger(__name__)


class SelectionEntryKind(Enum):
    """Kind discriminator for a fixture-selection entry."""

    FIXTURE = "fixture"
    GROUP = "group"
    CUSTOM = "custom"


class EnabledCapability(Enum):
    """Fixture capability toggles that gate which property editors are shown."""

    DIMMER = "dimmer"
    POSITION = "position"
    COLOR = "color"
    GOBO = "gobo"
    BEAM = "beam"
    FOCUS = "focus"
    FROST = "frost"


@dataclass(slots=True, frozen=True)
class FixtureSelectionEntry:
    """Single selected fixture, group, or custom fake fixture (identified by kind and id)."""

    kind: SelectionEntryKind
    id: str


@dataclass(slots=True, frozen=True)
class CustomFixtureDef:
    """User-authored "fake" fixture with a dimmer + color property.

    The id is a stable UUID hex generated when the custom is first created
    in the wizard; it never changes across renames so authored assignments
    stay bound to the same custom. ``name`` is the display name shown in
    the UI and sanitised into the output channel prefix.
    """

    id: str
    name: str


@dataclass(slots=True)
class FixtureSelection:
    """Ordered selection of fixtures/groups/customs together with their enabled capabilities."""

    entries: list[FixtureSelectionEntry] = field(default_factory=list)
    enabled_capabilities: set[EnabledCapability] = field(default_factory=set)
    custom_fixtures: list[CustomFixtureDef] = field(default_factory=list)

    def to_json(self) -> dict:
        """Serialize this selection to a JSON-compatible dict."""
        return {
            "entries": [
                {"kind": entry.kind.value, "id": entry.id}
                for entry in self.entries
            ],
            "enabled_capabilities": [cap.value for cap in self.enabled_capabilities],
            "custom_fixtures": [
                {"id": cf.id, "name": cf.name} for cf in self.custom_fixtures
            ],
        }

    @classmethod
    def from_json(cls, blob: dict) -> FixtureSelection:
        """Build a ``FixtureSelection`` from its JSON-compatible dict form."""
        entries_blob = blob.get("entries", [])
        entries: list[FixtureSelectionEntry] = []
        for entry_blob in entries_blob:
            kind = SelectionEntryKind(entry_blob["kind"])
            entries.append(FixtureSelectionEntry(kind=kind, id=entry_blob["id"]))
        capabilities_blob = blob.get("enabled_capabilities", [])
        capabilities = {EnabledCapability(cap) for cap in capabilities_blob}
        customs_blob = blob.get("custom_fixtures", [])
        customs = [
            CustomFixtureDef(id=cf["id"], name=cf["name"]) for cf in customs_blob
        ]
        return cls(
            entries=entries,
            enabled_capabilities=capabilities,
            custom_fixtures=customs,
        )

    def diff(
        self, other: FixtureSelection,
    ) -> tuple[list[FixtureSelectionEntry], list[FixtureSelectionEntry]]:
        """Return (added_entries, removed_entries) comparing ``self`` → ``other``.

        ``added`` are entries present in ``other`` but not in ``self``.
        ``removed`` are entries present in ``self`` but not in ``other``.
        """
        self_set = set(self.entries)
        other_set = set(other.entries)
        added = [entry for entry in other.entries if entry not in self_set]
        removed = [entry for entry in self.entries if entry not in other_set]
        return added, removed
